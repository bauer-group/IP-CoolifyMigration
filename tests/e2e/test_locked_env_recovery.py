"""Locked (is_shown_once) variables, carried for real — still locked.

Coolify returns a locked value through no API read. The tool reads it back from
the file Coolify wrote on the source server and sets it on the target with
is_shown_once kept. A unit suite can prove the decoder; only a real instance can
prove the three things that matter here:

* the carried SERVICE_PASSWORD is the one the copied data was initialised with —
  the target's Postgres accepts it over TCP (scram) on the container's own
  address, against the COPIED data, and rejects a wrong one; and the target's
  .env line for it is the source's, byte for byte;
* the carried value is the FILE's, not the container's: ``$HOME`` arrives
  literally, where the container environment would have expanded it;
* no secret reaches plan.json, the journal or the log output.

Plus Redis, whose locked REDIS_PASSWORD comes from the API's internal_db_url and
needs no file at all up to 4.5.0 — from 4.5.1 the API withholds that URL and the
file is the only source — and the two refusals: a file that does not exist, and a
file that no longer matches the resource (a variable changed without a restart).
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import uuid as uuidlib
from collections.abc import AsyncIterator
from typing import Any

import pytest
import pytest_asyncio

from bg_coolify_migrate.api.client import CoolifyClient
from bg_coolify_migrate.domain.coolify_versions import supports
from bg_coolify_migrate.domain.plan import TransferMode
from bg_coolify_migrate.domain.statemachine import FinalizePolicy, Outcome
from bg_coolify_migrate.domain.versions import parse_version
from bg_coolify_migrate.engine.planner import build_plan, server_uuid_of
from bg_coolify_migrate.engine.runner import run_migration
from bg_coolify_migrate.settings.base import Settings
from bg_coolify_migrate.transfer.ssh import RemoteHost

from .conftest import db_exec, ssh_to, wait_until_healthy

pytestmark = [pytest.mark.e2e, pytest.mark.asyncio]

#: Every escaping hazard at once: quotes, a backslash, a ' #' tail and a $VAR
#: that compose would expand if this ever came from the container.
API_SECRET = 'p@ss "q" $HOME \\x #y'

#: Generated credentials, so the target's create generates DIFFERENT ones — the
#: case that used to be refused, because the copied data would not match.
COMPOSE = """\
services:
  store:
    image: postgres:16-alpine
    environment:
      POSTGRES_USER: ${SERVICE_USER_POSTGRES}
      POSTGRES_PASSWORD: ${SERVICE_PASSWORD_POSTGRES}
      POSTGRES_DB: shopdb
    volumes:
      - shopdata:/var/lib/postgresql/data
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -h 127.0.0.1"]
      interval: 3s
      timeout: 3s
      retries: 20
volumes:
  shopdata:
"""


def _psql_over_tcp(password: str) -> str:
    """psql to the container's OWN address, never loopback, with ``password``.

    The image's initdb runs without --auth, so pg_hba.conf starts with
    ``host all all 127.0.0.1/32 trust`` (and ``local ... trust``); the entrypoint
    only APPENDS ``host all all all scram-sha-256``. That file lives in PGDATA —
    the copied volume — so over loopback the target would accept ANY password.
    Only the container's own address meets the scram line. An empty or loopback
    address aborts (exit 97) instead of quietly falling back to a trusted path.
    chr(58) is ':' without quoting.
    """
    return (
        "sh -c '"
        'addr=$(hostname -i | cut -d" " -f1); '
        'case "$addr" in ""|127.*|::1) echo "no non-loopback address" >&2; exit 97;; esac; '
        f'PGPASSWORD={password} psql -h "$addr" -U "$POSTGRES_USER" '
        '-d shopdb -tA -c "SELECT count(*)||chr(58)||sum(cents) FROM orders"'
        "'"
    )


#: The password must be the one the COPIED data directory was initialised with.
TCP_FINGERPRINT = _psql_over_tcp('"$POSTGRES_PASSWORD"')
#: The negative control: proves the check above can tell a wrong password.
TCP_WRONG_PASSWORD = _psql_over_tcp("not-the-password")
SEED = (
    "sh -c 'psql -U \"$POSTGRES_USER\" -d shopdb -tA -v ON_ERROR_STOP=1'",
    "CREATE TABLE orders(id serial primary key, customer text, cents int);"
    "INSERT INTO orders(customer,cents) VALUES ('Grüße GmbH',129900),('Ötztal AG',4200);",
)


def _env_file(uuid: str) -> str:
    return f"/data/coolify/services/{uuid}/.env"


async def _store_container(host: RemoteHost, service_uuid: str, *, timeout: float = 180) -> str:
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        result = await host.run(
            f"docker ps --format '{{{{.Names}}}}' | grep {service_uuid} | grep store"
        )
        if names := result.stdout.strip().splitlines():
            return names[0]
        await asyncio.sleep(4)
    raise AssertionError(f"no store container for service {service_uuid} within {timeout}s")


async def _container_id(host: RemoteHost, name: str) -> str:
    """The container's id, or "" while a restart has removed it."""
    return (await host.run(f"docker inspect -f '{{{{.Id}}}}' {name} 2>/dev/null")).stdout.strip()


