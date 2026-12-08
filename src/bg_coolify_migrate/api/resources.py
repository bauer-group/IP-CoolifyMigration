"""Resource re-creation: the mapping from a source snapshot to API calls.

IO shell. The decisions (which kind, which route, which strategy) are made in
``domain/``; this module only performs them.

Two rules govern everything here:

1. **Never round-trip a GET into a POST.** Coolify enforces ``$allowedFields``
   and returns 422 per unknown field. Every body is built from an explicit
   whitelist in :mod:`.fields`.
2. **Never let the target start on its own.** Every create passes
   ``instant_deploy=False``. Nothing may run before the DNS gate has decided.

Storage handling differs sharply by kind, and getting it wrong is silent data
loss:

* **Databases** — the volume is created by the model's ``created`` hook as
  ``{engine}-data-{new_uuid}``. We do NOT create it; we read it back. We must
  pin ``image`` though, because the hook parses the tag to choose the mount path.
* **Compose-backed** (services, dockercompose apps) — volumes come from Coolify
  parsing the compose. ``shouldBeReadOnlyInUI`` makes them un-POSTable anyway.
  Post the same compose, let Coolify materialise them, read them back.
* **Plain applications** — persistent storages are user-defined, so these we do
  POST. Note upstream forces ``name = '{uuid}-{name}'`` regardless of what we
  send.
"""

from __future__ import annotations

import base64
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import structlog

from bg_coolify_migrate.api.client import CoolifyClient
from bg_coolify_migrate.api.fields import (
    APPLICATION_ROUTE_REQUIRED,
    ENV_FIELDS,
    fields_for,
    filter_body,
    filter_for,
    missing_required,
)
from bg_coolify_migrate.dns import wildcard as dns_wildcard
from bg_coolify_migrate.dns.extract import (
    is_generated,
    is_service_url_key,
    normalise_host,
    route_env_keys,
)
from bg_coolify_migrate.domain import deploy_triggers, domains, fidelity
from bg_coolify_migrate.domain.coolify_versions import supports
from bg_coolify_migrate.domain.kinds import ResourceKind, create_route
from bg_coolify_migrate.domain.locked_envs import Secrets
from bg_coolify_migrate.domain.naming import VolumeEndpoint, resource_config_dir
from bg_coolify_migrate.domain.plan import ResourceSnapshot
from bg_coolify_migrate.domain.versions import Version
from bg_coolify_migrate.errors import CoolifyApiError, UnsupportedResource

log = structlog.get_logger(__name__)


class Placement:
    """Where a resource is being created."""

    def __init__(
        self,
        *,
        project_uuid: str,
        environment_name: str,
        server_uuid: str,
        destination_uuid: str | None = None,
        source_wildcard: str | None = None,
        target_wildcard: str | None = None,
    ) -> None:
        self.project_uuid = project_uuid
        self.environment_name = environment_name
        self.server_uuid = server_uuid
        self.destination_uuid = destination_uuid
        # The source/target servers' wildcard bases, so a server-bound URL can be
        # rewritten onto the target's wildcard at create. Not part of as_body():
        # they drive domain rewriting, they are not create fields themselves.
        self.source_wildcard = source_wildcard
        self.target_wildcard = target_wildcard

    def as_body(self) -> dict[str, Any]:
        return {
            "project_uuid": self.project_uuid,
            "environment_name": self.environment_name,
            "server_uuid": self.server_uuid,
            "destination_uuid": self.destination_uuid,
        }


def _encode_compose(raw: str) -> str:
    """Coolify requires ``docker_compose_raw`` base64-encoded, and validates it."""
    return base64.b64encode(raw.encode("utf-8")).decode("ascii")


#: Application-create fields Coolify STORES as plaintext but VALIDATES as base64
#: on the way in (``isBase64Encoded``), then decodes and stores. Sending the
#: source's plaintext value verbatim is a 422 "should be base64 encoded". Same
#: asymmetry as docker_compose_raw. custom_labels is the one that bit the compose
#: app; the other two would 422 next for a dockerfile / custom-nginx app.
_BASE64_CREATE_FIELDS = ("custom_labels", "custom_nginx_configuration", "dockerfile")

#: The same asymmetry on every database create route, since at least v4.1.2
#: (DatabasesController: `isBase64Encoded($request->postgres_conf)` -> 422 "The
#: postgres_conf should be base64 encoded."). Copied verbatim, any source with a
#: custom config could never be migrated: the create 422'd before the stop.
_BASE64_DATABASE_FIELDS = (
    "postgres_conf",
    "mysql_conf",
    "mariadb_conf",
    "mongo_conf",
    "redis_conf",
    "keydb_conf",
)


def _encode_base64_fields(
    body: dict[str, Any], fields: tuple[str, ...] = _BASE64_CREATE_FIELDS
) -> None:
    """Base64-encode the plaintext-in/base64-out create fields, in place.

    An empty value is dropped, not encoded: Coolify decodes then runs a UTF-8
    check that an empty string fails, so sending ``""`` is itself a 422.
    """
    for field in fields:
        if field not in body:
            continue
        value = body[field]
        text = "" if value is None else str(value)
        if text.strip():
            body[field] = base64.b64encode(text.encode("utf-8")).decode("ascii")
        else:
            # None or empty: Coolify has()=true and 422s on both. Drop it.
            body.pop(field, None)


def _check(body: dict[str, Any], required: frozenset[str], what: str) -> None:
    missing = missing_required(body, required)
    if missing:
        raise UnsupportedResource(
            f"cannot create {what}: missing required field(s) {sorted(missing)}",
            hint="This usually means the source resource is missing data we cannot invent.",
        )


async def resolve_destination(api: CoolifyClient, server_uuid: str) -> str | None:
    """The server's docker destination, when it has more than one.

    ``destination_uuid`` is only mandatory if the server has several; sending it
    unnecessarily is harmless, but guessing wrong is not. Returns ``None`` when
    the server has a single destination and Coolify can pick it itself.

    Reads the dedicated ``/servers/{uuid}/destinations`` route. This used to read
    ``destinations`` / ``standalone_dockers`` off ``GET /servers/{uuid}``, where
    they have never been present on any version — ``server_by_uuid`` loads only
    ``['settings']`` — so the list was always empty, this always returned None, and
    the multi-destination guard below was unreachable dead code. Discovered
    2026-08-16 against a live 4.3.2 instance, where the fields came back ``null``.
    """
    destinations = await api.get_server_destinations(server_uuid)

    if destinations is None:
        # Coolify <4.2 has no destinations route. We cannot enumerate them, so we
        # cannot detect a multi-destination server — exactly the old behaviour,
        # but now a known blind spot rather than an accident. Coolify picks, which
        # is right for the single-destination case that this covers in practice.
        log.debug("api.destinations.route_absent", server=server_uuid)
        return None

    if len(destinations) <= 1:
        return None

    # More than one: we must choose, and we cannot. Prefer the one Coolify marks
    # as the network for this server, else fail loudly rather than pick at random.
    for destination in destinations:
        if isinstance(destination, dict) and destination.get("network") == "coolify":
            return str(destination.get("uuid"))
    raise UnsupportedResource(
        f"server {server_uuid} has {len(destinations)} docker destinations and none is "
        "the default 'coolify' network",
        hint="Pass --destination explicitly; we will not guess which one you meant.",
    )


async def ensure_project(api: CoolifyClient, name: str) -> str:
    """Find or create a project by name. Returns its uuid."""
    for project in await api.list_projects():
        if project.get("name") == name or project.get("uuid") == name:
            return str(project["uuid"])
    created = await api.post("/projects", {"name": name})
    uuid = (created or {}).get("uuid")
    if not uuid:
        raise CoolifyApiError(f"creating project {name!r} returned no uuid", body=created)
    log.info("api.project.created", name=name, uuid=uuid)
    return str(uuid)


async def ensure_environment(api: CoolifyClient, project_uuid: str, name: str) -> str:
    """Find or create an environment within a project. Returns its name."""
    project = await api.get_project(project_uuid)
    for environment in project.get("environments") or []:
        if isinstance(environment, dict) and environment.get("name") == name:
            return name
    await api.post(f"/projects/{project_uuid}/environments", {"name": name})
    log.info("api.environment.created", project=project_uuid, name=name)
    return name


# ── create ───────────────────────────────────────────────────────────────────


def _drop_unsendable_description(
    body: dict[str, Any], source: dict[str, Any], *, version: Version | None
) -> None:
    """Leave out a description the 4.7.0 create would refuse — a 422 for the WHOLE
    resource over prose. The decision is fidelity.unsendable_description's; the
    plan said so (fidelity.description_warning)."""
    if fidelity.unsendable_description(source, version=version):
        body.pop("description", None)


async def create_database(
    api: CoolifyClient,
    snapshot: ResourceSnapshot,
    placement: Placement,
    source: dict[str, Any],
    *,
    version: Version | None = None,
) -> str:
    """Create a standalone database. Returns the new uuid.

    ``image`` is pinned from the source deliberately: ``StandalonePostgresql``'s
    ``created`` hook parses the tag (``/:(?:pg)?(\\d+)/i``) to decide between
    ``/var/lib/postgresql`` (>=18) and ``/var/lib/postgresql/data``. An unpinned
    image can put the mount path somewhere the mirrored bytes are not.

    ``version`` is the instance's release: the body carries what IT accepts
    (domain/coolify_versions.py), and nothing an unknown one might refuse.
    """
    if snapshot.engine is None:
        raise UnsupportedResource(f"database {snapshot.name!r} has no engine")

    body = filter_for(
        {**source, **placement.as_body()}, f"databases/{snapshot.engine.value}", version
    )
    body["name"] = snapshot.name
    body["instant_deploy"] = False
    _drop_unsendable_description(body, source, version=version)
    # The GET returns the stored plaintext config; the create validates base64.
    _encode_base64_fields(body, _BASE64_DATABASE_FIELDS)
    if snapshot.image:
        body["image"] = snapshot.image
    # A public port on the source would collide or expose the target prematurely.
    body.pop("public_port", None)
    body["is_public"] = False

    _check(body, frozenset({"project_uuid", "server_uuid"}), f"database {snapshot.name!r}")

    created = await api.post(f"/databases/{snapshot.engine.value}", body)
    uuid = (created or {}).get("uuid")
    if not uuid:
        raise CoolifyApiError(f"creating database {snapshot.name!r} returned no uuid", body=created)
    log.info("api.database.created", name=snapshot.name, uuid=uuid, image=snapshot.image)
    return str(uuid)


