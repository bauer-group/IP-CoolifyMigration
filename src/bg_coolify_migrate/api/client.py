"""Coolify REST API client.

IO shell: keep logic out of here; it belongs in ``domain/``.

Three non-obvious behaviours this client exists to handle:

1. **The token scope trap.** Coolify's ``ApiSensitiveData`` middleware computes
   ``can_read_sensitive = token->can('root') || token->can('read:sensitive')``.
   Without it, controllers call ``makeHidden(['value', 'real_value', ...])`` and
   the keys simply **vanish** from the JSON — no error, no redaction marker, HTTP
   200. A migration driven by a plain ``read`` token would happily recreate every
   environment variable with no value at all. So we probe eagerly at startup and
   fail closed. This is the single most important thing in this module.

2. **``$allowedFields`` is enforced.** Unknown fields are a 422 per field. Every
   write goes through a whitelist from :mod:`.fields`; we never round-trip a GET
   into a POST.

3. **Deploy endpoints rate-limit.** 429 is expected under normal operation, not
   exceptional, so it is retried with backoff rather than surfaced. One 429 is
   not ours to cause, though: Coolify 4.7's failed-request throttle blocks a
   whole TOKEN for minutes (:data:`_TOKEN_BLOCKED`), and it is said out loud.
"""

from __future__ import annotations

import asyncio
import random
from types import TracebackType
from typing import Any, Self

import httpx
import structlog

from bg_coolify_migrate.domain.deploy_triggers import ActiveDeployment, read_active_deployments
from bg_coolify_migrate.domain.deployments import Deployment, read_deployment
from bg_coolify_migrate.errors import AlreadyRunning, CoolifyApiError, InsufficientTokenScope

log = structlog.get_logger(__name__)

#: Methods that are safe to retry blindly. POST is deliberately absent: a
#: retried create can produce two resources, and cleaning that up by hand is
#: exactly the kind of half-state this tool exists to avoid.
_IDEMPOTENT = frozenset({"GET", "HEAD", "PUT", "PATCH", "DELETE"})

_RETRY_STATUS = frozenset({429, 502, 503, 504})

#: The only status that proves a request was NOT processed: the throttle rejects
#: it before the controller runs. A 502/503/504 from the proxy can arrive after
#: Coolify committed the row, so a create that must not double retries only this.
_THROTTLED = frozenset({429})

#: The start of the 429 body Coolify's failed-request throttle answers with
#: (ThrottleFailedApiRequests v4.7.0:45-50, global middleware, Kernel.php :62; absent
#: at v4.6.0). 30 failed requests in a minute (API_FAILED_REQUEST_RATE_LIMIT; a 401
#: or 403, a 404 only without a token: :63-67) block the bearer token — keyed on its
#: hash, so EVERY client of the token — for 60, then 300, then 900 s (:30, :77-85).
#: While blocked every request gets this 429 before the controller runs, so
#: :data:`_THROTTLED` still holds. Matched on the text, never on a version: the body
#: says which throttle it is, and only this one deserves a warning and a hint.
_TOKEN_BLOCKED = "Too many failed API requests"

#: Rows one ``GET /deployments/applications/{uuid}`` asks for (``take``, ``min:1``
#: and no maximum: DeployController v4.1.2:674-675, v4.7.2:738-739). Newest first,
#: so a deployment still queued or running is on the first page of a target
#: this run created, unless fifty newer ones were queued after it.
_DEPLOYMENTS_TAKE = 50