async def _wait_until_replaced(
    host: RemoteHost, name: str, old_id: str, *, timeout: float = 180
) -> None:
    """Wait until a restart has put a NEW container under ``name``.

    The .env rewrite is no proof of that: StartService saves the files first and
    only then removes and recreates the containers. A test that went on from the
    .env still found the old container, healthy, and lost it mid-plan.
    """
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        if (current := await _container_id(host, name)) and current != old_id:
            return
        await asyncio.sleep(2)
    raise AssertionError(f"the restart did not replace {name} within {timeout}s")


async def _env_line(host: RemoteHost, uuid: str, key: str) -> str | None:
    result = await host.run(f"grep -m1 '^{key}=' {_env_file(uuid)}")
    return result.stdout.rstrip("\n") if result.ok else None


async def _wait_for_line(host: RemoteHost, uuid: str, key: str, *, timeout: float = 120) -> str:
    """POST /restart only QUEUES RestartService; wait for the .env rewrite."""
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        if line := await _env_line(host, uuid, key):
            return line
        await asyncio.sleep(3)
    raise AssertionError(f"{_env_file(uuid)} never gained {key}")


async def _envs_by_key(api: CoolifyClient, collection: str, uuid: str) -> dict[str, dict[str, Any]]:
    return {
        str(e["key"]): e
        for e in await api.get_envs(collection, uuid)
        if isinstance(e, dict) and not e.get("is_preview")
    }


async def _lock(api: CoolifyClient, collection: str, uuid: str, key: str, value: str) -> None:
    await api.patch(
        f"/{collection}/{uuid}/envs", {"key": key, "value": value, "is_shown_once": True}
    )


async def _cleanup(api: CoolifyClient, suffix: str, project_uuid: str) -> None:
    with contextlib.suppress(Exception):
        for collection in ("services", "databases"):
            for item in await api.get(f"/{collection}") or []:
                if isinstance(item, dict) and suffix in str(item.get("name", "")):
                    with contextlib.suppress(Exception):
                        await api.delete_resource(
                            collection, str(item["uuid"]), delete_volumes=True
                        )
    with contextlib.suppress(Exception):
        await api.delete(f"/projects/{project_uuid}")


async def _target(api: CoolifyClient, collection: str, name: str, server: str) -> str | None:
    for item in await api.get(f"/{collection}") or []:
        if not isinstance(item, dict) or item.get("name") != name:
            continue
        full = await api.get_resource(collection, str(item["uuid"]))
        if server_uuid_of(full) == server:
            return str(item["uuid"])
    return None