async def finish_database_target(
    api: CoolifyClient,
    source: dict[str, Any],
    target_uuid: str,
    *,
    version: Version | None,
    target_log_drain: bool,
) -> dict[str, Any]:
    """Give a created database the settings no create array takes. Returns the body.

    One PATCH, sent only after the engine journaled the uuid — a write that
    fails here costs the target, which the rollback knows about — and only when
    there is something to carry (fidelity.database_settings_patch: 4.5.1+). It
    sends no ``instant_deploy`` and no ``is_public``, so it starts nothing.
    """
    body = fidelity.database_settings_patch(
        source, version=version, target_log_drain=target_log_drain
    )
    if not body:
        return body
    await api.update_resource(
        "databases", target_uuid, filter_body(body, fields_for("databases.update", version))
    )
    log.info("api.database.settings_carried", target=target_uuid, fields=sorted(body))
    return body


async def create_service(
    api: CoolifyClient,
    snapshot: ResourceSnapshot,
    placement: Placement,
    source: dict[str, Any],
    *,
    version: Version | None = None,
) -> str:
    """Create a service, from a template or from raw compose. Returns the new uuid.

    ``type`` and ``docker_compose_raw`` are mutually exclusive upstream: sending
    both is a 422. A template service is still created from ``type`` — that is
    what keeps its ``service_type``, and with it the template's identity — and
    then given the source's compose (:func:`carry_source_compose`), so both kinds
    need that compose before anything is created.
    """
    is_custom = snapshot.kind is ResourceKind.SERVICE_COMPOSE
    endpoint = "services/compose" if is_custom else "services/template"

    if not snapshot.docker_compose_raw:
        raise UnsupportedResource(
            f"service {snapshot.name!r} has no compose to copy",
            hint=(
                "This usually means the API token lacks read:sensitive, which makes "
                "Coolify omit docker_compose_raw with no error."
            ),
        )

    body = filter_for({**source, **placement.as_body()}, endpoint, version)
    body["name"] = snapshot.name
    body["instant_deploy"] = False
    _drop_unsendable_description(body, source, version=version)

    if is_custom:
        body.pop("type", None)
        body["docker_compose_raw"] = _encode_compose(snapshot.docker_compose_raw)
    else:
        body.pop("docker_compose_raw", None)
        body["type"] = snapshot.service_type

    _check(body, frozenset({"project_uuid", "server_uuid"}), f"service {snapshot.name!r}")

    created = await api.post("/services", body)
    uuid = (created or {}).get("uuid")
    if not uuid:
        raise CoolifyApiError(f"creating service {snapshot.name!r} returned no uuid", body=created)

    # Nothing else is written here. connect_to_docker_network and the domains go
    # in ONE follow-up PATCH (finish_service_target), which the engine sends only
    # after it has journaled this uuid: a write that fails here would strand a
    # target no rollback knows about.
    log.info("api.service.created", name=snapshot.name, uuid=uuid, custom_compose=is_custom)
    return str(uuid)


async def carry_source_compose(
    api: CoolifyClient,
    snapshot: ResourceSnapshot,
    target_uuid: str,
    *,
    version: Version | None = None,
) -> list[str]:
    """Give a template service's target the SOURCE's compose. Returns leftover parts.

    The ``type`` create builds the target from the instance's CURRENT catalog,
    which the CDN refreshes for every instance whatever its release: v4.7.0's sync
    moved getoutline from postgres:12 to 16 on the same volume key and mount
    (templates/compose/getoutline.yaml v4.6.0:91 vs v4.7.0:91) and rewired
    litellm's and ente's secrets. Our pairing and mount checks pass such a target
    and it fails after the stop — or comes up with other credentials. The
    source's own compose is what its data belongs to, so the target runs that.

    One ``PATCH /services/{target}`` with only ``docker_compose_raw``, base64
    like the compose create (``services.update`` takes it on every release),
    sent once the engine journaled the uuid, before anything reads the target's
    part names. The update validates and saves it, then re-parses
    (ServicesController v4.1.2:996-1046, v4.4.0:1263-1313, v4.5.0:1285-1338,
    v4.6.0:1277-1333, v4.7.0:1287-1343). A part of the same name keeps its row and
    file contents, and its volume row takes the source's mount path (the
    LocalPersistentVolume updateOrCreate is keyed by name and part, parsers.php
    v4.7.0:3139-3150). Without ``urls`` no updateCompose runs (only
    applyServiceUrls calls it, v4.5.0:214), so 4.5-4.6's dotted-path image write
    never sees this PATCH. Before 4.4 the update re-dumps the compose
    (v4.1.2:1014-1015), as the compose create does.

    The env rows the template generated stay through the re-parse. copy_envs
    overwrites those the source has too; the others would reach every container
    through the .env, so they are deleted here (:func:`_drop_template_envs`) —
    before finish_service_target's urls PATCH, whose rows (4.5+) the target's
    own URLs derive and which therefore stay.

    Idempotent and resume-safe as a whole: a resumed CREATE deletes every target
    the journal names before it starts over (steps._undo_interrupted_attempt).

    Returns the target's parts the source's compose lacks and Coolify does not
    flag (fidelity.leftover_template_parts: before 4.7.0 only), logged by name.
    """
    raw = snapshot.docker_compose_raw
    if not raw:
        # create_service refused this before creating anything.
        raise UnsupportedResource(f"service {snapshot.name!r} has no compose to copy")
    body = filter_body(
        {"docker_compose_raw": _encode_compose(raw)}, fields_for("services.update", version)
    )
    await api.update_resource("services", target_uuid, body)
    left = fidelity.leftover_template_parts(await api.get_resource("services", target_uuid), raw)
    if left:
        log.warning(
            "api.service.template_parts_left",
            name=snapshot.name,
            target=target_uuid,
            parts=left,
            hint=(
                "the current template has parts the source's compose does not. They "
                "run nothing, but Coolify before 4.7.0 counts them in the status: the "
                "started target reads degraded, and its scheduled tasks are skipped "
                "while it is not 'running'. Coolify 4.7.0+ flags and ignores them."
            ),
        )
    await _drop_template_envs(api, snapshot, target_uuid)
    log.info("api.service.compose_carried", name=snapshot.name, target=target_uuid)
    return left


async def _drop_template_envs(
    api: CoolifyClient, snapshot: ResourceSnapshot, target_uuid: str
) -> list[str]:
    """Delete a template target's env rows whose key the source has none of. Returns the keys.

    What decides it is fidelity.leftover_template_envs; this only reads both lists
    and deletes, logging key names, never a value. A row without a uuid cannot
    be deleted and would reach every container, so it refuses — inside CREATE,
    before the stop, and the created target is deleted.
    """
    rows = fidelity.leftover_template_envs(
        await api.get_envs("services", target_uuid),
        await api.get_envs("services", snapshot.uuid),
    )
    if undeletable := [key for key, env_uuid in rows if not env_uuid]:
        raise UnsupportedResource(
            f"service {snapshot.name!r}: the target has template variable(s) "
            f"{undeletable} the source does not, and Coolify gave them no uuid to delete",
            hint=(
                "Every variable of a service reaches all its containers, so these "
                "would change what the target runs. The source was never stopped and "
                "keeps serving; the created target will be deleted."
            ),
        )
    for _, env_uuid in rows:
        await api.delete_env("services", target_uuid, env_uuid)
    keys = [key for key, _ in rows]
    if keys:
        log.info(
            "api.service.template_envs_dropped", name=snapshot.name, target=target_uuid, keys=keys
        )
    return keys


_GIT_URL_PREFIXES = ("https://", "http://", "git://", "git@")


def public_git_url(git_repository: str) -> str:
    """A full git URL for the ``/applications/public`` route.

    Coolify stores a PUBLIC app's repo as the short ``owner/repo`` form: on create
    it parses the URL and keeps only the path (``ApplicationsController`` does
    ``git_repository = segment(1)/segment(2)`` and sets the default GitHub source).
    But the same endpoint validates ``git_repository`` with ``ValidGitRepositoryUrl``
    — it must be a full URL. So a public app that GETs back as ``owner/repo`` is
    rejected on re-create with "must start with https://…". We rebuild the
    github.com URL (Coolify's default public source); anything already a URL is left
    untouched. The private-github-app / deploy-key routes accept the short form, so
    this is only for ``public``.
    """
    if git_repository.startswith(_GIT_URL_PREFIXES):
        return git_repository
    return f"https://github.com/{git_repository.strip('/')}"


def _remap_domains(
    fqdn: str | None, *, source_wildcard: str | None, target_wildcard: str | None
) -> str:
    """Rewrite a comma-separated fqdn onto the target server. PURE.

    Server-bound URLs — those under the SOURCE server's wildcard — are rewritten
    onto the target's wildcard (``pdf-tool.app.0046-20…`` -> ``…app.0047-20…``),
    so the app keeps its subdomain on the new host. Custom domains are carried
    verbatim: they are server-independent and move by a DNS cutover, which the
    DNS gate reasons about separately. Returns a comma-separated list of full
    URLs, or ``""`` when there is nothing to set (Coolify then auto-generates a
    target-wildcard URL via ``autogenerate_domain``).
    """
    if not fqdn:
        return ""
    urls: list[str] = []
    for part in str(fqdn).split(","):
        stripped = part.strip()
        host = normalise_host(stripped)
        if host is None:
            continue
        if dns_wildcard.under_wildcard(host, source_wildcard):
            # Server-bound: rewrite onto the target's wildcard. If the target has
            # no wildcard we cannot place it there — drop it (carrying the
            # source-bound host would point the target at the SOURCE) and let
            # Coolify auto-generate a working URL via autogenerate_domain.
            remapped = dns_wildcard.remap_host(host, source_wildcard, target_wildcard)
            if remapped:
                urls.append(_with_host(stripped, remapped))
        else:
            # Custom (or, with no source wildcard known, treated as custom): it is
            # server-independent and moves with the app verbatim.
            urls.append(stripped)
    # Dedup while preserving order — a source can list the same host twice.
    return ",".join(dict.fromkeys(urls))


def _with_host(url: str, host: str) -> str:
    """``url`` with its host replaced, keeping scheme, port and path. PURE.

    The port is the one that matters: Coolify routes a domain written with
    ``:8080`` to 8080 (from 4.3.15 by moving it into a hidden per-domain
    override on save) and everything else to the first exposed port. Rebuilding
    the URL from the bare host silently moved such an app onto the wrong port.
    """
    parts = urlsplit(url if "://" in url else f"https://{url}")
    try:
        port = f":{parts.port}" if parts.port else ""
    except ValueError:
        port = ""
    return f"{parts.scheme or 'https'}://{host}{port}{parts.path.rstrip('/')}"


#: Moved to the pure domain layer; the old private name stays so callers (and
#: their tests) keep working.
_parse_compose_domains = domains.compose_domains


def target_domain_values(
    value: object,
    *,
    source_wildcard: str | None,
    target_wildcard: str | None,
) -> tuple[str, str]:
    """What CREATE sends for one domain string, and what the claim sends. PURE.

    Generated hosts are dropped (they name the source's IP), server-bound ones
    rewritten onto the target's wildcard (:func:`_remap_domains`), and custom
    ones carried verbatim — but only in the SECOND value. The target is created
    without its source's custom hosts, which the source still holds, and claims
    them once its gates passed (:func:`claim_application_domains`).
    """
    kept = domains.without_generated(value)
    claim = _remap_domains(kept, source_wildcard=source_wildcard, target_wildcard=target_wildcard)
    create = _remap_domains(
        domains.without_custom(kept, source_wildcard=source_wildcard),
        source_wildcard=source_wildcard,
        target_wildcard=target_wildcard,
    )
    return create, claim