class CoolifyClient:
    """Async client for one Coolify instance.

    Usage::

        async with CoolifyClient(base_url, token) as api:
            await api.assert_can_read_sensitive()
            servers = await api.list_servers()
    """

    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        timeout: float = 30.0,
        max_retries: int = 4,
        verify: bool = True,
    ) -> None:
        self._base = base_url.rstrip("/")
        if not self._base.endswith("/api/v1"):
            self._base = f"{self._base}/api/v1"
        self._token = token
        self._max_retries = max_retries
        self._client = httpx.AsyncClient(
            base_url=self._base,
            timeout=httpx.Timeout(timeout, connect=10.0),
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
            verify=verify,
            follow_redirects=False,
        )
        self._can_read_sensitive: bool | None = None
        self._probe_reason: str = "unprobed"

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()

    # ── transport ────────────────────────────────────────────────────────────

    async def _raw(
        self,
        method: str,
        path: str,
        *,
        json: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        retry_statuses: frozenset[int] = _RETRY_STATUS,
    ) -> httpx.Response:
        """Perform the request with retries; return the response undecoded.

        Exists because ``/version`` answers in plain text while everything else
        answers in JSON. ``retry_statuses`` narrows which statuses are retried,
        for a create whose double would be harmful (see :data:`_THROTTLED`).
        """
        attempt = 0
        while True:
            attempt += 1
            try:
                response = await self._client.request(method, path, json=json, params=params)
            except httpx.TimeoutException as exc:
                if method in _IDEMPOTENT and attempt <= self._max_retries:
                    await self._backoff(attempt, reason="timeout")
                    continue
                raise CoolifyApiError(
                    f"{method} {path} timed out after {attempt} attempt(s)",
                    hint="Check COOLIFY_URL and that the instance is reachable.",
                ) from exc
            except httpx.HTTPError as exc:
                raise CoolifyApiError(f"{method} {path} failed: {exc}") from exc

            if response.status_code in retry_statuses and attempt <= self._max_retries:
                retry_after = _parse_retry_after(response)
                if _is_token_blocked(response):
                    # Up to 15 minutes of silence per attempt, maybe mid-QUIESCE or
                    # mid-rollback: say why. Still wait it out rather than give up —
                    # a rollback needs this same token, and aborting it early only
                    # leaves the source down longer. Never the token or a header.
                    log.warning(
                        "api.token_blocked",
                        method=method,
                        path=path,
                        retry_after=retry_after,
                        attempt=attempt,
                    )
                await self._backoff(attempt, reason=str(response.status_code), floor=retry_after)
                continue

            if response.status_code >= 400:
                raise _to_error(method, path, response)

            return response

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        retry_statuses: frozenset[int] = _RETRY_STATUS,
    ) -> Any:
        """Perform the request and decode its JSON body."""
        response = await self._raw(
            method, path, json=json, params=params, retry_statuses=retry_statuses
        )
        if not response.content:
            return None
        try:
            return response.json()
        except ValueError as exc:
            raise CoolifyApiError(
                f"{method} {path} returned non-JSON body",
                status_code=response.status_code,
                body=response.text[:200],
            ) from exc

    async def _backoff(self, attempt: int, *, reason: str, floor: float | None = None) -> None:
        # Full jitter: a fleet of retries must not synchronise into a thundering
        # herd against an instance that is already struggling.
        delay = min(2 ** (attempt - 1), 30.0)
        delay = random.uniform(0, delay)
        if floor is not None:
            delay = max(delay, floor)
        log.debug("api.retry", attempt=attempt, reason=reason, delay=round(delay, 2))
        await asyncio.sleep(delay)

    async def get(self, path: str, **params: Any) -> Any:
        return await self._request("GET", path, params=params or None)

    async def post(self, path: str, body: dict[str, Any] | None = None) -> Any:
        return await self._request("POST", path, json=body)

    async def patch(self, path: str, body: dict[str, Any]) -> Any:
        return await self._request("PATCH", path, json=body)

    async def delete(self, path: str, **params: Any) -> Any:
        return await self._request("DELETE", path, params=params or None)

    # ── capability probe ─────────────────────────────────────────────────────

    async def probe_sensitive(self) -> tuple[bool, str]:
        """Probe the token's ability to read secrets. Returns ``(ok, reason)``.

        We cannot introspect a token's abilities through the API, so we observe
        the middleware's behaviour instead: ask for security keys and see whether
        ``private_key`` survives the sanitizer.

        THREE outcomes, not two — and conflating the last two is a lie that costs
        someone half an hour:

        * a key with ``private_key``      -> the token can read secrets
        * a key without it               -> the token definitely cannot
        * no keys at all                 -> we could not tell

        The last is still fail-closed, because an indeterminate probe must never
        read as a pass. But the *reason* has to be the true one, or the operator
        goes and re-issues a token that was never the problem.
        """
        if self._can_read_sensitive is not None:
            return self._can_read_sensitive, self._probe_reason

        keys = await self.get("/security/keys")
        if not isinstance(keys, list) or not keys:
            self._can_read_sensitive = False
            self._probe_reason = "indeterminate"
            log.warning("api.probe.indeterminate", reason="no ssh keys exist to probe against")
            return False, "indeterminate"

        ok = any("private_key" in k for k in keys if isinstance(k, dict))
        self._can_read_sensitive = ok
        self._probe_reason = "confirmed" if ok else "denied"
        return ok, self._probe_reason

    async def can_read_sensitive(self) -> bool:
        """Whether the token carries ``root`` or ``read:sensitive``.

        Fails closed on an indeterminate probe. See :meth:`probe_sensitive` for
        why the distinction matters.
        """
        ok, _ = await self.probe_sensitive()
        return ok

    async def assert_can_read_sensitive(self) -> None:
        """Fail closed unless the token can read secrets.

        Raises:
            InsufficientTokenScope: Always, if the probe fails. Never a warning:
                without this scope the API returns HTTP 200 with the secret keys
                simply absent, so the migration would silently produce a target
                whose environment variables are all empty and whose compose is
                missing entirely.
        """
        if await self.can_read_sensitive():
            return
        raise InsufficientTokenScope(
            "the Coolify API token cannot read sensitive data",
            hint=(
                "Create a token with `root` or `read:sensitive` in Coolify under "
                "Keys & Tokens > API tokens.\n"
                "On Coolify >=4.2 the token scope is NOT sufficient on its own: "
                "ApiSensitiveData computes `can_read_sensitive = (root OR "
                "read:sensitive) AND isAdminOfTeam(...)`, so the token's OWNER must "
                "also be an admin/owner of the team. A correctly scoped token held "
                "by a regular member fails this check with no error of its own.\n"
                "Without it Coolify silently OMITS environment variable values, "
                "docker_compose_raw and database passwords from its responses — "
                "HTTP 200, no error, keys simply absent. Migrating with such a "
                "token would recreate every resource with empty secrets."
            ),
        )

    # ── reads ────────────────────────────────────────────────────────────────

    async def version(self) -> str:
        """The instance's Coolify version.

        Special-cased because ``GET /v1/version`` returns a BARE STRING —
        ``4.1.2``, not ``{"version": "4.1.2"}`` and not even a quoted JSON
        string. Every other endpoint returns JSON, so this one cannot go through
        the normal decode path.

        (This was found by the e2e rig against a real instance. The unit test
        mocked it as JSON — an assumption checked against itself.)
        """
        response = await self._raw("GET", "/version")
        text = response.text.strip().strip('"')
        if text.startswith("{"):
            # Tolerate a future version that returns a JSON object.
            try:
                parsed = response.json()
            except ValueError:
                return text
            if isinstance(parsed, dict):
                return str(parsed.get("version", text))
        return text

    async def list_servers(self) -> list[dict[str, Any]]:
        return _as_list(await self.get("/servers"))

    async def get_server(self, uuid: str) -> dict[str, Any]:
        return _as_dict(await self.get(f"/servers/{uuid}"))

    @staticmethod
    def server_is_reachable(server: dict[str, Any]) -> bool | None:
        """Whether Coolify can SSH to this server.

        NOT a top-level field: it lives under ``settings.is_reachable``. Servers
        are the one endpoint that eager-loads its settings relation
        (``server_by_uuid`` does ``$server->load(['settings'])``), and reading it
        from the top level silently yields None forever.

        Returns None when the key is absent — "we do not know" is not "no".
        """
        settings = server.get("settings")
        if isinstance(settings, dict) and "is_reachable" in settings:
            return bool(settings["is_reachable"])
        return None

    @staticmethod
    def server_is_coolify_host(server: dict[str, Any]) -> bool:
        """Whether Coolify itself runs on this server. Used by F2."""
        return bool(server.get("is_coolify_host"))

    async def list_projects(self) -> list[dict[str, Any]]:
        return _as_list(await self.get("/projects"))

    async def get_project(self, uuid: str) -> dict[str, Any]:
        return _as_dict(await self.get(f"/projects/{uuid}"))

    async def list_resources(self) -> list[dict[str, Any]]:
        return _as_list(await self.get("/resources"))

    async def get_resource(self, collection: str, uuid: str) -> dict[str, Any]:
        return _as_dict(await self.get(f"/{collection}/{uuid}"))

    async def get_storages(self, collection: str, uuid: str) -> dict[str, Any]:
        """``{"persistent_storages": [...], "file_storages": [...]}``.

        Note the shape: a two-key object, not a flat array.
        """
        return _as_dict(await self.get(f"/{collection}/{uuid}/storages"))

    async def get_envs(self, collection: str, uuid: str) -> list[dict[str, Any]]:
        """Environment variables — **requires** ``read:sensitive``.

        With a plain ``read`` token this returns entries whose ``value`` key is
        absent rather than empty. Callers must have called
        :meth:`assert_can_read_sensitive` first.
        """
        return _as_list(await self.get(f"/{collection}/{uuid}/envs"))

    async def _get_optional(self, path: str) -> Any | None:
        """GET a route that may not exist on this Coolify. ``None`` when it 404s.

        Coolify gained whole REST surfaces between 4.1 and 4.3 (destinations, tags),
        and this tool must keep working against both. A 404 here means "this
        instance is older", which is information, not an error — every other status
        still raises.
        """
        try:
            return await self.get(path)
        except CoolifyApiError as exc:
            if exc.status_code == 404:
                log.debug("api.route_absent", path=path)
                return None
            raise

    async def get_server_destinations(self, uuid: str) -> list[dict[str, Any]] | None:
        """A server's docker destinations. ``None`` when the route does not exist.

        This is the ONLY way to see them. ``GET /servers/{uuid}`` does
        ``$server->load(['settings'])`` and nothing else — at v4.1.2 exactly as at
        v4.3.3 — so ``destinations`` and ``standalone_dockers`` are absent from that
        response on every version. Reading them from it (as this tool did until
        2026-08-16) yields an empty list forever, which silently reads as "one
        destination, nothing to choose".

        The dedicated route arrived in 4.2; on 4.1.2 it 404s and the caller must
        fall back to letting Coolify choose.
        """
        result = await self._get_optional(f"/servers/{uuid}/destinations")
        return None if result is None else _as_list(result)

    async def get_server_registries(self, uuid: str) -> tuple[frozenset[str], str | None] | None:
        """``(registries the server is logged in to, Coolify's error)``. ``None``: no route.

        ``GET /servers/{uuid}/registries`` (4.4.0+, read:sensitive, a team admin)
        reads the SSH user's ``~/.docker/config.json`` on the server, the logins
        every deploy and pull there uses (ServerDockerRegistriesController
        v4.4.0:94-124 = v4.7.0:94-124). Each row is ``{registry, logged_in, source,
        username, used_by[]}``, and a registry some resource uses but no login
        holds comes back with ``logged_in`` false. Only the NAMES of the rows
        logged in leave this method: ``username``, ``source`` and ``used_by`` are
        dropped HERE, as :meth:`get_backups` drops ``message``, so none of it can
        reach a plan, the journal or a log line. ``error`` is set when the server
        is not functional or its config could not be read (fixed strings at every
        tag); the names are then empty and prove nothing.
        """
        result = await self._get_optional(f"/servers/{uuid}/registries")
        if result is None:
            return None
        body = _as_dict(result)
        rows = body.get("registries")
        if not isinstance(rows, list):
            raise CoolifyApiError(f"GET /servers/{uuid}/registries returned no registries list")
        names = frozenset(
            str(row["registry"]).strip().lower()
            for row in rows
            if isinstance(row, dict) and row.get("logged_in") is True and row.get("registry")
        )
        error = body.get("error")
        return names, (str(error)[:200] if error else None)

    async def get_tag_names(self, collection: str, uuid: str) -> list[str] | None:
        """A resource's tag names. ``None`` when the route does not exist.

        Tags are NOT part of the resource GET — verified live against 4.3.2, where
        ``GET /applications/{uuid}`` carries no ``tags`` key at all — so this
        dedicated route is the only source. It does not exist at 4.1.2 (zero tag
        routes in that release's ``routes/api.php``).
        """
        result = await self._get_optional(f"/{collection}/{uuid}/tags")
        if result is None:
            return None
        return [str(t["name"]) for t in _as_list(result) if t.get("name")]

    async def get_tags(self, collection: str, uuid: str) -> list[dict[str, str]] | None:
        """A resource's tags as ``[{uuid, name}]``. ``None`` when the route 404s.

        A 404 is a release without tag routes (4.1.x) or a resource that is gone
        (HandlesTagsApi::listTags, v4.2.0 .. v4.7.5): either way nothing is tagged.
        Each row is reduced to its uuid and name (TagsController::serializeTag).
        """
        result = await self._get_optional(f"/{collection}/{uuid}/tags")
        if result is None:
            return None
        return [
            {"uuid": str(t["uuid"]), "name": str(t["name"])}
            for t in _as_list(result)
            if t.get("uuid") and t.get("name")
        ]

    async def remove_tag(self, collection: str, uuid: str, tag_uuid: str) -> bool:
        """Detach one tag from a resource. ``False`` when Coolify answers 404.

        ``DELETE /{collection}/{uuid}/tags/{tag_uuid}`` (routes/api.php v4.2.0:160,
        v4.7.5:313) detaches only; the tag stays for every other resource. Up to
        4.4.7 a tag no resource uses any more is then deleted (``deleteIfOrphaned``,
        HandlesTagsApi v4.2.0:125 .. v4.4.7; gone in v4.5.0). A 404 is a resource,
        tag or link already gone, so a replay is a no-op.
        """
        try:
            await self.delete(f"/{collection}/{uuid}/tags/{tag_uuid}")
        except CoolifyApiError as exc:
            if exc.status_code == 404:
                return False
            raise
        return True

    async def add_tags(self, collection: str, uuid: str, names: list[str]) -> Any:
        """Attach tags by name. Upstream creates any that do not exist yet.

        The body key is ``tag_names`` (an array); ``tag_name`` is the single-value
        alternative. Upstream requires each name to be at least 2 characters.
        """
        return await self.post(f"/{collection}/{uuid}/tags", {"tag_names": names})

    # ── schedules ────────────────────────────────────────────────────────────

    async def get_scheduled_tasks(self, collection: str, uuid: str) -> list[dict[str, Any]]:
        """An application's or service's scheduled tasks, as a flat array.

        A plain GET, not :meth:`_get_optional`: the route exists on every release
        this tool supports (v4.1.2 onward). From 4.4.0 ``command`` is REMOVED from
        each task unless the request can read sensitive data — the same attribute
        :meth:`assert_can_read_sensitive` observes — so a missing key means an
        unreadable command, never an empty one. ``command`` can carry tokens (a
        curl header, a DSN); nothing that holds a task may log it.
        """
        return _as_list(await self.get(f"/{collection}/{uuid}/scheduled-tasks"))

    async def create_scheduled_task(self, collection: str, uuid: str, body: dict[str, Any]) -> str:
        """Create one task; returns its uuid.

        createTask answers 201 with the saved task, uuid included (v4.1.2:117,
        v4.5.0:146). Retried on 429/502/503/504 like every POST, so a proxy error
        after Coolify committed the row can double it — the caller re-reads the
        target and counts these uuids (``api.schedules.copy_scheduled_tasks``).
        The answer is never attached to the error: it echoes the ``command``.
        """
        created = await self.post(f"/{collection}/{uuid}/scheduled-tasks", body)
        task_uuid = created.get("uuid") if isinstance(created, dict) else None
        if not task_uuid:
            raise CoolifyApiError(
                f"creating a scheduled task on {collection} {uuid} returned no uuid"
            )
        return str(task_uuid)

    async def get_backups(self, uuid: str) -> list[dict[str, Any]]:
        """A standalone database's backup schedules, each execution reduced.

        Three things to know about this route (identical v4.1.2:167 .. v4.5.0:447):

        * It filters on ``database_id`` ONLY, not ``database_type``, so a database
          of another engine with the same hidden numeric id adds ITS schedules
          here. Callers filter by type (``domain.schedules.own_backup_schedules``).
        * It eager-loads EVERY execution of every schedule — an unbounded list,
          pruned only by retention. The planner's read is fail-soft for that.
        * Before 4.5 an execution's ``message`` is the raw dump output, unredacted.
          It is dropped HERE, at the boundary, so nothing downstream can log it;
          only ``status``, ``filename`` and ``created_at`` survive.
        """
        rows = _as_list(await self.get(f"/databases/{uuid}/backups"))
        for row in rows:
            row["executions"] = [
                {k: e.get(k) for k in ("status", "filename", "created_at")}
                for e in row.get("executions") or []
                if isinstance(e, dict)
            ]
        return rows

    async def create_backup(self, uuid: str, body: dict[str, Any]) -> str:
        """Create one backup schedule; returns its uuid.

        Retried on 429 only. Every other POST here is retried on 502/503/504 too,
        and a proxy error after Coolify saved the row turns one schedule into two:
        double dumps, double S3 usage. A 429 is the throttle refusing before the
        controller ran, so it alone is safe to repeat.
        """
        created = await self._request(
            "POST", f"/databases/{uuid}/backups", json=body, retry_statuses=_THROTTLED
        )
        backup_uuid = created.get("uuid") if isinstance(created, dict) else None
        if not backup_uuid:
            raise CoolifyApiError(
                f"creating a backup schedule on database {uuid} returned no uuid", body=created
            )
        return str(backup_uuid)

    # ── writes ───────────────────────────────────────────────────────────────

    async def set_envs_bulk(self, collection: str, uuid: str, entries: list[dict[str, Any]]) -> Any:
        """Upsert environment variables, matched by ``key``.

        The body key is literally ``data`` (``$request->get('data')``); anything
        else is a 400 "Bulk data is required.".
        """
        return await self.patch(f"/{collection}/{uuid}/envs/bulk", {"data": entries})

    async def delete_env(self, collection: str, uuid: str, env_uuid: str) -> bool:
        """Delete one environment variable by its uuid. False when it was already gone.

        The route exists on every release (routes/api.php v4.1.2:189,
        v4.7.0:441) and force-deletes the row (ServicesController
        v4.7.0:1952-1963); from 4.6.0 it needs the ``delete`` ability (v4.6.0:427)
        that a rollback's DELETE needs anyway. A DELETE is retried after a
        timeout or a 502/504, and the retry of one that did commit answers 404
        "Environment variable not found." — the outcome asked for, not an error.
        Any other 404 (the resource itself) still raises.
        """
        try:
            await self.delete(f"/{collection}/{uuid}/envs/{env_uuid}")
            return True
        except CoolifyApiError as exc:
            if exc.status_code == 404 and "environment variable not found" in str(exc.body).lower():
                return False
            raise

    async def create_storage(self, collection: str, uuid: str, body: dict[str, Any]) -> Any:
        return await self.post(f"/{collection}/{uuid}/storages", body)

    async def start(self, collection: str, uuid: str) -> Any:
        """Ask Coolify to start a resource; the answer of an application names its deployment.

        Raises:
            AlreadyRunning: A service or database answered 400 "already running"
                and started nothing (ServicesController v4.1.2:1724-1726,
                v4.7.2:2183-2185; DatabasesController v4.1.2:2762-2764,
                v4.7.2:3588-3590). A distinct type because it is never a
                success, and for a target never started by this run it means
                someone else started it: the caller decides what that says.
        """
        try:
            return await self.post(f"/{collection}/{uuid}/start")
        except CoolifyApiError as exc:
            if exc.status_code == 400 and "already running" in str(exc.body).lower():
                raise AlreadyRunning(
                    f"Coolify refused to start {collection} {uuid}: it reads it as already running",
                    status_code=exc.status_code,
                    body=exc.body,
                ) from exc
            raise

    async def restart(self, collection: str, uuid: str) -> Any:
        """Bring a resource up, whatever Coolify believes its state is.

        Use this, not ``start``, to recover a source after a failed migration.
        ``/start`` guards on the status column::

            if (str($database->status)->contains('running')) {
                return response()->json(['message' => 'Database is already running.'], 400);
            }

        and that column is advanced by a background job, so it lags the daemon.
        After QUIESCE — which is ``docker stop`` then ``docker rm -f`` — the
        container is gone but the column can still read "running", and ``/start``
        then refuses to act while the source is in fact down. Swallowing that 400
        would be the worst possible move: it reports the source recovered while
        leaving it dead.

        ``/restart`` (``action_restart``) carries no such guard — it dispatches
        Restart* unconditionally, which for a removed container simply deploys
        it. This is why the rollback path that ends the outage uses restart.
        """
        return await self.post(f"/{collection}/{uuid}/restart")

    async def get_deployment(self, uuid: str) -> Deployment | None:
        """One application deployment's status and gate verdict. ``None`` on a 404.

        The route and its shape hold on every supported release
        (``domain/deployments.py``), so a 404 means Coolify has no such row —
        never an older instance. Everything but ``status`` and the image-scan
        gate's ``blocked``/``headline`` is dropped HERE, before anything can log
        it: ``logs`` is the full deployment log, and a token that reads sensitive
        data gets it (DeployController v4.7.0:27-40).
        """
        try:
            row = await self.get(f"/deployments/{uuid}")
        except CoolifyApiError as exc:
            if exc.status_code == 404:
                return None
            raise
        return read_deployment(uuid, row)

    async def list_active_deployments(self) -> tuple[ActiveDeployment, ...]:
        """The team's queued and running application deployments, reduced HERE.

        ``GET /deployments`` (ability ``read``; routes/api.php v4.1.2:79,
        v4.5.0:153, v4.7.2:163) answers every QUEUED and IN_PROGRESS row of the
        team. Each row carries ``logs`` — the full deployment log, for a token that
        reads sensitive data — so only uuid, status and the application uuid of
        its ``deployment_url`` leave this method
        (``domain/deploy_triggers.read_active_deployments``).
        """
        return read_active_deployments(await self.get("/deployments"))

    async def application_deployments(self, uuid: str) -> list[Deployment] | None:
        """An application's newest deployments, uuid and status only.

        ``GET /deployments/applications/{uuid}`` (ability ``read``, routes/api.php
        v4.1.2:82 .. v4.7.2:166) answers ``{"count", "deployments"}``, newest
        first, ``take`` rows (default 10; DeployController v4.1.2:671-704,
        v4.7.2:735-768; Application::deployments v4.1.2:1084-1099). Previews'
        rows included. Every row carries ``logs`` — up to 4.6 even for a token
        that cannot read sensitive data — so each is reduced HERE, like
        :meth:`get_deployment`.

        ``None`` when Coolify says it has no such application: its own 404,
        "Application not found" (DeployController v4.1.2:692-695 .. v4.7.2:754-757),
        which a deleted one gets at once — applications soft-delete
        (Application.php v4.1.2:120, v4.7.2:146) and the lookup skips trashed
        rows. Any other 404 raises: a proxy in front of an instance that is
        restarting answers "404 page not found", which says nothing of the
        application.
        """
        try:
            answer = await self.get(f"/deployments/applications/{uuid}", take=_DEPLOYMENTS_TAKE)
        except CoolifyApiError as exc:
            if exc.status_code == 404 and "application not found" in str(exc.body).lower():
                return None
            raise
        rows = answer.get("deployments") if isinstance(answer, dict) else None
        out: list[Deployment] = []
        for row in rows if isinstance(rows, list) else []:
            found = row.get("deployment_uuid") if isinstance(row, dict) else None
            if isinstance(found, str) and found:
                out.append(read_deployment(found, row))
        return out

    async def cancel_deployment(self, uuid: str) -> bool:
        """Cancel a queued or running deployment. Whether Coolify cancelled it.

        ``POST /deployments/{uuid}/cancel`` (ability ``deploy``, routes/api.php
        v4.1.2:81 .. v4.7.2:165) marks it ``cancelled-by-user`` before it answers
        and kills its helper container; a queued job checks that status before it
        starts (ApplicationDeploymentJob v4.1.2:285-288, v4.7.2:453-456). False,
        never an error, when there is nothing to cancel: 400 "cannot be
        cancelled" for one already finished, failed or cancelled
        (DeployController v4.1.2:238-242, v4.7.2:256-260, also the answer to a
        cancel retried after a lost reply), 404 for no such deployment.
        """
        try:
            await self.post(f"/deployments/{uuid}/cancel")
        except CoolifyApiError as exc:
            if exc.status_code in (400, 404):
                return False
            raise
        return True

    async def stop(self, collection: str, uuid: str) -> bool:
        """Request a stop. Returns whether Coolify actually dispatched one.

        A False return is not a failure — it is Coolify declining to act because
        it believes the resource is already down. The caller must decide whether
        to believe it (see the note below); it is never grounds to proceed as if
        the stack were quiesced.

        **This returns before anything has stopped** — every stop endpoint is a
        `dispatch(...)`. Worse, for applications it does NOT stop preview
        containers (``StopApplication`` filters ``pullRequestId=0``), and for
        services it stops containers named from DB records rather than by label,
        so a compose container Coolify never parsed is never stopped.

        Callers MUST verify with the label-based quiesce gate in
        ``discovery.quiesce``; never trust this call's return.

        The False case is a 400, and it deserves precision because treating it as
        an error and treating it as success are both wrong. Coolify decides it
        from a database column::

            if (str($database->status)->contains('stopped') ||
                str($database->status)->contains('exited')) {
                return response()->json(['message' => 'Database is already stopped.'], 400);
            }
            StopDatabase::dispatch($database, $dockerCleanup);   // never reached

        The column defaults to 'exited' and is advanced by a background job, so
        it lags the daemon — right after a deploy it reads "exited" about a
        container that is serving traffic. Raising here aborts a migration over a
        stale row.

        But note where the `return` sits: **no stop is dispatched**. So a caller
        that shrugs this off and waits for the containers to exit waits for
        something nobody asked for, and burns its whole gate timeout doing it.
        Hence bool rather than a swallowed exception — the caller has to look.
        """
        try:
            await self.post(f"/{collection}/{uuid}/stop")
            return True
        except CoolifyApiError as exc:
            # Matched on the body, not the message: the wording differs per kind
            # ("Database is already stopped.", "Service is already stopped.", ...)
            # but all of them carry this phrase.
            if exc.status_code == 400 and "already stopped" in str(exc.body).lower():
                log.debug("api.stop.refused_as_stopped", collection=collection, uuid=uuid)
                return False
            raise

    async def delete_resource(
        self, collection: str, uuid: str, *, delete_volumes: bool = False
    ) -> Any:
        """Delete a resource. ``delete_volumes`` controls its docker volumes.

        The query parameter is ``delete_volumes``, snake_case — upstream reads
        ``$request->boolean('delete_volumes', true)``, at v4.1.2 (:2159) exactly as
        at v4.3.3 (:2560). This sent camelCase ``deleteVolumes`` until 2026-08-16,
        which Laravel silently ignored, so **every delete fell through to upstream's
        default of true** regardless of what the caller asked for.

        That was survivable only by coincidence: both production call sites pass
        True explicitly (compensations removes a half-built TARGET, finalize removes
        a migrated-away SOURCE), so intent and effect happened to agree. Neither
        changes behaviour now. What changes is that ``delete_volumes=False``
        finally means it — before the fix it silently destroyed the volumes anyway.

        The default stays False. Upstream defaults to true, but a tool whose whole
        purpose is not losing data should not inherit a destructive default: an
        orphaned volume is recoverable, a deleted one is not.

        Never ``delete_backups`` (4.7.7+, default false: DeleteResourceJob
        v4.7.10:52, :129-131): it deletes the resource's database dumps and
        volume-backup archives, on the server and in every backup storage. A
        rollback also runs after a SUCCEEDED run, and then a target's backups are
        the last copy of post-cutover data — the same reason ``delete_s3`` is
        never sent.
        """
        return await self.delete(
            f"/{collection}/{uuid}",
            delete_volumes="true" if delete_volumes else "false",
        )

    async def update_resource(self, collection: str, uuid: str, body: dict[str, Any]) -> Any:
        return await self.patch(f"/{collection}/{uuid}", body)