@pytest_asyncio.fixture
async def locked_service(
    api: CoolifyClient, settings: Settings, rig: dict[str, Any]
) -> AsyncIterator[dict[str, Any]]:
    """A deployed, seeded compose Postgres whose password and API_SECRET are locked."""
    suffix = uuidlib.uuid4().hex[:8]
    project_name = f"locked-{suffix}"
    service_name = f"store-{suffix}"
    project = await api.post("/projects", {"name": project_name, "description": "bgcm locked"})
    project_uuid = str(project["uuid"])
    try:
        created = await api.post(
            "/services",
            {
                "name": service_name,
                "project_uuid": project_uuid,
                "environment_name": "production",
                "server_uuid": rig["server_a"]["uuid"],
                "docker_compose_raw": base64.b64encode(COMPOSE.encode()).decode(),
                "instant_deploy": True,
            },
        )
        uuid = str(created["uuid"])
        async with ssh_to(api, str(rig["server_a"]["uuid"]), settings) as source:
            container = await _store_container(source, uuid)
            await wait_until_healthy(source, container)
            await db_exec(source, container, SEED[0], stdin=SEED[1])
            fingerprint = await db_exec(source, container, TCP_FINGERPRINT)

            envs = await _envs_by_key(api, "services", uuid)
            password = str(envs["SERVICE_PASSWORD_POSTGRES"]["value"])
            await _lock(api, "services", uuid, "SERVICE_PASSWORD_POSTGRES", password)
            await api.post(
                f"/services/{uuid}/envs",
                {"key": "API_SECRET", "value": API_SECRET, "is_shown_once": True},
            )
            before = await _container_id(source, container)
            await api.restart("services", uuid)
            source_line = await _wait_for_line(source, uuid, "API_SECRET")
            password_line = await _env_line(source, uuid, "SERVICE_PASSWORD_POSTGRES")
            await _wait_until_replaced(source, container, before)
            await wait_until_healthy(source, container)

        assert fingerprint == "2:134100", f"seed did not take: {fingerprint!r}"
        assert password_line, "the source .env has no SERVICE_PASSWORD_POSTGRES line"
        yield {
            "project": project_name,
            "name": service_name,
            "uuid": uuid,
            "password": password,
            "fingerprint": fingerprint,
            "api_secret_line": source_line,
            "password_line": password_line,
        }
    finally:
        await _cleanup(api, suffix, project_uuid)


async def test_locked_service_credentials_are_carried_still_locked(
    api: CoolifyClient,
    settings: Settings,
    rig: dict[str, Any],
    locked_service: dict[str, Any],
    capsys: pytest.CaptureFixture[str],
) -> None:
    secrets = (locked_service["password"], API_SECRET)
    source_envs = await _envs_by_key(api, "services", locked_service["uuid"])
    for key in ("SERVICE_PASSWORD_POSTGRES", "API_SECRET"):
        assert "value" not in source_envs[key], f"{key} is not hidden — the test proves nothing"

    async with ssh_to(api, str(rig["server_a"]["uuid"]), settings) as source_host:
        plan = await build_plan(
            api,
            source_host,
            project=locked_service["project"],
            environment="production",
            target_server="e2e-server-b",
            finalize_policy=FinalizePolicy.RENAME,
            transfer_mode=TransferMode.DIRECT,
        )
    resource = plan.resources[0]
    assert not plan.is_blocked, resource.blocking_reasons
    assert {"API_SECRET", "SERVICE_PASSWORD_POSTGRES"} <= set(resource.recover_env_keys)
    assert any("will be read from" in w and "API_SECRET" in w for w in resource.warnings)
    dumped = plan.model_dump_json()
    assert not any(s in dumped for s in secrets)

    # accept_drift: floating minor tags are not what this test is about.
    result = await run_migration(api, settings, plan, accept_drift=True)
    assert result.outcome is Outcome.SUCCEEDED, f"migration did not succeed: {result}"

    target_uuid = await _target(
        api, "services", locked_service["name"], str(rig["server_b"]["uuid"])
    )
    assert target_uuid, "no service with the original name landed on server-b"
    target_envs = await _envs_by_key(api, "services", target_uuid)
    for key in ("SERVICE_PASSWORD_POSTGRES", "API_SECRET"):
        assert target_envs[key].get("is_shown_once") is True, f"{key} arrived unlocked"
        assert "value" not in target_envs[key]

    async with ssh_to(api, str(rig["server_b"]["uuid"]), settings) as target_host:
        container = await _store_container(target_host, target_uuid)
        await wait_until_healthy(target_host, container)
        # scram over the container's own address against the COPIED data: only
        # the source's password works — and a wrong one must be refused, or the
        # check could not tell a mis-carried password from the right one.
        arrived = await db_exec(target_host, container, TCP_FINGERPRINT)
        wrong = await target_host.run(f"docker exec {container} {TCP_WRONG_PASSWORD}", timeout=90)
        target_line = await _env_line(target_host, target_uuid, "API_SECRET")
        password_line = await _env_line(target_host, target_uuid, "SERVICE_PASSWORD_POSTGRES")

    assert arrived == locked_service["fingerprint"]
    assert not wrong.ok and wrong.exit_status != 97, "a wrong password opened the copied data"
    assert "password authentication failed" in wrong.stderr + wrong.stdout
    assert password_line == locked_service["password_line"], "the carried password differs"
    assert target_line == locked_service["api_secret_line"], "the .env line changed in transit"
    assert "$HOME" in (target_line or ""), "a container-sourced value would have expanded $HOME"

    state_dir = settings.resolved_state_dir()
    persisted = "".join(p.read_text(encoding="utf-8") for p in state_dir.iterdir() if p.is_file())
    captured = capsys.readouterr()
    for secret in secrets:
        assert secret not in persisted, "a locked value reached the state dir"
        assert secret not in captured.out + captured.err, "a locked value reached the output"