def _compose_domains_body(
    raw: object,
    *,
    source_wildcard: str | None,
    target_wildcard: str | None,
    with_custom: bool = True,
) -> list[dict[str, str]] | None:
    """Rewrite a compose app's per-service domains for the target. PURE.

    The create route wants an ARRAY of ``{name, domain}`` (it 422s on ``domains``
    for a dockercompose app), and so does the update. Read the source's
    per-service domains, remap each with :func:`target_domain_values` — the
    create body without the custom hosts (``with_custom=False``), the claim body
    with them — and return the array. ``None`` when there is nothing to send.
    """
    parsed = _parse_compose_domains(raw)
    if not parsed:
        return None
    out: list[dict[str, str]] = []
    for name, domain in parsed.items():
        create, claim = target_domain_values(
            domain, source_wildcard=source_wildcard, target_wildcard=target_wildcard
        )
        out.append({"name": name, "domain": claim if with_custom else create})
    return out


def source_restore_body(
    snapshot: ResourceSnapshot,
    source: dict[str, Any],
    *,
    source_wildcard: str | None,
    version: Version | None = None,
    source_envs: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """The body that gives a source back its domains, journalled before CREATE writes.

    Applications: their original domains (:func:`domains.restore_body`). Services:
    the original URLs of their sub-applications holding custom hosts, and the
    route-key rows holding one (:func:`service_restore_body`; ``source_envs`` is
    the service's env list). ``None`` when there is nothing to give back.
    """
    if snapshot.collection == "services":
        return service_restore_body(
            source, source_wildcard=source_wildcard, source_envs=source_envs
        )
    return domains.restore_body(snapshot, source, version=version)


def _holder_refusal(
    name: str, kind: str, exc: CoolifyApiError, own: Collection[str]
) -> CoolifyApiError:
    """The refusal for a claim that some resource NOT ours blocks."""
    held = "; ".join(domains.foreign_holders(exc.body, own)) or "Coolify named no holder"
    return CoolifyApiError(
        f"{kind} {name!r}: the target cannot claim its domain(s), held elsewhere: {held}",
        status_code=409,
        body=exc.body,
        hint=(
            "Another resource of this team — or the Coolify instance itself — holds "
            "it; the uuid tells it apart from the source, which may carry the same "
            "name. Free it there, then migrate again: this tool forces a domain away "
            "only from this migration's own sources and targets. The source was "
            "never stopped and keeps serving; the created target will be deleted."
        ),
    )


async def claim_application_domains(
    api: CoolifyClient,
    snapshot: ResourceSnapshot,
    placement: Placement,
    source: dict[str, Any],
    target_uuid: str,
    *,
    own: Collection[str],
) -> list[str]:
    """Let an application TARGET take its source's custom hosts. Returns them.

    Phase two of a two-phase claim, on every release: the target was created
    without the hosts its source still holds, and has passed its gates. One
    PATCH sets its full domain list (``domains``, or ``docker_compose_domains``
    for a dockercompose app); a 409 is retried ONCE with
    ``force_domain_override``, and only when :func:`domains.only_own_holders`
    says every holder is ours. Two upstream facts make it a PATCH, not the
    create: before v4.5.0 a dockercompose CREATE strips the flag before its
    conflict check reads it (bootstrap/helpers/api.php v4.4.0:459, checked at
    ApplicationsController v4.4.0:1518; fixed v4.5.0:1329-1330), whereas the
    UPDATE checks before it strips at every tag (v4.1.2:2522/2591 vs :2657,
    v4.4.0:3409/3478 vs :3569, v4.5.0:3589/3658 vs :3749). And the update keeps
    compose entries only for services in the loaded compose (v4.5.0:3667-3682),
    which the compose gate has just proven.

    Then the target is read back: Coolify ignores ``domains`` on a server whose
    proxy should not run, and drops compose entries for unknown services
    (v4.5.0:3566, :3672), so a 2xx alone proves nothing. A host the target does
    not hold refuses CREATE — before QUIESCE, so the source never stopped.

    The SOURCE is not touched: it keeps every host until FINALIZE.
    """
    hosts = domains.resource_custom_hosts(
        snapshot, source, source_wildcard=placement.source_wildcard
    )
    if not hosts:
        return []
    body: dict[str, Any]
    if snapshot.kind is ResourceKind.APP_GIT_COMPOSE:
        entries = _compose_domains_body(
            source.get("docker_compose_domains"),
            source_wildcard=placement.source_wildcard,
            target_wildcard=placement.target_wildcard,
        )
        body = {"docker_compose_domains": entries or []}
    else:
        _, claim = target_domain_values(
            source.get("fqdn"),
            source_wildcard=placement.source_wildcard,
            target_wildcard=placement.target_wildcard,
        )
        body = {"domains": claim}

    try:
        await api.update_resource("applications", target_uuid, body)
    except CoolifyApiError as exc:
        if exc.status_code != 409:
            raise
        if not domains.only_own_holders(exc.body, own):
            raise _holder_refusal(snapshot.name, "application", exc, own) from exc
        log.info("api.application.domains_forced", name=snapshot.name, target=target_uuid)
        await api.update_resource(
            "applications", target_uuid, {**body, "force_domain_override": True}
        )

    target = await api.get_resource("applications", target_uuid)
    held = domains.held_hosts(target)
    missing = [h for h in hosts if h not in held]
    if missing:
        raise UnsupportedResource(
            f"application {snapshot.name!r}: the target does not hold {missing} after "
            "claiming its domains",
            hint=(
                "Coolify accepted the domains but did not keep them — its proxy is off on "
                "the target server (domains are ignored then), or a compose service of "
                "that name no longer exists in the target's compose. The source was "
                "never stopped and keeps every domain; the created target will be "
                "deleted. Fix the target server's proxy or the compose, then migrate again."
            ),
        )
    log.info(
        "api.application.domains_claimed", name=snapshot.name, target=target_uuid, hosts=hosts
    )
    return hosts


async def restore_application_domains(
    api: CoolifyClient, uuid: str, body: dict[str, Any]
) -> bool:
    """Give an application back the domains in ``body``, PATCHing only a difference.

    GET, compare (:func:`domains.restore_patch`), and PATCH only when the source
    does not already hold them — before FINALIZE that is every rollback, which
    therefore writes nothing to the source. A ``force_domain_override`` in
    ``body`` is passed on (the caller's 409 retry). Returns whether a PATCH was
    sent.
    """
    current = await api.get_resource("applications", uuid)
    wanted = {k: v for k, v in body.items() if k != "force_domain_override"}
    patch = domains.restore_patch(wanted, current)
    if patch is None:
        log.debug("api.application.domains_unchanged", uuid=uuid)
        return False
    if body.get("force_domain_override"):
        patch["force_domain_override"] = True
    await api.update_resource("applications", uuid, patch)
    log.info("api.application.domains_restored", uuid=uuid)
    return True


def _unrewritable_server_bound(
    fqdn: str | None, *, source_wildcard: str | None, target_wildcard: str | None
) -> list[str]:
    """Server-bound hosts that could NOT be rewritten, because the target has no
    wildcard to place them on. PURE.

    These get dropped by :func:`_remap_domains` and Coolify then auto-generates a
    sslip.io URL instead of the expected ``…{target-wildcard}`` one — a degraded
    but functional outcome the operator should see, not discover later.
    """
    if not fqdn or not source_wildcard or target_wildcard:
        return []
    out: list[str] = []
    for part in str(fqdn).split(","):
        host = normalise_host(part.strip())
        if host and dns_wildcard.under_wildcard(host, source_wildcard):
            out.append(host)
    return out


#: ApplicationSetting::rollingUpdateDrainSeconds clamps to 0..MAX (v4.5.1:174-177,
#: constants.php:66-67), and the create validates `integer|min:0|max:300`.
_MAX_DRAIN_SECONDS = 300


def _drain_seconds(value: object) -> int | None:
    """The source's rolling-update drain as the create accepts it: what the source
    effectively waits, clamped like Coolify clamps it. None when not a number."""
    if isinstance(value, bool) or not isinstance(value, int | str):
        return None
    try:
        seconds = int(value)
    except ValueError:
        return None
    return min(max(seconds, 0), _MAX_DRAIN_SECONDS)


async def create_application(
    api: CoolifyClient,
    snapshot: ResourceSnapshot,
    placement: Placement,
    source: dict[str, Any],
    *,
    version: Version | None = None,
) -> str:
    """Create an application. Returns the new uuid.

    The body carries what the route accepts on ``version``, including the
    settings a release takes flat while its GET nests them under ``settings``
    (domain/coolify_versions.py).
    """
    route = create_route(snapshot.kind, auth=snapshot.git_auth)
    segment = route.rsplit("/", 1)[1]

    body = filter_for({**source, **placement.as_body()}, f"applications/{segment}", version)
    body["name"] = snapshot.name
    body["instant_deploy"] = False
    # Auto-deploy OFF whatever the source has: a push (the same GitHub App
    # repository, the same manual webhook secrets) must not start the target
    # before the DNS gate. FINALIZE gives it the source's value back.
    allowed = fields_for(f"applications/{segment}", version)
    body.update(filter_body(dict(deploy_triggers.TARGET_CREATE), allowed))
    _drop_unsendable_description(body, source, version=version)

    # Readonly labels OFF (4.5.1+) keeps the source's labels verbatim on the
    # target. Only when they route nothing but the app's own custom domains —
    # otherwise the target is created with Coolify's default (ON), regenerating
    # its labels from its own domains, and the plan said so.
    if body.get("is_container_label_readonly_enabled") is False and (
        fidelity.labels_route_beyond_domains(source, source_wildcard=placement.source_wildcard)
    ):
        body.pop("is_container_label_readonly_enabled")
    if "rolling_update_drain_seconds" in body:
        drain = _drain_seconds(body["rolling_update_drain_seconds"])
        if drain is None:
            body.pop("rolling_update_drain_seconds")
        else:
            body["rolling_update_drain_seconds"] = drain

    # The image route sets the build pack itself, and every create validates a
    # SENT build_pack against BuildPackTypes, which has no 'dockerimage'
    # (sharedDataApplications, helpers/api.php v4.1.2:95 .. v4.5.0:192). The
    # source GET reports 'dockerimage', so carrying it 422'd every image app.
    if segment == "dockerimage":
        body.pop("build_pack", None)

    # From 4.6.0 the source's image name 422s this create (the name is unique in
    # the team for a building application, and the source still holds it). The plan
    # reported this, and refused a target that could not deploy without a name.
    if fidelity.unshareable_image_name(source, version=version):
        body.pop("docker_registry_image_name", None)
        body.pop("docker_registry_image_tag", None)

    # The GET never carries these — it serialises source_type/source_id and
    # private_key_id, which the PLANNER resolved into the uuids the private
    # create routes require. Without them the filtered body cannot satisfy
    # APPLICATION_ROUTE_REQUIRED and _check below refuses, loudly.
    if snapshot.github_app_uuid:
        body["github_app_uuid"] = snapshot.github_app_uuid
    if snapshot.private_key_uuid:
        body["private_key_uuid"] = snapshot.private_key_uuid

    # Public git apps come back short (owner/repo) but the public route needs a URL.
    if segment == "public" and body.get("git_repository"):
        body["git_repository"] = public_git_url(str(body["git_repository"]))

    # Rewrite the URLs onto the TARGET rather than dropping or copying them.
    # Server-bound URLs (under the source server's wildcard) move to the target's
    # wildcard so the app keeps its subdomain on the new host. coolify-mover
    # copies fqdn verbatim, pointing two servers at the same server-bound
    # hostname — which can never work: the wildcard binds it to one server.
    # Custom domains are NOT in the create: the source still holds them, and the
    # target claims them once it passed its gates (claim_application_domains) —
    # make-before-break, so no Coolify-managed DNS record ever loses its last
    # holder. Generated (sslip.io) hosts name the source's IP and are dropped.
    # Read from the SOURCE, not the filtered body: Coolify stores the URL in the
    # `fqdn` column, which is not a create input (``domains`` is) and so is
    # filtered out of `body`.
    raw_fqdn = source.get("fqdn") or source.get("domains")
    target_domains, _ = target_domain_values(
        raw_fqdn,
        source_wildcard=placement.source_wildcard,
        target_wildcard=placement.target_wildcard,
    )
    dropped = _unrewritable_server_bound(
        raw_fqdn,
        source_wildcard=placement.source_wildcard,
        target_wildcard=placement.target_wildcard,
    )
    if dropped:
        log.warning(
            "api.application.wildcard_unresolved",
            name=snapshot.name,
            hosts=dropped,
            hint=(
                "target server has no wildcard_domain — the URL falls back to sslip.io. "
                "Configure it on the server, or pass --target-wildcard."
            ),
        )
    body.pop("fqdn", None)
    if target_domains:
        body["domains"] = target_domains
    else:
        body.pop("domains", None)

    if snapshot.kind is ResourceKind.APP_GIT_COMPOSE:
        # build_pack=dockercompose loads the compose from git (drop the raw) and
        # REJECTS `domains` — per-service domains live in docker_compose_domains,
        # which the create route wants as an ARRAY of {name, domain}. Remap the
        # server-bound URLs inside onto the target; the custom ones are claimed
        # after the compose gate (a forced compose CREATE is ignored before 4.5).
        body.pop("docker_compose_raw", None)
        body.pop("domains", None)
        compose_domains = _compose_domains_body(
            source.get("docker_compose_domains"),
            source_wildcard=placement.source_wildcard,
            target_wildcard=placement.target_wildcard,
            with_custom=False,
        )
        if compose_domains:
            body["docker_compose_domains"] = compose_domains
        else:
            body.pop("docker_compose_domains", None)

    # custom_labels / custom_nginx_configuration / dockerfile come back plaintext
    # but the create route validates + decodes them as base64.
    _encode_base64_fields(body)

    # A domain-less stack (e.g. one reached only through a cloudflared tunnel)
    # must STAY domain-less. Coolify auto-generates a wildcard/sslip.io domain
    # when none is given (autogenerate_domain defaults to true), which would plant
    # a URL the source never had. Suppress it when the SOURCE itself had no
    # domains, and when the claim will set them (custom hosts, nothing else to
    # create with) — not when we merely dropped a server-bound or generated URL
    # we could not carry, where the generated fallback is the wanted behaviour.
    source_has_domains = bool(source.get("fqdn")) or bool(
        _parse_compose_domains(source.get("docker_compose_domains"))
    )
    claims_later = bool(
        domains.resource_custom_hosts(snapshot, source, source_wildcard=placement.source_wildcard)
    )
    if not source_has_domains or (claims_later and not target_domains):
        body["autogenerate_domain"] = False

    required = frozenset({"project_uuid", "server_uuid"}) | APPLICATION_ROUTE_REQUIRED[segment]
    _check(body, required, f"application {snapshot.name!r} via {route}")

    created = await api.post(route, body)
    uuid = (created or {}).get("uuid")
    if not uuid:
        raise CoolifyApiError(
            f"creating application {snapshot.name!r} returned no uuid", body=created
        )
    log.info("api.application.created", name=snapshot.name, uuid=uuid, route=route)
    return str(uuid)


async def create_resource(
    api: CoolifyClient,
    snapshot: ResourceSnapshot,
    placement: Placement,
    source: dict[str, Any],
    *,
    version: Version | None = None,
) -> str:
    """Dispatch to the right create call for this kind. Returns the new uuid.

    ``version`` is the release the plan was made for; ``None`` (unknown) sends
    only what every validated release accepts.
    """
    if snapshot.kind is ResourceKind.DATABASE:
        return await create_database(api, snapshot, placement, source, version=version)
    if snapshot.kind in (ResourceKind.SERVICE_TEMPLATE, ResourceKind.SERVICE_COMPOSE):
        return await create_service(api, snapshot, placement, source, version=version)
    return await create_application(api, snapshot, placement, source, version=version)


# ── service domains ──────────────────────────────────────────────────────────
#
# A service's domains live on its SUB-APPLICATIONS (service_applications.fqdn);
# the services GET has no fqdn of its own. That column is what the target's proxy
# labels are generated from (parsers.php v4.5.0:3389) and what every directly
# declared SERVICE_FQDN_*/SERVICE_URL_* row is rebuilt from on each parse
# (v4.5.0:2626-2723), so it is the thing to carry. The one write path valid on
# every release in range is PATCH /services/{uuid} `urls`, items exactly
# {name, url} ('array:name,url', ServicesController v4.1.2:971, v4.5.0:1259);
# the per-sub-application PATCH exists only from 4.2.0.
#
# Make-before-break, exactly like applications (domain/domains.py): the target
# takes the source's hosts with force_domain_override, and only when every
# conflicting holder is this migration's own. Nothing is written to the live
# source before FINALIZE: no re-parse of its compose, no 4.5 updateCompose
# rewrite of its env rows, no managed-DNS release job (4.4+) deleting a record it
# still serves — and nothing for a rollback before FINALIZE to put back.


def service_app_urls(source: dict[str, Any]) -> dict[str, str]:
    """``{sub-application name: "url,url"}`` as the source routes them. PURE.

    Decided per comma part (:func:`_routed_url`), because neither field alone is
    right on every release in range:

    * from 4.3.15 a saved domain's explicit port moves into the hidden
      ``domain_port_overrides`` and ``fqdn`` comes back portless, while the
      appended ``url`` re-composes it (ServiceApplication v4.5.0:18,215-242);
    * on 4.3.15-4.3.17 that accessor returned the port-STRIPPED canonical for a
      domain without an override entry — a row saved before 4.3.15 whose port is
      still inline in ``fqdn`` (the migration moves no data, and the proxy keeps
      honouring the inline port) — fixed in 4.3.18 (``return $url``);
    * before 4.3.15 the port is inline in ``fqdn`` and ``url`` is absent.

    Carrying a portless value routes the target to the first exposed port.
    """
    out: dict[str, str] = {}
    for app in source.get("applications") or []:
        if not isinstance(app, dict) or not app.get("name"):
            continue
        value = _routed_url(app.get("url"), app.get("fqdn"))
        if value:
            out[str(app["name"])] = value
    return out


def _parts_of(raw: object) -> list[str]:
    return [p.strip() for p in raw.split(",") if p.strip()] if isinstance(raw, str) else []


def _explicit_port(part: str) -> int | None:
    try:
        return urlsplit(part if "://" in part else f"//{part}").port
    except ValueError:
        return None


def _routed_url(url: object, fqdn: object) -> str:
    """One sub-application's routed URL list: per part, ``fqdn``'s when it names a port.

    ``url`` maps ``fqdn``'s parts one to one and in order, so the two are paired
    by index. Lists that do not pair (one absent, a different count) fall back
    to ``url``, then ``fqdn``.
    """
    url_parts, fqdn_parts = _parts_of(url), _parts_of(fqdn)
    if url_parts and len(url_parts) == len(fqdn_parts):
        return ",".join(
            f if _explicit_port(f) is not None else u
            for u, f in zip(url_parts, fqdn_parts, strict=True)
        )
    return ",".join(url_parts or fqdn_parts)


#: Moved to the pure domain layer (applications drop generated hosts too).
_drop_generated = domains.without_generated


def _url_key(value: str) -> tuple[str, ...]:
    """A URL list in comparable form: Coolify lowercases and strips the slash."""
    return tuple(p.strip().rstrip("/").lower() for p in value.split(",") if p.strip())


def service_custom_urls(
    source: dict[str, Any], *, source_wildcard: str | None
) -> list[dict[str, str]]:
    """``[{name, url}]`` for the sub-applications holding a CUSTOM host. PURE.

    Custom hosts are the only ones source and target both claim: a server-bound
    host is remapped onto the target's wildcard and a generated one is not
    carried. Each entry keeps the sub-application's full original ``url`` —
    server-bound and generated parts included — because that is what a restore
    has to put back.
    """
    out: list[dict[str, str]] = []
    for name, value in service_app_urls(source).items():
        if domains.custom_hosts(value, source_wildcard=source_wildcard):
            out.append({"name": name, "url": value})
    return out


def service_restore_body(
    source: dict[str, Any],
    *,
    source_wildcard: str | None,
    source_envs: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """The body that gives the source back its custom URLs, or ``None``. PURE.

    Journaled as ``parked_domains`` before any write for the resource. Nothing
    touches a service's domains before FINALIZE, so a rollback before it finds
    the source unchanged and :func:`restore_service_urls` sends nothing; the
    body matters once FINALIZE has released the hosts — its sub-application URLs
    (``urls``) and the route-key rows of a SPECIFIC_SERVICES image
    (``route_envs``, :func:`service_route_urls`).
    """
    body: dict[str, Any] = {}
    if urls := service_custom_urls(source, source_wildcard=source_wildcard):
        body["urls"] = urls
    route = service_route_urls(
        source_envs or [],
        route_keys=route_env_keys(source.get("applications")),
        source_wildcard=source_wildcard,
    )
    if route:
        body["route_envs"] = route
    return body or None


def service_route_urls(
    envs: list[dict[str, Any]], *, route_keys: Collection[str], source_wildcard: str | None
) -> list[dict[str, str]]:
    """``[{key, url}]`` of the route-key rows that hold a CUSTOM host. PURE.

    A SPECIFIC_SERVICES image (minio, logto, garage, silo) is routed from these
    rows, not from its sub-application's fqdn (dns/extract.py
    ``SPECIFIC_SERVICE_ROUTE_KEYS``), so a kept source holds those hosts through
    them. Rows of keys the stack's images do not route from are none of ours, a
    locked row (no ``value``) cannot be read, and a value with credentials in it
    is never journalled — each is left alone. The value is journalled under
    ``url``: the journal refuses a ``value`` key.
    """
    out: list[dict[str, str]] = []
    for env in envs:
        key = str(env.get("key") or "")
        value = env.get("value")
        if key not in route_keys or env.get("is_preview") or not isinstance(value, str):
            continue
        if any("@" in urlsplit(p if "://" in p else f"//{p}").netloc for p in value.split(",")):
            continue
        if domains.custom_hosts(value, source_wildcard=source_wildcard):
            out.append({"key": key, "url": value})
    return out


def service_urls_body(
    source: dict[str, Any],
    *,
    target_names: Collection[str],
    source_wildcard: str | None,
    target_wildcard: str | None,
) -> tuple[list[dict[str, str]], list[str]]:
    """The target's ``urls`` entries, and the source sub-applications it lacks. PURE.

    Generated hosts are dropped, server-bound ones rewritten onto the target's
    wildcard, custom ones carried verbatim — port and path kept
    (:func:`_remap_domains`). A sub-application left with nothing is not sent, so
    the target keeps the URL its own parse generated. A name the target does not
    have lands in ``missing``: Coolify answers it with a 422 ("Service container
    with '{name}' not found.", ServicesController v4.1.2:94, v4.5.0:187).

    A part removed from the compose (4.7.0+, kinds.removed_from_compose) is
    skipped first: the target is built from that compose and has no such part,
    and the plan refused one that still holds a custom host
    (fidelity.removed_part_refusals), so what is left of it is not carried.
    """
    entries: list[dict[str, str]] = []
    missing: list[str] = []
    removed = fidelity.removed_part_names(source)
    for name, value in service_app_urls(source).items():
        if name in removed:
            continue
        url = _remap_domains(
            _drop_generated(value), source_wildcard=source_wildcard, target_wildcard=target_wildcard
        )
        if not url:
            continue
        if name not in target_names:
            missing.append(name)
            continue
        entries.append({"name": name, "url": url})
    return entries, missing


def sub_application_uuids(resource: dict[str, Any]) -> set[str]:
    """The uuids of a service GET's sub-applications. PURE.

    A service's domain conflict names the holding ServiceApplication, never the
    service (domains.php v4.1.2:226-232, v4.5.0:304-310), so these are what an
    own-holder set must contain. ``GET /services/{uuid}`` loads ``applications``
    (ServicesController v4.1.2:736, v4.5.0:885).
    """
    return {
        str(app["uuid"])
        for app in resource.get("applications") or []
        if isinstance(app, dict) and app.get("uuid")
    }


async def finish_service_target(
    api: CoolifyClient,
    snapshot: ResourceSnapshot,
    placement: Placement,
    source: dict[str, Any],
    target_uuid: str,
    *,
    own: Collection[str] = (),
    version: Version | None = None,
) -> set[str]:
    """Carry the source's domains and settings to a created service.

    The settings: its network flag, and from 4.5.1 its default COOLIFY_*
    variables turned off (``version``; domain/coolify_versions.py).

    One ``PATCH /services/{target}``, sent only after the engine journaled the
    uuid. Returns the target's sub-application uuids, which the caller adds to
    its own-holder set.

    On a 409 it retries ONCE with ``force_domain_override`` — and only when every
    holder is this migration's own (:func:`domains.only_own_holders` over ``own``
    plus the source's and the target's sub-applications). The source keeps its
    hosts until FINALIZE releases them. Any other holder (another resource of the
    team, the instance) is refused, naming each by type and uuid: forcing would
    put two routers on one host. Note the check is port-blind against a portless
    holder from 4.3.15 (the request key keeps its port, the stored fqdn lost it),
    so a port-bearing URL may never 409 at all; FINALIZE releases the source's
    copy either way.

    Then the target is read back and must hold every custom host: make-before-
    break needs the target to HOLD a host before the source may let it go.
    """
    target = await api.get_resource("services", target_uuid)
    target_apps = sub_application_uuids(target)
    names = {
        str(app["name"])
        for app in target.get("applications") or []
        if isinstance(app, dict) and app.get("name")
    }
    entries, missing = service_urls_body(
        source,
        target_names=names,
        source_wildcard=placement.source_wildcard,
        target_wildcard=placement.target_wildcard,
    )
    removed = fidelity.removed_part_names(source)
    for name, value in service_app_urls(source).items():
        dropped = _unrewritable_server_bound(
            value, source_wildcard=placement.source_wildcard, target_wildcard=placement.target_wildcard
        )
        if dropped and name not in removed:
            log.warning(
                "api.service.wildcard_unresolved",
                name=snapshot.name,
                sub_application=name,
                hosts=dropped,
                hint=(
                    "target server has no wildcard_domain — the URL falls back to sslip.io. "
                    "Configure it on the server, or pass --target-wildcard."
                ),
            )
    if missing:
        raise UnsupportedResource(
            f"service {snapshot.name!r}: the target has no sub-application(s) {sorted(missing)} "
            "to carry the source's domains to",
            hint=(
                "The target is built from the source's own compose, which does not "
                "declare these sub-applications: Coolify keeps a part whose name left "
                "the compose, with its domain (4.7.0+ flags it, older releases do not), "
                "so on the target that domain would be served by nothing. Clear the "
                "part's domain or delete the part in Coolify, then plan again. The "
                "source was never stopped and keeps serving; the created target will "
                "be deleted."
            ),
        )

    body: dict[str, Any] = {}
    allowed = fields_for("services.update", version)
    # Rejected on create before 4.5 (AGENTS.md), settable on update. Only when
    # true: the default is false, and a redundant write is just risk.
    if source.get("connect_to_docker_network"):
        body["connect_to_docker_network"] = True
    # From 4.5.1 only (the field 422s the whole PATCH before), and only when the
    # source turned the default COOLIFY_* variables off — on is the default.
    if (
        source.get("include_coolify_default_variables") is False
        and "include_coolify_default_variables" in allowed
    ):
        body["include_coolify_default_variables"] = False
    if entries:
        body["urls"] = entries
    if not body:
        return target_apps
    body = filter_body(body, allowed)

    holders = {*own, *sub_application_uuids(source), *target_apps, target_uuid}
    try:
        await api.update_resource("services", target_uuid, body)
    except CoolifyApiError as exc:
        if exc.status_code != 409:
            raise
        if not domains.only_own_holders(exc.body, holders):
            raise _holder_refusal(snapshot.name, "service", exc, holders) from exc
        log.info("api.service.urls_forced", name=snapshot.name, target=target_uuid)
        await api.update_resource(
            "services", target_uuid, {**body, "force_domain_override": True}
        )

    wanted: list[str] = []
    for entry in entries:
        wanted.extend(domains.custom_hosts(entry["url"], source_wildcard=placement.source_wildcard))
    if wanted:
        after = await api.get_resource("services", target_uuid)
        held = domains.held_hosts(after)
        lost = [h for h in dict.fromkeys(wanted) if h not in held]
        if lost:
            raise UnsupportedResource(
                f"service {snapshot.name!r}: the target does not hold {lost} after carrying "
                "its domains",
                hint=(
                    "Coolify accepted the URLs but did not keep them. The source was never "
                    "stopped and keeps every domain; the created target will be deleted."
                ),
            )
    log.info("api.service.urls_carried", name=snapshot.name, target=target_uuid, count=len(entries))
    if (redirects := fidelity.sub_application_redirects(source)) and "redirect" in fields_for(
        "service-applications.update", version
    ):
        await _carry_redirects(api, snapshot, target_uuid, redirects)
    return target_apps


async def _carry_redirects(
    api: CoolifyClient, snapshot: ResourceSnapshot, target_uuid: str, redirects: dict[str, str]
) -> None:
    """Give each target sub-application its source's www/non-www redirect (4.5.1+).

    After the URLs: Coolify refuses the redirect unless the sub-application
    already holds a www and a non-www host (fidelity.has_www_pair), so the target
    is read back first. One whose pair did not survive the carry (a server-bound
    host with no target wildcard to land on) is skipped and logged: the default
    'both' still serves both hosts.
    """
    target = await api.get_resource("services", target_uuid)
    by_name = {
        str(app["name"]): app
        for app in target.get("applications") or []
        if isinstance(app, dict) and app.get("name") and app.get("uuid")
    }
    for name, redirect in sorted(redirects.items()):
        app = by_name.get(name)
        if app is None or not fidelity.has_www_pair(app.get("url") or app.get("fqdn")):
            log.warning(
                "api.service.redirect_not_carried",
                name=snapshot.name,
                sub_application=name,
                redirect=redirect,
                hint="the target lacks the www/non-www pair; re-select the redirect by hand",
            )
            continue
        await api.patch(
            f"/services/{target_uuid}/applications/{app['uuid']}", {"redirect": redirect}
        )
        log.info(
            "api.service.redirect_carried", name=snapshot.name, sub_application=name, redirect=redirect
        )


async def restore_service_urls(api: CoolifyClient, uuid: str, body: dict[str, Any]) -> bool:
    """Give a service back the URLs in ``body``, PATCHing only what differs.

    Idempotent, and silent when nothing differs — the normal case, since nothing
    touches a service's domains before FINALIZE: a rollback before it finds the
    source as it was. Not writing then matters. Every PATCH re-parses the live
    source's compose (v4.5.0:1336-1342), and on 4.5 applyServiceUrls rewrites its
    SERVICE_URL_*/SERVICE_FQDN_* rows on the spot (updateCompose, v4.5.0:214).

    A ``force_domain_override`` in ``body`` is passed on (the caller's 409 retry).
    Returns whether a PATCH was sent.
    """
    sent = await _restore_route_envs(api, uuid, body.get("route_envs"))
    wanted = [e for e in body.get("urls") or [] if isinstance(e, dict) and e.get("name")]
    if not wanted:
        return sent
    source = await api.get_resource("services", uuid)
    present = {
        str(app.get("name")) for app in source.get("applications") or [] if isinstance(app, dict)
    }
    current = service_app_urls(source)
    diff: list[dict[str, str]] = []
    for entry in wanted:
        name, url = str(entry["name"]), str(entry.get("url") or "")
        if name not in present:
            # A 422 for one vanished container would fail the restore of all.
            log.warning("api.service.restore_skipped", uuid=uuid, sub_application=name)
            continue
        if _url_key(current.get(name, "")) != _url_key(url):
            diff.append({"name": name, "url": url})
    if not diff:
        log.debug("api.service.urls_unchanged", uuid=uuid)
        return sent
    patch: dict[str, Any] = {"urls": diff}
    if body.get("force_domain_override"):
        patch["force_domain_override"] = True
    # urls and force_domain_override: accepted by every release in the table.
    await api.update_resource("services", uuid, filter_body(patch, fields_for("services.update", None)))
    log.info("api.service.urls_restored", uuid=uuid, count=len(diff))
    return True


async def _restore_route_envs(api: CoolifyClient, uuid: str, route_envs: object) -> bool:
    """Put a service's route-key rows back, upserting only what differs.

    Runs first: an env upsert never 409s, and the rows must be back before the
    restart re-parses the stack (``generateServiceSpecificFqdns`` reads them).
    """
    entries = route_envs if isinstance(route_envs, list) else []
    wanted = [
        e
        for e in entries
        if isinstance(e, dict) and e.get("key") and isinstance(e.get("url"), str)
    ]
    if not wanted:
        return False
    current = {
        str(env.get("key")): env.get("value")
        for env in await api.get_envs("services", uuid)
        if isinstance(env, dict) and not env.get("is_preview")
    }
    diff = [
        {"key": str(e["key"]), "value": str(e["url"])}
        for e in wanted
        if _url_key(str(current.get(str(e["key"])) or "")) != _url_key(str(e["url"]))
    ]
    if not diff:
        return False
    await api.set_envs_bulk("services", uuid, diff)
    log.info("api.service.route_envs_restored", uuid=uuid, keys=[e["key"] for e in diff])
    return True


# ── releasing the source at FINALIZE ─────────────────────────────────────────


@dataclass(frozen=True)
class DomainRelease:
    """What FINALIZE's release of one source's custom hosts achieved."""

    ok: bool
    """The domain write went through, or there was nothing to write."""
    still_routed: tuple[str, ...] = ()
    """Released hosts the source's labels still route: readonly labels off, so
    the PATCH left its custom_labels as they were and its next deploy routes
    them again (fidelity.hosts_routed_after_release). Hostnames only."""
    compose_routed: tuple[str, ...] = ()
    """Released hosts routers written into the source's compose still route:
    Coolify merges a compose's own labels into every deploy
    (fidelity.compose_hosts_routed_after_release). Hostnames only."""

    @property
    def released(self) -> bool:
        """The source no longer holds, nor routes, any of its custom hosts."""
        return self.ok and not self.still_routed and not self.compose_routed


def held_before_release(before: Mapping[str, Any] | None) -> tuple[str, ...]:
    """Every host a source held before FINALIZE let go of it. PURE.

    ``before`` is its restore body, journalled by CREATE before any write
    (:func:`source_restore_body`, journal key ``parked_domains``): the domains
    (:func:`domains.body_hosts`) and, for a SPECIFIC_SERVICES part, the route
    rows (``route_envs``). The labels are checked against these, not only the
    source's current domains: a FINALIZE resumed after its domain PATCH reads a
    source that no longer holds the hosts, and would find nothing routed.
    Hostnames only.
    """
    if not isinstance(before, Mapping) or not before:
        return ()
    hosts = list(domains.body_hosts(before))
    entries = before.get("route_envs")
    for entry in entries if isinstance(entries, list) else []:
        if isinstance(entry, Mapping):
            hosts.extend(
                h for part in str(entry.get("url") or "").split(",") if (h := normalise_host(part))
            )
    return tuple(dict.fromkeys(hosts))


def _log_label_routes(uuid: str, hosts: tuple[str, ...]) -> None:
    """Say that a released source's hand-kept labels still route ``hosts``."""
    if hosts:
        log.warning(
            "api.application.labels_still_route",
            uuid=uuid,
            hosts=list(hosts),
            hint="Switch the source's label management back to Coolify, or delete it.",
        )


async def release_application_domains(
    api: CoolifyClient,
    snapshot: ResourceSnapshot,
    *,
    source_wildcard: str | None,
    before: Mapping[str, Any] | None = None,
    version: Version | None = None,
) -> DomainRelease:
    """Remove an application source's CUSTOM hosts at FINALIZE.

    The target holds them already (claimed at CREATE), so this is the "break"
    of make-before-break: Coolify's release job for the removed hosts finds the
    target holding each and only re-references a managed record
    (ManagedDnsRecordCleanup v4.5.0:322-333) — it never deletes one. Server-bound
    and generated hosts stay: they collide with nothing on the target, and
    removing them would let Coolify delete a record of the source's own server.

    A kept or renamed source still holding the custom hosts would be a second
    router and ACME requester on each the moment anyone redeploys it, so this
    runs under KEEP and RENAME alike. It stops the ROUTING only where Coolify
    manages the labels: the PATCH regenerates custom_labels from the new fqdn
    with readonly labels on and leaves them as stored with it off
    (ApplicationsController v4.1.2:2668, v4.7.2:4107), and every non-compose
    deploy writes the stored labels into the container (ApplicationDeploymentJob
    v4.7.2:4740-4763). The plan refuses keep and rename for such a source
    (fidelity.kept_source_label_refusals); one switched to hand-kept labels
    since is caught here, read off the same GET the PATCH is built from, and
    reported in :attr:`DomainRelease.still_routed`. The domains are released all
    the same: the source then no longer holds the hosts for Coolify's conflict
    check and managed DNS. A dockercompose app's ``domains`` field 422s; it is
    released by resubmitting its docker_compose_domains, from which Coolify
    generates its routers at every deploy — next to the labels its compose
    declares itself, which no domain write touches. The plan refuses keep and
    rename for a router written there for a released host that the proxy still
    serves — a Caddy site, a Traefik router on a service that keeps a domain or
    sets traefik.enable=true (fidelity.kept_source_compose_label_refusals; on
    ``version``, the instance's release); one the plan could not see (a
    variable) or added since is reported in :attr:`DomainRelease.compose_routed`. Both are asked about every host the
    source held before the release — its current domains and ``before``, the
    restore body CREATE journalled (:func:`held_before_release`) — also when
    there is nothing left to release: a resumed FINALIZE finds the PATCH already
    done. Never raises: the source is stopped, nothing routes it yet, and the
    caller reports a failure for the operator to finish by hand.
    """
    held = held_before_release(before)
    try:
        current = await api.get_resource("applications", snapshot.uuid)
        still: tuple[str, ...] = ()
        composed: tuple[str, ...] = ()
        body: dict[str, Any] | None = None
        # Read before the PATCH: the hosts it removes are the ones to look for.
        if snapshot.kind is ResourceKind.APP_GIT_COMPOSE:
            composed = tuple(
                fidelity.compose_hosts_routed_after_release(
                    current,
                    collection="applications",
                    source_wildcard=source_wildcard,
                    held=held,
                    version=version,
                )
            )
            parsed = _parse_compose_domains(current.get("docker_compose_domains"))
            released = [
                {"name": n, "domain": domains.without_custom(d, source_wildcard=source_wildcard)}
                for n, d in parsed.items()
            ]
            if released != [{"name": n, "domain": d} for n, d in parsed.items()]:
                body = {"docker_compose_domains": released}
        else:
            still = tuple(
                fidelity.hosts_routed_after_release(
                    current, source_wildcard=source_wildcard, held=held
                )
            )
            original = str(current.get("fqdn") or "")
            kept = domains.without_custom(original, source_wildcard=source_wildcard)
            if kept != ",".join(p.strip() for p in original.split(",") if p.strip()):
                body = {"domains": kept}
        if body is not None:
            await api.update_resource("applications", snapshot.uuid, body)
            log.info("api.application.domains_released", uuid=snapshot.uuid)
        _log_label_routes(snapshot.uuid, still)
        _log_compose_routes(snapshot.uuid, composed)
        return DomainRelease(ok=True, still_routed=still, compose_routed=composed)
    except CoolifyApiError as exc:
        log.warning(
            "api.application.domains_release_failed",
            uuid=snapshot.uuid,
            error=str(exc)[:200],
            hint="Remove the source's custom domains by hand before restarting it.",
        )
        return DomainRelease(ok=False)


def _log_compose_routes(uuid: str, hosts: tuple[str, ...]) -> None:
    """Say that routers written into a released source's compose still route ``hosts``."""
    if hosts:
        log.warning(
            "api.compose_labels_still_route",
            uuid=uuid,
            hosts=list(hosts),
            hint="Remove those routers from the source's compose, or delete the source.",
        )


async def release_service_urls(
    api: CoolifyClient,
    uuid: str,
    *,
    source_wildcard: str | None,
    before: Mapping[str, Any] | None = None,
    version: Version | None = None,
) -> DomainRelease:
    """Blank the source's custom sub-application URLs at FINALIZE.

    The target serves those hosts now. A kept or renamed source still holding
    them would put a second router on each the moment anyone restarts it, so
    this runs under KEEP as well as RENAME. Blanked, not renamed: a null fqdn is
    regenerated on the next parse as a generated or source-wildcard host, which
    collide with nothing. ``""`` arrives as null (ConvertEmptyStringsToNull), and
    a blank url sets fqdn=null (ServicesController v4.1.2:118-121,
    v4.5.0:209-212).

    A SPECIFIC_SERVICES image is routed from env rows instead
    (:func:`service_route_urls`); those holding a custom host are blanked too,
    and Coolify regenerates an empty one on the next parse (docker.php
    v4.5.0:680-688).

    From 4.4 removing a hostname queues ReleaseRemovedDnsHostnamesJob; the live
    target holds it, so a Coolify-managed record is re-referenced, not deleted
    (ManagedDnsRecordCleanup v4.5.0:322-333).

    A service has no custom_labels (an applications column only, migration
    2023_10_18_072519), but the parser merges each compose service's own
    ``labels:`` into every deploy. The plan refuses keep and rename for a router
    written there for a released host that the proxy still serves
    (fidelity.kept_source_compose_label_refusals, on ``version``); one it could
    not see — a variable, a route row's host — or added since is
    reported in :attr:`DomainRelease.compose_routed`, read off the same GET and
    asked about every host the source held: its sub-application URLs, its route
    rows and ``before``, the restore body CREATE journalled
    (:func:`held_before_release`), which a FINALIZE resumed after the release
    still has. Never raises: the source is stopped, so nothing routes it yet,
    and the caller reports a failure.
    """
    held = held_before_release(before)
    try:
        source = await api.get_resource("services", uuid)
        urls = service_custom_urls(source, source_wildcard=source_wildcard)
        if urls:
            await api.update_resource(
                "services", uuid, {"urls": [{"name": e["name"], "url": ""} for e in urls]}
            )
            log.info("api.service.urls_released", uuid=uuid, count=len(urls))
        route: list[dict[str, str]] = []
        route_keys = route_env_keys(source.get("applications"))
        if route_keys:
            route = service_route_urls(
                await api.get_envs("services", uuid),
                route_keys=route_keys,
                source_wildcard=source_wildcard,
            )
            if route:
                await api.set_envs_bulk(
                    "services", uuid, [{"key": e["key"], "value": ""} for e in route]
                )
                log.info("api.service.route_envs_released", uuid=uuid, keys=[e["key"] for e in route])
        composed = tuple(
            fidelity.compose_hosts_routed_after_release(
                source,
                collection="services",
                source_wildcard=source_wildcard,
                held=(*held, *held_before_release({"route_envs": route})),
                version=version,
            )
        )
        _log_compose_routes(uuid, composed)
        return DomainRelease(ok=True, compose_routed=composed)
    except CoolifyApiError as exc:
        log.warning(
            "api.service.urls_release_failed",
            uuid=uuid,
            error=str(exc)[:200],
            hint="Clear the source's domains by hand before restarting it.",
        )
        return DomainRelease(ok=False)


async def release_source_domains(
    api: CoolifyClient,
    snapshot: ResourceSnapshot,
    *,
    source_wildcard: str | None,
    before: Mapping[str, Any] | None = None,
    version: Version | None = None,
) -> DomainRelease:
    """FINALIZE's release of one source's custom hosts. Never raises.

    A release that went through is reported as one only when nothing the
    source deploys still routes a host it held before the release (``before``,
    :func:`held_before_release`, and its current domains): neither its
    custom_labels (an application with readonly labels off) nor a router
    written into its compose (:class:`DomainRelease`). Databases hold no domains.
    """
    if snapshot.collection == "services":
        return await release_service_urls(
            api, snapshot.uuid, source_wildcard=source_wildcard, before=before, version=version
        )
    if snapshot.collection == "applications":
        return await release_application_domains(
            api, snapshot, source_wildcard=source_wildcard, before=before, version=version
        )
    return DomainRelease(ok=True)


# ── env vars ─────────────────────────────────────────────────────────────────


#: The body a 4.7+ model stores as an empty value (``build_env_entries``): every
#: 4.7 release strips a single-line value's edge line breaks, none nulls it.
_EMPTY_VALUE_BODY = "\n"


def build_env_entries(
    source_envs: list[dict[str, Any]],
    recovered: Secrets | None = None,
    *,
    collection: str | None = None,
    source_wildcard: str | None = None,
    tag: str | None = None,
    lock_preview_twins: bool = False,
    route_keys: Collection[str] = (),
    version: Version | None = None,
    compose_app: bool = False,
) -> list[dict[str, Any]]:
    """Prepare env vars for the target. PURE.

    Copies ``value``, NOT ``real_value``. ``real_value`` is an accessor that
    RESOLVES Coolify's magic variables — a ``SERVICE_FQDN_*`` would come back
    already expanded to the *source's* domain, and writing that to the target
    would bake the old hostname in permanently. The raw ``value`` keeps the magic
    intact so Coolify re-resolves it for the new resource.

    Entries whose ``value`` key is absent are LOCKED rows (is_shown_once; the
    controllers makeHidden the value) — or the token lacked ``read:sensitive``,
    which the client asserts at startup. They are dropped with no attempt to
    guess, unless ``recovered`` holds the production row's value read back from
    the source server (domain/locked_envs.py): then it is sent with
    ``is_shown_once`` still true. A locked PREVIEW row is never filled — no
    production deploy writes its value anywhere. An entry without a value is
    never sent by accident: on applications it nulls the row (v4.5.0
    ApplicationsController.php:4252, 4291) — the one deliberate use is below.

    ``lock_preview_twins`` (applications only): creating a production row makes
    Coolify copy it into an UNLOCKED preview twin unless a preview row with that
    key exists (EnvironmentVariable created hook, v4.5.0:118-148, is_shown_once
    not copied). So EVERY preview entry goes before every production entry, with
    the ones :func:`_preview_for` adds: the bulk's preview branch (:4249-4287)
    creates each preview row, the production entries after them find it, and no
    twin ever holds a carried secret unlocked — not even when the bulk, which has
    no transaction, 422s half-way. All of them first, not each just ahead of its
    own production entry: up to 4.3.x the bulk looks preview rows up in a
    collection loaded once per request (``->environment_variables_preview->where``,
    v4.1.2:3127, v4.3.10:3591), so a twin made after that load is invisible to a
    later preview item, which would create a second preview row. Never for
    services/databases: their bulk upserts by key alone, and an is_preview entry
    would REPLACE the row. From 4.5.1 the hook copies is_shown_once into the
    twin, and makes none for a dockercompose app's generated magic variables
    (``compose_app``; v4.5.1:147-157) — see :func:`_preview_for`.

    For a service (``collection="services"``) a row that names where the stack
    lives is also dropped when it names the SOURCE: see
    :func:`_names_the_source`. ``route_keys`` are the keys the service's own
    images are routed from (``dns_extract.route_env_keys``) — any other row of
    those names is a plain variable and copied verbatim.

    An EMPTY value is sent as one line break (``_EMPTY_VALUE_BODY``) on a known
    4.7+ (``env_value_untrimmed``):
    ConvertEmptyStringsToNull turns ``""`` into null — a row the target leaves
    out where its compose reads it, while the source writes ``KEY=`` — and from
    4.7.0 TrimStrings passes the value through to the model, which strips a
    single-line value's edges itself and stores ``""`` (EnvironmentVariable
    v4.7.0:894-908), on the bulk (ApplicationsController :4537, :4560;
    ServicesController :1730; DatabasesController :4170) and single create alike.
    A line break, not a space: from 4.7.7 the model strips only edge line breaks
    and keeps spaces (withoutEdgeLineBreaks v4.7.10:907-913), so ``" "`` was
    stored as one space there. Older or unknown releases trim the body back to
    null, so they get ``""`` as before and the plan's warning about it
    (fidelity.env_warnings, same predicate). A value-less row — locked, or null
    — is never turned into one.
    """
    allowed = fields_for("envs", version)
    keeps_empty = supports("env_value_untrimmed", version, if_unknown=False)
    entries: list[dict[str, Any]] = []
    filled: set[str] = set()
    for env in source_envs:
        key = str(env.get("key") or "")
        if "value" in env:
            entry = filter_body(env, allowed)
        elif recovered is not None and not env.get("is_preview") and key in recovered:
            entry = filter_body({**env, "value": recovered.get(key)}, allowed)
            filled.add(key)
        else:
            continue
        if not entry.get("key"):
            continue
        if keeps_empty and entry.get("value") == "":
            entry["value"] = _EMPTY_VALUE_BODY
        if collection == "services" and _names_the_source(
            entry, source_wildcard=source_wildcard, tag=tag, route_keys=route_keys
        ):
            continue
        entries.append(entry)
    if not lock_preview_twins:
        return entries

    previews = [e for e in entries if e.get("is_preview")]
    production = [e for e in entries if not e.get("is_preview")]
    sent = {str(e["key"]) for e in previews}
    source_previews = {
        str(env["key"]): env for env in source_envs if env.get("is_preview") and env.get("key")
    }
    for entry in production:
        key = str(entry["key"])
        if key in sent:
            continue
        preview = _preview_for(
            entry,
            source_previews.get(key),
            filled=key in filled,
            own_preview_secret=compose_app
            and fidelity.is_generated_magic(key)
            and supports("compose_previews_generate_magic", version, if_unknown=False),
        )
        if preview is not None:
            previews.append(preview)
            sent.add(key)
    return previews + production


def _preview_for(
    entry: dict[str, Any],
    source_preview: dict[str, Any] | None,
    *,
    filled: bool,
    own_preview_secret: bool = False,
) -> dict[str, Any] | None:
    """The preview entry an application's production ``entry`` needs, if any. PURE.

    * the source's preview row is LOCKED: a blank, locked preview row — whatever
      the production value is. The plan says the target's pull-request
      deployments run without it; the hook's twin would instead hand them the
      PRODUCTION value where the source deliberately used another one.
    * the production value was recovered and the source has no preview row:
      Coolify's own twin, locked (a locked copy of the recovered value) —
      except where Coolify makes NO twin (``own_preview_secret``): from 4.5.1 a
      dockercompose app's generated magic variable (SERVICE_PASSWORD_* and the
      rest) gets none, and each pull-request preview generates its own
      (EnvironmentVariable v4.5.1:147-157). A twin carrying the production
      secret there would hand the target's — possibly public — previews a
      credential the source's previews never had. Only for a KNOWN 4.5.1+:
      on an older or unknown release the hook still makes an unlocked twin,
      which only the locked one sent first prevents.

    Otherwise None: a readable preview row is sent as itself, and a readable
    production row's twin is what Coolify makes on the source too.
    """
    if source_preview is not None and "value" not in source_preview:
        locked = filter_body(source_preview, ENV_FIELDS)
        return {**locked, "value": None, "is_preview": True, "is_shown_once": True}
    if filled and source_preview is None and not own_preview_secret:
        return {**entry, "is_preview": True, "is_shown_once": True}
    return None


def _names_the_source(
    entry: dict[str, Any],
    *,
    source_wildcard: str | None,
    tag: str | None,
    route_keys: Collection[str] = (),
) -> bool:
    """Whether a service's URL row would plant a SOURCE host in the target. PURE.

    Only ``SERVICE_FQDN_*`` / ``SERVICE_URL_*`` and the route keys of the
    stack's own SPECIFIC_SERVICES images (``route_keys``; for any other image a
    LOGTO_ENDPOINT is a client's setting, which Coolify neither routes nor
    regenerates, so dropping it would leave the target without it). Their values
    are RESOLVED hosts, not placeholders. A directly declared one is rebuilt
    from the sub-application's fqdn on every parse (parsers.php v4.5.0:2626-2723),
    but one that is only referenced is firstOrCreate'd (v4.5.0:2733-2821) and
    updateCompose skips it (services.php v4.5.0:392-418), and a route key is read
    as written (docker.php v4.5.0:660-760) — so a copied value stays.

    A row is dropped — the target keeps its own generated value — when any host
    in it is Coolify-generated (it names the source's IP), under the source's
    wildcard (bound to the source), or parked ``old-<tag>.``. Anything else is an
    operator's choice, an OAuth callback base say, and is copied verbatim.
    """
    key = str(entry.get("key") or "")
    if not (is_service_url_key(key) or key in route_keys):
        return False
    value = entry.get("value")
    if not isinstance(value, str):
        return False
    for part in value.split(","):
        host = normalise_host(part)
        if host is None:
            continue
        if (
            is_generated(host)
            or dns_wildcard.under_wildcard(host, source_wildcard)
            or (tag and host.startswith(f"old-{tag}."))
        ):
            return True
    return False


async def copy_envs(
    api: CoolifyClient,
    *,
    collection: str,
    source_uuid: str,
    target_uuid: str,
    source_wildcard: str | None = None,
    tag: str | None = None,
    recovered: Secrets | None = None,
    route_keys: Collection[str] = (),
    version: Version | None = None,
    compose_app: bool = False,
) -> int:
    """Copy environment variables source -> target. Returns the count.

    Coolify auto-generates ``SERVICE_*`` variables (passwords, FQDNs) for a new
    service, so the target arrives with its OWN generated secrets. The bulk
    upsert matches by ``key`` and therefore overwrites them with the source's —
    which is essential: the mirrored data belongs to the source's credentials.
    A service's URL rows that name the source are the exception, and are left
    to the target (:func:`build_env_entries`). ``recovered`` carries the locked
    values CREATE read back; logged by count.
    """
    source_envs = await api.get_envs(collection, source_uuid)
    entries = build_env_entries(
        source_envs,
        recovered,
        collection=collection,
        source_wildcard=source_wildcard,
        tag=tag,
        lock_preview_twins=collection == "applications",
        route_keys=route_keys,
        version=version,
        compose_app=compose_app,
    )
    if not entries:
        log.info("api.envs.none", source=source_uuid)
        return 0
    await api.set_envs_bulk(collection, target_uuid, entries)
    log.info(
        "api.envs.copied",
        count=len(entries),
        target=target_uuid,
        locked_carried=len(recovered) if recovered is not None else 0,
    )
    return len(entries)


# ── tags ─────────────────────────────────────────────────────────────────────

#: Upstream requires each tag name to be at least 2 characters. A shorter one on
#: the source is dropped rather than sent: it would 422 the call and take the
#: whole (perfectly good) tag set with it.
_MIN_TAG_LENGTH = 2


async def copy_tags(
    api: CoolifyClient, *, collection: str, source_uuid: str, target_uuid: str
) -> int:
    """Copy tags source -> target. Returns the count copied. NEVER raises.

    Tags are cosmetic metadata, and this runs after the target exists. A failure
    here must not fail a migration that has otherwise succeeded — losing a label
    is an annoyance, aborting a cutover over one is an outage. So every failure
    path is a warning and a zero.

    Deliberately a separate post-create call rather than a ``tags`` create field.
    Upstream does accept ``tags`` on create from 4.2 onward, but putting it in the
    create body places cosmetic metadata on the critical path: on Coolify 4.1.2 an
    unlisted create field is a 422 that destroys the whole resource. Shipping that
    once (2.5.6) broke every migration against every instance that existed. This
    shape works on both, and degrades to "no tags" on the version that lacks the
    route instead of taking the resource down with it.

    It reads the source when called. A migration reads at CREATE instead
    (:func:`read_tag_names`) and adds at FINALIZE (:func:`add_tag_names`): by
    then a DELETE finalize has removed the source.
    """
    names = await read_tag_names(api, collection=collection, uuid=source_uuid)
    if names is None:
        return 0
    return await add_tag_names(api, collection=collection, target_uuid=target_uuid, names=names)


async def read_tag_names(api: CoolifyClient, *, collection: str, uuid: str) -> list[str] | None:
    """A resource's tag names, or ``None`` when they cannot be known. Never raises on the API.

    ``None`` for a route that does not exist (4.1.x: the tag routes arrive in
    4.2.0, routes/api.php v4.2.0:158-160) and for a resource that is gone — the
    read looks it up like every API route, and a soft-deleted row is out of that
    query (HandlesTagsApi v4.7.2:23-38, Application uses SoftDeletes), so a
    source deleted by FINALIZE answers 404.
    """
    try:
        names = await api.get_tag_names(collection, uuid)
    except CoolifyApiError as exc:
        log.warning("api.tags.read_failed", uuid=uuid, error=str(exc)[:200])
        return None
    if names is None:
        log.debug("api.tags.route_absent", uuid=uuid)
    return names


async def add_tag_names(
    api: CoolifyClient, *, collection: str, target_uuid: str, names: list[str]
) -> int:
    """Attach tags by name. Returns the count sent. Never raises on the API.

    Idempotent upstream: each name is ``createOrFirst``ed and attached with
    ``syncWithoutDetaching`` (HandlesTagsApi v4.2.0:142, v4.7.2:130-144), so
    a replayed FINALIZE attaches nothing twice.
    """
    usable = [n for n in names if len(n) >= _MIN_TAG_LENGTH]
    if dropped := [n for n in names if len(n) < _MIN_TAG_LENGTH]:
        log.warning("api.tags.too_short", target=target_uuid, names=dropped)
    if not usable:
        return 0

    try:
        await api.add_tags(collection, target_uuid, usable)
    except CoolifyApiError as exc:
        log.warning("api.tags.copy_failed", target=target_uuid, error=str(exc)[:200])
        return 0

    log.info("api.tags.copied", count=len(usable), target=target_uuid)
    return len(usable)


# ── storages ─────────────────────────────────────────────────────────────────


def storage_endpoints(storages: dict[str, Any]) -> list[VolumeEndpoint]:
    """Turn a ``/storages`` response into pairing endpoints. PURE.

    Only persistent storages have a docker volume; file storages are content
    written by ``ServerStorageSaveJob`` and are recreated through the API, not
    mirrored.
    """
    out: list[VolumeEndpoint] = []
    for entry in storages.get("persistent_storages") or []:
        if not isinstance(entry, dict):
            continue
        name = entry.get("name")
        mount_path = entry.get("mount_path")
        if name and mount_path:
            out.append(VolumeEndpoint(name=str(name), mount_path=str(mount_path)))
    return out


async def copy_storages(
    api: CoolifyClient,
    *,
    collection: str,
    source_uuid: str,
    target_uuid: str,
    kind: ResourceKind,
    version: Version | None = None,
) -> int:
    """Recreate user-defined storages on the target. Returns the count created.

    Deliberately a no-op for compose-backed resources and databases:

    * Compose volumes are materialised by Coolify parsing the compose, and
      ``shouldBeReadOnlyInUI`` makes them un-POSTable.
    * Database volumes are created by the model's ``created`` hook.

    Trying to POST them would 422 at best and double-create at worst. Their
    volumes are read back and paired by mount path instead.
    """
    if kind in (
        ResourceKind.DATABASE,
        ResourceKind.APP_GIT_COMPOSE,
        ResourceKind.SERVICE_TEMPLATE,
        ResourceKind.SERVICE_COMPOSE,
    ):
        log.debug("api.storages.skipped", kind=kind.value, reason="materialised by Coolify")
        return 0

    source = await api.get_storages(collection, source_uuid)
    # host_path only where the release still takes it (the plan refuses a source
    # holding one elsewhere), is_host_file only where it exists.
    allowed = fields_for("storages/services" if collection == "services" else "storages", version)
    created = 0

    for entry in source.get("persistent_storages") or []:
        if not isinstance(entry, dict):
            continue
        body = filter_body(
            {
                "type": "persistent",
                # Upstream re-prefixes with the NEW uuid whatever we send, so we
                # pass the bare name and let it do that.
                "name": _strip_uuid_prefix(str(entry.get("name", "")), source_uuid),
                "mount_path": entry.get("mount_path"),
                # `or None`: a cleared form stores '' — filter_body keeps '', and
                # v4.3.22+ 422s the key itself, whatever its value.
                "host_path": entry.get("host_path") or None,
            },
            allowed,
        )
        if not body.get("mount_path"):
            continue
        await api.create_storage(collection, target_uuid, body)
        created += 1

    for entry in source.get("file_storages") or []:
        if not isinstance(entry, dict):
            continue
        content = entry.get("content")
        if isinstance(content, str) and content in (
            "[binary file]",
            "[file too large to display]",
        ):
            # The API cannot round-trip it; the manifest already warned, and the
            # path is mirrored with rsync instead.
            continue
        is_host_file = entry.get("is_host_file") is True
        body = filter_body(
            {
                "type": "file",
                "mount_path": entry.get("mount_path"),
                # A host-file mount points at a file the server already has; the
                # create 422s "Content is not valid for host file mounts" on any.
                "content": None if is_host_file else content,
                "is_directory": entry.get("is_directory"),
                "is_host_file": entry.get("is_host_file"),
                "fs_path": retarget_fs_path(
                    entry.get("fs_path"), kind=kind, source_uuid=source_uuid, target_uuid=target_uuid
                ),
            },
            allowed,
        )
        if not body.get("mount_path"):
            continue
        await api.create_storage(collection, target_uuid, body)
        created += 1

    log.info("api.storages.created", count=created, target=target_uuid)
    return created


def retarget_fs_path(
    fs_path: object, *, kind: ResourceKind, source_uuid: str, target_uuid: str
) -> object:
    """Move a file mount's host path from the source's config dir to the target's. PURE.

    The GET returns ``fs_path`` absolute — ``/data/coolify/applications/{source}/…``.
    Up to 4.3.x the create ignored it for files and confined them to the new
    resource's dir; from 4.4 it honours an absolute path verbatim. Sent unchanged,
    the target's files would live under the SOURCE uuid on the target host, a tree
    no deletion of the target ever removes (and writing outside the resource dir
    needs the deploy ability). Paths outside the config dir are genuine host paths
    and pass through untouched.
    """
    if not isinstance(fs_path, str):
        return fs_path
    source_dir = resource_config_dir(kind, source_uuid)
    if fs_path == source_dir or fs_path.startswith(f"{source_dir}/"):
        return resource_config_dir(kind, target_uuid) + fs_path[len(source_dir) :]
    return fs_path


def _strip_uuid_prefix(name: str, uuid: str) -> str:
    """Remove the ``{uuid}-`` prefix upstream added, so we can send the bare name."""
    prefix = f"{uuid}-"
    return name[len(prefix) :] if name.startswith(prefix) else name


async def read_volume_endpoints(
    api: CoolifyClient, *, collection: str, uuid: str
) -> list[VolumeEndpoint]:
    """Read back what Coolify actually created, for pairing.

    THE authority for target volume names. We never predict them: ``POST
    /storages`` forces ``{uuid}-{name}``, DB hooks force ``{engine}-data-{uuid}``,
    and compose volumes are re-derived on parse. What Coolify says exists is what
    exists.
    """
    storages = await api.get_storages(collection, uuid)
    return storage_endpoints(storages)


# ── lifecycle ────────────────────────────────────────────────────────────────


async def rename(api: CoolifyClient, collection: str, uuid: str, name: str) -> None:
    await api.update_resource(collection, uuid, {"name": name})
    log.info("api.renamed", uuid=uuid, name=name)


async def update_application_settings(
    api: CoolifyClient, uuid: str, body: dict[str, bool], *, version: Version | None
) -> dict[str, bool]:
    """A settings-only PATCH /applications/{uuid}. Returns what was sent.

    For the deploy switches only (domain/deploy_triggers.py), filtered through
    the release's ``applications.settings`` whitelist. Without domains or
    instant_deploy the update writes the settings rows and nothing else: no
    deploy and no label rebuild (ApplicationsController v4.1.2:2668/2680,
    v4.7.2:4107/4130), and no DNS job — the 4.6+ record and release jobs act on
    added or removed hostnames only (ResourceDnsRecords v4.7.2:158-163). Nothing
    to send sends nothing.
    """
    sent = filter_body(body, fields_for("applications.settings", version))
    if sent:
        await api.update_resource("applications", uuid, sent)
        log.info("api.application.deploy_switches", uuid=uuid, settings=sent)
    return sent

