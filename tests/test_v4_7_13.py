"""Coolify 4.7.11 .. 4.7.13 — the rules that start in those releases.

Read at the release tags (v4.7.10 -> v4.7.13, 2026-12-27); each rule is pinned
from both sides of the release it starts in. The evidence sits beside each gate in
``domain/coolify_versions.py``. The authorized_keys lock is in
``test_v4_7_platform.py``, next to the rest of it.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest
import respx

from bg_coolify_migrate.api.client import CoolifyClient
from bg_coolify_migrate.domain import deployments, fidelity
from bg_coolify_migrate.domain.kinds import DatabaseEngine, ResourceKind
from bg_coolify_migrate.engine import compensations, steps
from bg_coolify_migrate.engine.context import MigrationContext
from bg_coolify_migrate.errors import CoolifyApiError, PreflightError
from tests.conftest import FakeHost
from tests.test_engine_planner import _plan_one_app
from tests.test_engine_steps import _compose_plan
from tests.test_v4_7_deployments import (  # noqa: F401  (fixtures)
    BASE,
    _restart_route,
    _stopped,
    ctx,
    no_sleep,
)

V4710 = (4, 7, 10)
V4711 = (4, 7, 11)
V4712 = (4, 7, 12)
V4713 = (4, 7, 13)


def _compose(value: str) -> str:
    return f"services:\n  web:\n    image: nginx\n    environment:\n      URL: {value}\n"


class TestSharedReferencesInAGitCompose:
    @pytest.mark.parametrize("kind", ["team", "project", "environment", "server"])
    @pytest.mark.parametrize("version", [V4711, V4713, None])
    def test_refused_from_4_7_11_and_on_an_unknown_release(self, kind: str, version: Any) -> None:
        raw = _compose(f'"{{{{ {kind}.API_URL }}}}"')
        [line] = fidelity.git_compose_shared_reference_refusals(raw, version=version)
        assert f"{kind}.API_URL" in line
        assert "environment variable of the application" in line

    def test_silent_before(self) -> None:
        raw = _compose('"{{team.API_URL}}"')
        assert fidelity.git_compose_shared_reference_refusals(raw, version=V4710) == []

    @pytest.mark.parametrize("value", ["${API_URL}", '"{{other.X}}"', '"{{team}}"', "plain"])
    def test_anything_else_passes(self, value: str) -> None:
        raw = _compose(value)
        assert fidelity.git_compose_shared_reference_refusals(raw, version=V4713) == []

    @pytest.mark.parametrize("raw", [None, ""])
    def test_no_compose_is_silent(self, raw: str | None) -> None:
        assert fidelity.git_compose_shared_reference_refusals(raw, version=V4713) == []

    def test_an_escaped_reference_is_found_in_the_decoded_value(self) -> None:
        raw = _compose(r'"\u007b\u007bteam.HIDDEN}}"')
        [line] = fidelity.git_compose_shared_reference_refusals(raw, version=V4713)
        assert "team.HIDDEN" in line

    def test_a_reference_in_an_unparseable_compose_is_still_found(self) -> None:
        [line] = fidelity.git_compose_shared_reference_refusals(
            "services: [\n{{team.X}}", version=V4713
        )
        assert "team.X" in line

    def test_a_recursive_alias_ends(self) -> None:
        raw = "x-a: &a\n  self: *a\n  v: '{{team.X}}'\n"
        assert len(fidelity.git_compose_shared_reference_refusals(raw, version=V4713)) == 1

    @pytest.mark.parametrize(
        ("collection", "kind", "refused"),
        [
            ("applications", ResourceKind.APP_GIT_COMPOSE, True),
            # A service's compose is written by the token's own user, who passes.
            ("services", ResourceKind.SERVICE_COMPOSE, False),
        ],
    )
    async def test_the_plan_refuses_only_the_git_compose_app(
        self, monkeypatch: pytest.MonkeyPatch, collection: str, kind: ResourceKind, refused: bool
    ) -> None:
        plan = await _plan_one_app(
            monkeypatch,
            {},
            version="4.7.13",
            snapshot={
                "collection": collection,
                "kind": kind,
                "docker_compose_raw": _compose('"{{team.API_URL}}"'),
            },
        )
        lines = [r for r in plan.resources[0].refusals if "shared variable(s)" in r]
        assert bool(lines) is refused


def _pushing(name: str | None, uuid: str = "app2") -> dict[str, Any]:
    return {
        "uuid": uuid,
        "name": uuid,
        "build_pack": "dockerfile",
        "docker_registry_image_name": name,
    }


class TestImageNamesByRepository:
    @pytest.mark.parametrize(
        ("mine", "theirs"),
        [
            ("acme/shop", "docker.io/acme/shop"),
            ("acme/shop", "index.docker.io/acme/shop"),
            ("acme/shop", "registry.hub.docker.com/acme/shop"),
            ("acme/shop", " ACME/shop "),
            ("nginx", "docker.io/library/nginx"),
        ],
    )
    def test_one_repository_is_one_image_from_4_7_11(self, mine: str, theirs: str) -> None:
        source, team = _pushing(mine, "app1"), [_pushing(theirs)]
        for version in (V4711, None):
            [line] = fidelity.shared_image_refusals(source, team, version=version)
            assert "app2" in line
        assert fidelity.shared_image_refusals(source, team, version=V4710) == []

    @pytest.mark.parametrize("theirs", ["ghcr.io/acme/shop", "localhost/acme/shop", None])
    def test_another_registry_is_another_image(self, theirs: str | None) -> None:
        source = _pushing("acme/shop", "app1")
        assert fidelity.shared_image_refusals(source, [_pushing(theirs)], version=V4713) == []


class TestExposedPorts:
    @pytest.mark.parametrize("ports", ["0", "80,70000", "65536", "9" * 30])
    def test_out_of_range_refuses_from_4_7_11(self, ports: str) -> None:
        source = {"ports_exposes": ports}
        found = [r for r in fidelity.application_refusals(source, version=V4711) if "1 to 65535" in r]
        assert len(found) == 1
        assert not any(
            "1 to 65535" in r for r in fidelity.application_refusals(source, version=V4710)
        )

    @pytest.mark.parametrize("ports", ["1", "80,443", "65535", "0080", "", None])
    def test_valid_or_absent_passes(self, ports: str | None) -> None:
        source = {"ports_exposes": ports}
        assert not any(
            "1 to 65535" in r for r in fidelity.application_refusals(source, version=V4713)
        )


def _storage(mount_path: str) -> dict[str, Any]:
    return {"persistent_storages": [{"name": "a1-data", "mount_path": mount_path}]}


class TestVolumeMountPaths:
    @pytest.mark.parametrize("path", ["/data/My Files", "/a/../b", "/..", "data", "/" + "x" * 255])
    def test_refused_from_4_7_11(self, path: str) -> None:
        for version in (V4711, None):
            assert len(fidelity.storage_refusals(_storage(path), version=version)) == 1
        assert fidelity.storage_refusals(_storage(path), version=V4710) == []

    @pytest.mark.parametrize("path", ["/", "/data", "/var/lib/x@1+~", "/a..b", " /data "])
    def test_plain_paths_pass(self, path: str) -> None:
        assert fidelity.storage_refusals(_storage(path), version=V4713) == []


_DIGEST = "sha256:" + "a" * 64


class TestDatabaseImages:
    @pytest.mark.parametrize(
        "image",
        [
            f"postgres:17-alpine@{_DIGEST}",
            f"postgres:{_DIGEST}",
            "Registry.example.com/pg:16",
            "postgres:${TAG}",
            "a" * 256,
        ],
    )
    def test_refused_from_4_7_11(self, image: str) -> None:
        for version in (V4711, None):
            assert len(fidelity.database_image_refusals(image, version=version)) == 1
        assert fidelity.database_image_refusals(image, version=V4710) == []

    @pytest.mark.parametrize(
        "image",
        [
            "postgres",
            "postgres:17-alpine",
            f"postgres@{_DIGEST}",
            "localhost:5000/pg:1",
            "ghcr.io/acme/my_pg:16.1",
            "clickhouse/clickhouse-server:26.8",
            "",
            None,
        ],
    )
    def test_accepted_references_pass(self, image: str | None) -> None:
        assert fidelity.database_image_refusals(image, version=V4713) == []

    async def test_the_plan_refuses_it(self, monkeypatch: pytest.MonkeyPatch) -> None:
        plan = await _plan_one_app(
            monkeypatch,
            {},
            version="4.7.13",
            snapshot={
                "collection": "databases",
                "kind": ResourceKind.DATABASE,
                "engine": DatabaseEngine.POSTGRESQL,
                "image": f"postgres:17-alpine@{_DIGEST}",
            },
        )
        assert any("not a reference Coolify" in r for r in plan.resources[0].refusals)


class TestCommentedRequirepass:
    @pytest.mark.parametrize("field", ["redis_conf", "keydb_conf"])
    def test_a_comment_warns_from_4_7_11_without_quoting_the_config(self, field: str) -> None:
        source = {field: "maxmemory 1gb\n# requirepass foobared\n"}
        [line] = [
            w for w in fidelity.database_warnings(source, version=V4711) if "requirepass" in w
        ]
        assert "foobared" not in line
        assert not any(
            "requirepass" in w for w in fidelity.database_warnings(source, version=V4710)
        )

    @pytest.mark.parametrize("conf", ["  requirepass s3cret\n", "maxmemory 1gb", "", None])
    def test_a_real_directive_or_none_is_silent(self, conf: str | None) -> None:
        source = {"redis_conf": conf}
        assert not any(
            "requirepass" in w for w in fidelity.database_warnings(source, version=V4713)
        )


class TestRestartKeepsItsCommit:
    def test_the_scan_gate_warning_names_the_right_build(self) -> None:
        [old] = deployments.image_scan_gate_warnings(version=V4710)
        [new] = deployments.image_scan_gate_warnings(version=V4711)
        assert "branch HEAD" in old
        assert "branch HEAD" not in new

    @pytest.mark.parametrize(("version", "expected"), [("4.7.11", 1), ("4.7.10", 0), (None, 0)])
    async def test_a_failed_restart_names_the_way_out(
        self,
        ctx: MigrationContext,  # noqa: F811
        respx_mock: respx.Router,
        no_sleep: list[float],  # noqa: F811
        version: str | None,
        expected: int,
    ) -> None:
        ctx.plan = ctx.plan.model_copy(update={"coolify_version": version})
        _stopped(ctx)
        _restart_route(respx_mock, "dep1")
        respx_mock.get(f"{BASE}/deployments/dep1").mock(
            return_value=httpx.Response(200, json={"status": "failed"})
        )
        with pytest.raises(RuntimeError, match="dep1 failed"):
            await compensations.undo_quiesce(ctx, {})
        assert len(ctx.notices) == expected
        if expected:
            assert "force-pushed" in ctx.notices[0]
            assert "Deploy (not Restart)" in ctx.notices[0]
            assert f"coolify-migrate unpin {ctx.migration_id}" in ctx.notices[0]


_USAGE = "usage: git clone [<options>] [--] <repo> [<dir>]\n\n    --depth <depth>\n"


class TestTargetGitCanFilter:
    def _ctx(self, ctx: MigrationContext, version: str | None, host: FakeHost) -> None:  # noqa: F811
        ctx.plan = _compose_plan().model_copy(update={"coolify_version": version})
        ctx.target_host = host  # type: ignore[assignment]

    async def test_an_old_git_refuses(self, ctx: MigrationContext) -> None:  # noqa: F811
        host = FakeHost()
        host.on(r"git clone -h", stdout=_USAGE, exit_status=129)
        self._ctx(ctx, "4.7.13", host)
        with pytest.raises(PreflightError, match="too old to load the compose of wp"):
            await steps._assert_target_git_can_filter(ctx)

    @pytest.mark.parametrize(
        "usage", [_USAGE + "    --filter <args>   object filtering\n", "sh: git: not found", ""]
    )
    async def test_a_capable_or_unreadable_git_passes(
        self,
        ctx: MigrationContext,  # noqa: F811
        usage: str,
    ) -> None:
        host = FakeHost()
        host.on(r"git clone -h", stdout=usage, exit_status=129)
        self._ctx(ctx, "4.7.13", host)
        await steps._assert_target_git_can_filter(ctx)

    @pytest.mark.parametrize("version", ["4.7.12", None])
    async def test_not_asked_before_4_7_13(
        self,
        ctx: MigrationContext,  # noqa: F811
        version: str | None,
    ) -> None:
        host = FakeHost()
        self._ctx(ctx, version, host)
        await steps._assert_target_git_can_filter(ctx)
        assert host.commands == []


async def test_the_allowlist_hint_names_the_reverse_proxy(respx_mock: respx.Router) -> None:
    respx_mock.get("https://coolify.example.com/api/v1/servers").mock(
        return_value=httpx.Response(
            403, json={"message": "You are not allowed to access the API."}
        )
    )
    async with CoolifyClient("https://coolify.example.com", "tok", max_retries=0) as api:
        with pytest.raises(CoolifyApiError) as refused:
            await api.get("/servers")
    assert "allowlist" in (refused.value.hint or "")
    assert "reverse proxy" in (refused.value.hint or "")