@pytest_asyncio.fixture
async def locked_redis(
    api: CoolifyClient, settings: Settings, rig: dict[str, Any]
) -> AsyncIterator[dict[str, Any]]:
    suffix = uuidlib.uuid4().hex[:8]
    project_name = f"lredis-{suffix}"
    project = await api.post("/projects", {"name": project_name, "description": "bgcm locked"})
    project_uuid = str(project["uuid"])
    try:
        name = f"redis-{suffix}"
        created = await api.post(
            "/databases/redis",
            {
                "name": name,
                "project_uuid": project_uuid,
                "environment_name": "production",
                "server_uuid": rig["server_a"]["uuid"],
                "instant_deploy": True,
                "redis_password": "rootpw",
            },
        )
        uuid = str(created["uuid"])
        async with ssh_to(api, str(rig["server_a"]["uuid"]), settings) as source:
            await wait_until_healthy(source, uuid)
            await db_exec(source, uuid, 'redis-cli -a rootpw SET greeting "Grüße GmbH"')
            await db_exec(source, uuid, "redis-cli -a rootpw SAVE")
            await _lock(api, "databases", uuid, "REDIS_PASSWORD", "rootpw")
            # From 4.5.1 the API withholds the URL of a locked credential and the
            # file is the only source. Before, the URL must be enough on its own:
            # take the file away.
            withheld = supports(
                "locked_db_url_withheld", parse_version(await api.version()), if_unknown=False
            )
            if not withheld:
                (await source.run(f"rm -f /data/coolify/databases/{uuid}/docker-compose.yml")).check()
        yield {"project": project_name, "name": name, "uuid": uuid, "url_withheld": withheld}
    finally:
        await _cleanup(api, suffix, project_uuid)


