"""Coolify 4.7.6 .. 4.7.10 — the rules that start in those releases.

Read at the release tags (v4.7.5 -> v4.7.10, 2026-12-07); each rule is pinned
from both sides of the release it starts in. Evidence:

* api.php v4.7.10:327,329 (e9dfd0dfb, v4.7.7): the health check's return code and
  response text are validated on every application create and update.
* ServicesController v4.7.7:52, v4.7.9:2487-2499: GET /services/{uuid}/storages
  answers 500 for a service with a file storage; 3e0c7724a fixes it in v4.7.10.
* DeleteResourceJob v4.7.10:52, :129-131 (ce06a7981, v4.7.7): a delete keeps the
  volume-backup archives unless asked with `delete_backups`.
"""

from __future__ import annotations

from typing import Any

import pytest

from bg_coolify_migrate.dns.resolve import server_addresses
from bg_coolify_migrate.domain import coolify_versions as cv
from bg_coolify_migrate.domain import fidelity
from bg_coolify_migrate.engine.planner import server_ref

V476 = (4, 7, 6)
V477 = (4, 7, 7)
V479 = (4, 7, 9)
V4710 = (4, 7, 10)


def _health(lines: list[str]) -> list[str]:
    return [line for line in lines if "health check" in line]


class TestHealthCheckValues:
    @pytest.mark.parametrize("code", [99, 600, 0, "abc", "2.5", 2.5, True])
    def test_a_code_outside_100_599_refuses_from_4_7_7(self, code: Any) -> None:
        source = {"health_check_return_code": code}
        refused = _health(fidelity.application_refusals(source, version=V477))
        assert len(refused) == 1
        assert "100 to 599" in refused[0]
        assert _health(fidelity.application_refusals(source, version=V476)) == []

    @pytest.mark.parametrize("code", [100, 200, 599, "204", None])
    def test_a_valid_or_absent_code_passes(self, code: Any) -> None:
        source = {"health_check_return_code": code}
        assert _health(fidelity.application_refusals(source, version=V4710)) == []

    @pytest.mark.parametrize("text", ["x" * 256, "OK\n", "a\tb", "nul\x00", "del\x7f"])
    def test_a_long_or_controlled_response_text_refuses(self, text: str) -> None:
        source = {"health_check_response_text": text}
        refused = _health(fidelity.application_refusals(source, version=V477))
        assert len(refused) == 1
        assert f"({len(text)} characters)" in refused[0]
        # The text itself never reaches the message: it is the operator's.
        assert text not in refused[0]
        assert _health(fidelity.application_refusals(source, version=V476)) == []

    @pytest.mark.parametrize("text", ["x" * 255, "OK", "", None, "ünïcödé"])
    def test_a_fitting_response_text_passes(self, text: str | None) -> None:
        source = {"health_check_response_text": text}
        assert _health(fidelity.application_refusals(source, version=V4710)) == []

    def test_an_unknown_release_is_checked(self) -> None:
        """An unreadable version fails toward checking (supports' default)."""
        source = {"health_check_return_code": 0}
        assert _health(fidelity.application_refusals(source, version=None))


class TestServiceStorages:
    @pytest.mark.parametrize("version", [V477, (4, 7, 8), V479])
    def test_an_unreadable_list_refuses_on_the_broken_releases(
        self, version: tuple[int, int, int]
    ) -> None:
        refused = fidelity.service_storages_refusals(unread=True, version=version)
        assert len(refused) == 1
        assert "4.7.10" in refused[0]

    @pytest.mark.parametrize("version", [V476, V4710, (4, 5, 0), None])
    def test_elsewhere_a_failed_read_stays_an_unknown(
        self, version: tuple[int, int, int] | None
    ) -> None:
        assert fidelity.service_storages_refusals(unread=True, version=version) == []

    def test_a_read_list_never_refuses(self) -> None:
        assert fidelity.service_storages_refusals(unread=False, version=V479) == []


class TestPublicIps:
    """4.7.7 lets a server name its public IPv4/IPv6 (server_settings, migration
    2026_11_16_120000); Coolify's own DNS records and checks use them instead of
    `ip` (ServerDnsAddresses v4.7.10:30-40). Read by key presence."""

    def test_the_plan_reads_them_off_the_server_settings(self) -> None:
        server = {
            "uuid": "s1",
            "name": "edge",
            "ip": "10.0.0.5",
            "settings": {"public_ipv4": " 203.0.113.7 ", "public_ipv6": "2001:db8::7"},
        }
        assert server_ref(server).public_ips == ("203.0.113.7", "2001:db8::7")

    @pytest.mark.parametrize(
        "settings",
        [{}, {"public_ipv4": None}, {"public_ipv4": ""}, {"public_ipv4": "edge.example"}, None],
    )
    def test_anything_but_an_ip_literal_is_none(self, settings: Any) -> None:
        server = {"uuid": "s1", "name": "edge", "ip": "10.0.0.5", "settings": settings}
        assert server_ref(server).public_ips == ()

    async def test_they_count_as_the_server_s_addresses(self) -> None:
        found = await server_addresses("10.0.0.5", None, ("203.0.113.7",))
        assert found == frozenset({"10.0.0.5", "203.0.113.7"})
        assert await server_addresses("10.0.0.5") == frozenset({"10.0.0.5"})


class TestTheGates:
    def test_volume_backup_archives_go_with_a_delete_only_up_to_4_7_6(self) -> None:
        name = "delete_removes_volume_backups"
        assert not cv.supports(name, (4, 2, 0))
        assert cv.supports(name, (4, 3, 0))
        assert cv.supports(name, V476)
        assert not cv.supports(name, V477)
        assert not cv.supports(name, V4710)

    def test_the_service_env_names_its_uuid_from_4_7_7(self) -> None:
        assert not cv.supports("service_env_resource_uuid", V476)
        assert cv.supports("service_env_resource_uuid", V477)
        assert not cv.supports("service_env_resource_uuid", None, if_unknown=False)
