"""What the v4.7.5 -> v4.7.10 audit read at the release tags, asked of a real Coolify.

A mock never proves a rule exists. Each test skips on a Coolify that predates
what it asks about.
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest

from bg_coolify_migrate.api.client import CoolifyClient
from bg_coolify_migrate.api.resources import build_env_entries
from bg_coolify_migrate.domain import deployments
from bg_coolify_migrate.domain.coolify_versions import supports
from bg_coolify_migrate.domain.versions import parse_version
from bg_coolify_migrate.errors import CoolifyApiError

pytestmark = pytest.mark.e2e


async def _application(api: CoolifyClient, rig: dict[str, Any], **extra: Any) -> dict[str, Any]:
    suffix = uuid4().hex[:8]
    project = await api.post("/projects", {"name": f"v4710-{suffix}", "description": "bgcm e2e"})
    body = {
        "project_uuid": project["uuid"],
        "environment_name": "production",
        "server_uuid": rig["server_a"]["uuid"],
        "git_repository": "https://git.example.com/bgcm/app.git",
        "git_branch": "main",
        "build_pack": "nixpacks",
        "ports_exposes": "3000",
        "instant_deploy": False,
        "autogenerate_domain": False,
        "name": f"contract-{suffix}",
        **extra,
    }
    return await api.post("/applications/public", body)


async def test_an_empty_value_arrives_empty(api: CoolifyClient, rig: dict[str, Any]) -> None:
    """build_env_entries' body for '' is stored as '' — and a space is not (4.7.7)."""
    version = parse_version(await api.version())
    if not supports("env_value_untrimmed", version, if_unknown=False):
        pytest.skip("this Coolify trims env values in TrimStrings")

    app = await _application(api, rig)
    uuid = str(app["uuid"])
    try:
        entries = build_env_entries(
            [{"key": "EMPTY", "value": "", "is_literal": False, "is_multiline": False}],
            version=version,
        )
        await api.set_envs_bulk("applications", uuid, entries)
        await api.set_envs_bulk("applications", uuid, [{"key": "SPACE", "value": " "}])
        stored = {
            e["key"]: e.get("value")
            for e in await api.get_envs("applications", uuid)
            if not e.get("is_preview")
        }
        assert stored["EMPTY"] == ""
        if version is not None and version >= (4, 7, 7):
            assert stored["SPACE"] == " "
    finally:
        await api.delete_resource("applications", uuid, delete_volumes=True)


async def test_a_health_check_code_outside_100_599_is_refused(
    api: CoolifyClient, rig: dict[str, Any]
) -> None:
    version = parse_version(await api.version())
    if not supports("health_check_validated", version, if_unknown=False):
        pytest.skip("this Coolify predates the rule")
    with pytest.raises(CoolifyApiError) as refused:
        await _application(api, rig, health_check_return_code=0)
    assert refused.value.status_code == 422
    assert "health_check_return_code" in str(refused.value.body)


async def test_a_skipped_start_is_never_a_deployment_of_ours(
    api: CoolifyClient, rig: dict[str, Any]
) -> None:
    """Two starts of one commit back to back: the second is skipped. From 4.7.10 it
    names the first one's deployment (62a1cabb6) — which is not the second's."""
    app = await _application(api, rig)
    uuid = str(app["uuid"])
    try:
        first = await api.start("applications", uuid)
        second = await api.start("applications", uuid)
        ours = deployments.deployment_uuid_of(first)
        assert ours is not None
        if (second or {}).get("message") != deployments.SKIPPED_MESSAGE:
            pytest.skip("the first deployment ended before the second start")
        assert deployments.deployment_uuid_of(second) is None
        version = parse_version(await api.version())
        if version is not None and version >= (4, 7, 10):
            assert second["deployment_uuid"] == ours
    finally:
        await api.delete_resource("applications", uuid, delete_volumes=True)