async def test_a_locked_redis_password_is_carried(
    api: CoolifyClient, settings: Settings, rig: dict[str, Any], locked_redis: dict[str, Any]
) -> None:
    envs = await _envs_by_key(api, "databases", locked_redis["uuid"])
    assert "value" not in envs["REDIS_PASSWORD"], "REDIS_PASSWORD is not hidden"

    async with ssh_to(api, str(rig["server_a"]["uuid"]), settings) as source_host:
        plan = await build_plan(
            api,
            source_host,
            project=locked_redis["project"],
            environment="production",
            target_server="e2e-server-b",
            finalize_policy=FinalizePolicy.RENAME,
            transfer_mode=TransferMode.DIRECT,
        )
    assert not plan.is_blocked, plan.resources[0].blocking_reasons
    assert plan.resources[0].recover_env_keys == ("REDIS_PASSWORD",)
    assert "rootpw" not in plan.model_dump_json()
    source_line = "will be read from" if locked_redis["url_withheld"] else "connection URL"
    assert any(source_line in w for w in plan.resources[0].warnings), plan.resources[0].warnings

    # accept_drift: floating minor tags are not what this test is about.
    result = await run_migration(api, settings, plan, accept_drift=True)
    assert result.outcome is Outcome.SUCCEEDED, f"redis migration did not succeed: {result}"

    target_uuid = await _target(
        api, "databases", locked_redis["name"], str(rig["server_b"]["uuid"])
    )
    assert target_uuid, "no database landed on server-b"
    target_envs = await _envs_by_key(api, "databases", target_uuid)
    assert target_envs["REDIS_PASSWORD"].get("is_shown_once") is True

    async with ssh_to(api, str(rig["server_b"]["uuid"]), settings) as target_host:
        await wait_until_healthy(target_host, target_uuid)
        arrived = await db_exec(
            target_host, target_uuid, "redis-cli -a rootpw --no-raw GET greeting"
        )
    assert "Gr" in arrived, f"the source password does not open the copied data: {arrived!r}"


@pytest_asyncio.fixture
async def undeployed_service(
    api: CoolifyClient, settings: Settings, rig: dict[str, Any]
) -> AsyncIterator[dict[str, Any]]:
    """A service whose .env does not exist on the server, with a locked password."""
    suffix = uuidlib.uuid4().hex[:8]
    project_name = f"lnone-{suffix}"
    project = await api.post("/projects", {"name": project_name, "description": "bgcm locked"})
    project_uuid = str(project["uuid"])
    try:
        created = await api.post(
            "/services",
            {
                "name": f"store-{suffix}",
                "project_uuid": project_uuid,
                "environment_name": "production",
                "server_uuid": rig["server_a"]["uuid"],
                "docker_compose_raw": base64.b64encode(COMPOSE.encode()).decode(),
                "instant_deploy": False,
            },
        )
        uuid = str(created["uuid"])
        envs = await _envs_by_key(api, "services", uuid)
        await _lock(
            api,
            "services",
            uuid,
            "SERVICE_PASSWORD_POSTGRES",
            str(envs["SERVICE_PASSWORD_POSTGRES"]["value"]),
        )
        async with ssh_to(api, str(rig["server_a"]["uuid"]), settings) as source:
            (await source.run(f"rm -f {_env_file(uuid)}")).check()
        yield {"project": project_name, "uuid": uuid}
    finally:
        await _cleanup(api, suffix, project_uuid)


async def test_no_file_refuses_a_regenerated_secret(
    api: CoolifyClient, settings: Settings, rig: dict[str, Any], undeployed_service: dict[str, Any]
) -> None:
    async with ssh_to(api, str(rig["server_a"]["uuid"]), settings) as source_host:
        plan = await build_plan(
            api,
            source_host,
            project=undeployed_service["project"],
            environment="production",
            target_server="e2e-server-b",
        )
    reasons = "\n".join(plan.resources[0].refusals)
    assert "SERVICE_PASSWORD_POSTGRES" in reasons
    assert _env_file(undeployed_service["uuid"]) in reasons


async def test_a_stale_file_refuses_a_regenerated_secret(
    api: CoolifyClient, settings: Settings, rig: dict[str, Any], locked_service: dict[str, Any]
) -> None:
    """An unlocked variable added without a restart: the file no longer describes
    the resource, so nothing in it — the locked password included — is trusted."""
    uuid = locked_service["uuid"]
    await api.post(f"/services/{uuid}/envs", {"key": "MODE", "value": "two"})
    async with ssh_to(api, str(rig["server_a"]["uuid"]), settings) as source_host:
        plan = await build_plan(
            api,
            source_host,
            project=locked_service["project"],
            environment="production",
            target_server="e2e-server-b",
        )
    reasons = "\n".join(plan.resources[0].refusals)
    assert "SERVICE_PASSWORD_POSTGRES" in reasons
    assert "does not match the resource's current configuration" in reasons
