"""What the v4.7.10 -> v4.7.13 audit read at the release tags, asked of a real Coolify.

Each value the plan refuses is sent to the real create, and a neighbour the plan
lets through is too: a rule stricter than Coolify's would refuse sound stacks.
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest

from bg_coolify_migrate.api.client import CoolifyClient
from bg_coolify_migrate.domain import fidelity
from bg_coolify_migrate.domain.coolify_versions import supports
from bg_coolify_migrate.domain.versions import Version, parse_version
from bg_coolify_migrate.errors import CoolifyApiError
from tests.e2e.test_v4_7_10_contract import _application

pytestmark = pytest.mark.e2e


async def _version(api: CoolifyClient, feature: str) -> Version | None:
    version = parse_version(await api.version())
    if not supports(feature, version, if_unknown=False):
        pytest.skip("this Coolify predates the rule")
    return version


async def test_an_exposed_port_out_of_range_is_refused(
    api: CoolifyClient, rig: dict[str, Any]
) -> None:
    version = await _version(api, "exposed_ports_range_checked")
    assert fidelity.application_refusals({"ports_exposes": "70000"}, version=version)
    with pytest.raises(CoolifyApiError) as refused:
        await _application(api, rig, ports_exposes="70000")
    assert refused.value.status_code == 422
    assert "ports_exposes" in str(refused.value.body)


async def test_a_volume_path_is_judged_as_coolify_judges_it(
    api: CoolifyClient, rig: dict[str, Any]
) -> None:
    version = await _version(api, "volume_mount_path_validated")
    app = await _application(api, rig)
    uuid = str(app["uuid"])
    try:
        for index, (path, accepted) in enumerate(
            [("/data/My Files", False), ("/a/../b", False), ("/var/lib/x@1+~", True)]
        ):
            storage = {"name": f"v{index}", "mount_path": path}
            refusals = fidelity.storage_refusals({"persistent_storages": [storage]}, version=version)
            assert (not refusals) is accepted, path
            body = {"type": "persistent", **storage}
            if accepted:
                await api.post(f"/applications/{uuid}/storages", body)
                continue
            with pytest.raises(CoolifyApiError) as refused:
                await api.post(f"/applications/{uuid}/storages", body)
            assert refused.value.status_code == 422, path
            assert "mount_path" in str(refused.value.body)
    finally:
        await api.delete_resource("applications", uuid, delete_volumes=True)


async def test_a_database_image_is_judged_as_coolify_judges_it(
    api: CoolifyClient, rig: dict[str, Any]
) -> None:
    version = await _version(api, "database_image_validated")
    suffix = uuid4().hex[:8]
    project = await api.post("/projects", {"name": f"v4713-{suffix}", "description": "bgcm e2e"})
    digest = "sha256:" + "a" * 64
    for image, accepted in [
        (f"postgres:17-alpine@{digest}", False),
        ("postgres:${TAG}", False),
        (f"postgres@{digest}", True),
    ]:
        assert (not fidelity.database_image_refusals(image, version=version)) is accepted, image
        body = {
            "project_uuid": project["uuid"],
            "environment_name": "production",
            "server_uuid": rig["server_a"]["uuid"],
            "image": image,
            "instant_deploy": False,
        }
        if accepted:
            created = await api.post("/databases/postgresql", body)
            await api.delete_resource("databases", str(created["uuid"]), delete_volumes=True)
            continue
        with pytest.raises(CoolifyApiError) as refused:
            await api.post("/databases/postgresql", body)
        assert refused.value.status_code == 422, image
        assert "image" in str(refused.value.body)