def _parse_retry_after(response: httpx.Response) -> float | None:
    raw = response.headers.get("Retry-After")
    if not raw:
        return None
    try:
        return float(raw)
    except ValueError:
        return None


def _is_token_blocked(response: httpx.Response) -> bool:
    """Whether a 429 is the failed-request block of the whole token."""
    if response.status_code != 429:
        return False
    try:
        body = response.json()
    except ValueError:
        return False
    return isinstance(body, dict) and str(body.get("message", "")).startswith(_TOKEN_BLOCKED)


def _to_error(method: str, path: str, response: httpx.Response) -> CoolifyApiError:
    try:
        body = response.json()
    except ValueError:
        body = response.text[:400]

    hint: str | None = None
    message = str(body.get("message", "")) if isinstance(body, dict) else str(body)

    if response.status_code == 401:
        hint = "Check COOLIFY_TOKEN. Coolify tokens are instance-specific."
    elif response.status_code == 403:
        # Coolify returns 403 for several unrelated conditions, each needing a
        # different fix. Guessing sends the operator to re-issue a token that was
        # never the problem. It tells us which in the body — read it.
        #
        # Middleware order (v4.3.10 = v4.5.0): auth:sanctum, the token's team,
        # ApiAllowed (which delegates the IP check to ApiIpAllowed from 4.5.0),
        # then the route's ability. So a bad token is a 401 and a non-admin token
        # owner a 403 BEFORE the allowlist is consulted — but an allowlist
        # rejection still means the token itself passed.
        if "API is disabled" in message:
            hint = (
                "The instance has its API switched off. Enable it in Coolify under "
                "Settings > API (Coolify 4.5 removed the /api/v1/enable route; on "
                "4.2-4.4 a root token could POST it).\n"
                "This is instance-wide and off by default; your token is fine."
            )
        elif "not allowed to access the API" in message:
            # ApiAllowed (v4.1.2-v4.4.x) / ApiIpAllowed (v4.5.0), same message.
            # Found the hard way: this used to fall into the token branch below and
            # sent us hunting a token problem that did not exist.
            hint = (
                "Your IP is not on the instance's API allowlist. Add it in Coolify "
                "under Settings > API > Allowed IPs (or set 0.0.0.0 to allow all).\n"
                "Your token is fine — no token change can get past this check.\n"
                "If your IP is already listed and Coolify (4.7.11+) sits behind a reverse "
                "proxy on another host, Coolify sees the proxy's address instead of yours: "
                "allow that one."
            )
        elif "limited to selected projects" in message:
            # ApiAbility v4.6.0:27: a token scoped to projects, environments or
            # resources reaches no team-level route (servers, keys, ...).
            hint = (
                "The token is limited to selected projects, environments or resources, "
                "and this tool needs team-level routes such as /servers. Create a token "
                "for the whole team."
            )
        elif (
            "team role" in message
            or "current role" in message
            or "more access than you have" in message
        ):
            # ApiAbility, and from 4.6 EnsureTokenBelongsToCurrentTeamMember: an
            # elevated token held by a mere team MEMBER.
            hint = (
                "The token's OWNER is not an admin of its team, and Coolify (4.2+) "
                "refuses elevated tokens held by members. Have a team admin or owner "
                "issue the token — re-issuing it as the same user will not help."
            )
        else:
            hint = (
                "The token lacks the ability for this call. This tool needs root, or "
                "read + read:sensitive + write + deploy, plus delete from Coolify 4.6: "
                "DELETE needs its own `delete` ability there, and write AND deploy on 4.5"
                + (f" — Coolify says: {message}" if "permissions" in message else "")
                + "."
            )
    elif response.status_code == 422:
        # Coolify names the offending field, which is the single most useful
        # thing when a whitelist in api/fields.py has drifted from upstream.
        hint = (
            "Coolify rejected a field. If this says 'This field is not allowed.', "
            "our request whitelist in api/fields.py has drifted from upstream — "
            "please open an issue with the field name."
        )
    elif response.status_code == 404:
        hint = "Resource not found, or the API is disabled for this instance."
    elif _is_token_blocked(response):
        # The retries waited out every block and the token is still blocked. The
        # cause is a refused request, and in normal operation this tool sends
        # none: every request carries the token, so its 404 probes do not count,
        # and a 401/403 aborts the command. Its one repeated 403 is a rollback's
        # per-target DELETE with a token that lacks `delete` (4.6+).
        hint = (
            "Coolify (4.7+) blocks a token for 1, then 5, then 15 minutes after 30 "
            "failed (401/403) requests in one minute, from ANY client that uses it — "
            "this tool's own refused requests included, e.g. a rollback's deletes "
            "with a token that lacks `delete`. Coolify notified the token's team "
            "naming the last failed request: fix or revoke that client, and give "
            "this tool a token of its own with every ability it needs."
        )

    return CoolifyApiError(
        f"{method} {path} failed",
        status_code=response.status_code,
        body=body,
        hint=hint,
    )


def _as_list(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, list):
        return [v for v in value if isinstance(v, dict)]
    raise CoolifyApiError(f"expected a JSON array, got {type(value).__name__}")


def _as_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    raise CoolifyApiError(f"expected a JSON object, got {type(value).__name__}")
