"""What an API re-creation cannot carry to the target, decided at plan time.

PURE module: no IO. Every function reads something already captured — a GET, an
env list, a compose document — and returns human-readable lines. The planner
turns REFUSALS into hard blocks and WARNINGS into plan warnings.

Why this exists: Coolify 4.3.11-4.5.0 moved state to places the REST API cannot
reach, or started refusing on create what it had stored for years. The drift
canary saw eight new create fields; an audit of the release tags (2026-10-26,
v4.3.10 -> v4.5.0) found the rest. Each rule cites the release it starts in and
is gated on it through the release registry (domain/coolify_versions.py: a named
FEATURE, or the gate of the request field it is about), so it never refuses a
migration on an instance where it cannot fail that way.

Refusal vs warning follows AGENTS.md. Refuse what is not a judgement: a create
that WILL 422, a deploy that WILL fail after the source is stopped, data that
would silently be left behind. Warn about a setting the target will not share,
because whether that matters is the operator's call about their stack.

No line produced here ever contains a secret's VALUE — key names and lengths
only. These lines are printed and journaled, and invariant 5 does not bend for a
helpful error message.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import hashlib
import re
import shlex
import unicodedata
from collections.abc import Collection, Iterable, Mapping
from typing import Any
from urllib.parse import urlsplit

from bg_coolify_migrate.dns.extract import normalise_host, route_env_keys
from bg_coolify_migrate.domain import compose as compose_mod
from bg_coolify_migrate.domain import images, locked_envs
from bg_coolify_migrate.domain.coolify_versions import (
    carries,
    every_application_route_carries,
    supports,
)
from bg_coolify_migrate.domain.domains import (
    compose_domains,
    custom_hosts,
    is_custom,
    without_custom,
    without_generated,
)
from bg_coolify_migrate.domain.kinds import DatabaseEngine, removed_from_compose
from bg_coolify_migrate.domain.locked_envs import is_locked
from bg_coolify_migrate.domain.versions import Version

_WEBHOOK_SECRET_FIELDS = (
    "manual_webhook_secret_github",
    "manual_webhook_secret_gitlab",
    "manual_webhook_secret_bitbucket",
    "manual_webhook_secret_gitea",
)
#: app/Rules/ManualWebhookSecret.php::MIN_LENGTH (v4.4.0+), counted with mb_strlen.
_WEBHOOK_SECRET_MIN_LENGTH = 16
#: ApplicationsController v4.5.0:1354 `'string|nullable|max:72'` (mb_strlen).
_BASIC_AUTH_MAX_LENGTH = 72
#: bootstrap/helpers/api.php sharedDataApplications, identical v4.1.2-v4.5.1:
#: `['nullable', 'string', 'max:1000', 'regex:/^[a-zA-Z0-9 \-_.\/:=@,+]+$/']`.
_HEALTH_CHECK_COMMAND = re.compile(r"[a-zA-Z0-9 \-_./:=@,+]{1,1000}")
#: health_check_response_text's API rule from 4.7.7: at most 255 characters,
#: none of them a control character (api.php v4.7.10:329).
_RESPONSE_TEXT_MAX = 255
_CONTROL_CHARACTER = re.compile(r"[\x00-\x1f\x7f]")
_DIGITS = re.compile(r"[0-9]+")

#: A shared-variable reference Coolify resolves in a compose
#: (SHARED_VARIABLE_REFERENCE_PATTERN and SHARED_VARIABLE_TYPES, constants.php
#: v4.7.13:166-172). PCRE without /u, hence ASCII.
_SHARED_REFERENCE = re.compile(
    r"\{\{\s*(team|project|environment|server)\.([^{}\s]+)\s*\}\}", re.ASCII
)

#: ValidationPatterns::volumeMountPathRules (v4.7.13:907-910, pattern :37).
_VOLUME_MOUNT_PATH = re.compile(r"/[a-zA-Z0-9._\-/~@+]*")
_VOLUME_MOUNT_PATH_MAX = 255

#: ValidationPatterns v4.7.13:154 (DOCKER_IMAGE_NAME_PATTERN), its literal tag
#: pattern, and what App\Rules\DockerImageFormat splits off (v4.7.13:31-53).
_DOCKER_IMAGE_NAME = re.compile(
    r"(?:(?:(?:[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?|\[[0-9a-f:.]+\])(?::[0-9]+)?/)?"
    r"[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*(?:/[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*)*)"
    r"(?:@sha256)?"
)
_DOCKER_IMAGE_TAG = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}")
_DOCKER_IMAGE_DIGEST = re.compile(r"(.+)@sha256:[a-f0-9]{64}", re.IGNORECASE)
_DOCKER_IMAGE_BAD_DIGEST = re.compile(r":sha256?:", re.IGNORECASE)
_DOCKER_IMAGE_MAX = 255

#: A `requirepass` directive (configurationSetsRequirePass, Traits/
#: ExecutesDatabaseStartCommands.php v4.7.13:56-58).
_REQUIREPASS_DIRECTIVE = re.compile(r"^[ \t]*requirepass[ \t]+\S", re.MULTILINE)

#: app/Support/RemoteSecretReferences.php::PATTERN (v4.4.0+).
_VAULT_REFERENCE = locked_envs.VAULT_REFERENCE
#: A {{server.X}} shared-variable reference (locked_envs.SERVER_REFERENCE).
_SERVER_REFERENCE = locked_envs.SERVER_REFERENCE

_REDIS_FAMILY = frozenset({DatabaseEngine.REDIS, DatabaseEngine.KEYDB, DatabaseEngine.DRAGONFLY})


def _settings(source: dict[str, Any]) -> dict[str, Any]:
    settings = source.get("settings")
    return settings if isinstance(settings, dict) else {}


# ── names and descriptions (every kind) ──────────────────────────────────────
# From 4.7.0 every application, service and database create and update applies
# the UI's ValidationPatterns rules to `name` and `description`
# (FEATURES["api_name_rules"]). CREATE replays the source's values verbatim, and
# one written through the API before 4.7 can fail them: a 422 for the whole
# create. The rules judge what the validator receives — after TrimStrings and
# ConvertEmptyStringsToNull (Kernel.php v4.7.0:65-66) — so the mirror trims
# first, exactly as Str::trim of the Laravel that v4.7.0 pins (laravel/framework
# v12.70.1, composer.lock v4.7.0:1906) does. Checked code point by code point
# against PHP 8.4.27 (v4.7.0's base image), PCRE2 10.44 with Unicode 15.0 tables:
# identical, except the 5,055 letters, marks and digits Unicode 15.1/16.0 added,
# which PHP calls unassigned and refuses while a newer Python accepts them. Such
# a name gets its 422 at CREATE, before anything is stopped.

#: nameRules / descriptionRules (ValidationPatterns v4.7.0:496-512, :517-532).
#: Laravel's min/max count a string with mb_strlen: code points, like len().
_NAME_MIN_LENGTH = 3
_NAME_MAX_LENGTH = 255
_DESCRIPTION_MAX_LENGTH = 255

#: What NAME_PATTERN (v4.7.0:13, `[\p{L}\p{M}\p{N}\s\-_.@\/&()#,:+]`) and
#: DESCRIPTION_PATTERN (:18, `[\p{L}\p{M}\p{N}\s\-_.,!?()\'\"+=*@\/&]` in a PHP
#: single-quoted string, so `'` and `"`) allow besides letters, marks, numbers
#: and whitespace. A name takes no ' ! ? = *, a description no : # — so a
#: description holding a URL fails.
_NAME_PUNCTUATION = frozenset("-_.@/&()#,:+")
_DESCRIPTION_PUNCTUATION = frozenset("-_.,!?()'\"+=*@/&")

#: `\s` in both patterns. PHP's /u sets PCRE2_UCP next to PCRE2_UTF
#: (ext/pcre/php_pcre.c, case 'u'), and under UCP `\s` is \p{Z}, \h or \v —
#: these 26 code points. Not str.isspace(): that adds U+001C-U+001F and lacks
#: U+180E. Code points rather than characters, because most are invisible.
_PCRE_SPACE = frozenset(
    map(
        chr,
        (
            *range(0x09, 0x0E),
            0x20,
            0x85,
            0xA0,
            0x1680,
            0x180E,
            *range(0x2000, 0x200B),
            0x2028,
            0x2029,
            0x202F,
            0x205F,
            0x3000,
        ),
    )
)

#: Str::INVISIBLE_CHARACTERS (Laravel v12.70.1 Str.php:32), in upstream's order.
#: Str::trim strips these at both ends too, with `\s` and PHP's " \n\r\t\v\0"
#: (:1608-1616). Some are letters or marks (U+115F, U+1160, U+3164 and U+FFA0
#: are Lo, U+034F is Mn): the pattern allows them inside a name, the trim
#: removes them from its edges first.
_LARAVEL_INVISIBLE = frozenset(
    map(
        chr,
        (
            0x0009,
            0x0020,
            0x00A0,
            0x00AD,
            0x034F,
            0x061C,
            0x115F,
            0x1160,
            0x17B4,
            0x17B5,
            0x180E,
            *range(0x2000, 0x2010),
            0x202F,
            0x205F,
            *range(0x2060, 0x2066),
            *range(0x206A, 0x2070),
            0x3000,
            0x2800,
            0x3164,
            0xFEFF,
            0xFFA0,
            0x1D159,
            *range(0x1D173, 0x1D17B),
            0xE0020,
        ),
    )
)
_TRIMMED = _PCRE_SPACE | _LARAVEL_INVISIBLE | {chr(0)}

#: How many refused characters a message lists before it only counts the rest.
_SHOWN_CHARACTERS = 5


def _trim_bounds(value: str) -> tuple[int, int]:
    """``(start, end)`` of what TrimStrings leaves of ``value``. PURE."""
    start, end = 0, len(value)
    while start < end and value[start] in _TRIMMED:
        start += 1
    while end > start and value[end - 1] in _TRIMMED:
        end -= 1
    return start, end


def _in_pattern(char: str, punctuation: frozenset[str]) -> bool:
    """One code point against a pattern's class: L, M or N, `\\s`, or its punctuation."""
    return (
        char in punctuation
        or char in _PCRE_SPACE
        or unicodedata.category(char)[0] in ("L", "M", "N")
    )


def _shown(char: str) -> str:
    """A character as a message may print it: no raw control or format character
    reaches a terminal or a log. Printable ASCII as itself, anything else as its
    code point and Unicode name."""
    if char.isascii() and char.isprintable():
        return repr(char)
    name = unicodedata.name(char, "")
    return f"U+{ord(char):04X} {name}".rstrip()


def _refused_characters(
    value: str, start: int, end: int, punctuation: frozenset[str]
) -> str | None:
    """The characters of ``value[start:end]`` the pattern refuses, or None.

    Each once, at its first 1-based position in the STORED value — the one the
    operator edits. Never the value itself: a description is free text.
    """
    first: dict[str, int] = {}
    for index in range(start, end):
        char = value[index]
        if char not in first and not _in_pattern(char, punctuation):
            first[char] = index + 1
    if not first:
        return None
    listed = [f"{_shown(c)} at position {p}" for c, p in list(first.items())[:_SHOWN_CHARACTERS]]
    rest = len(first) - len(listed)
    return ", ".join(listed) + (f" and {rest} more" if rest else "")


def name_rule_problem(name: object) -> str | None:
    """Why the 4.7.0 name rule refuses ``name``, or None. Not version-gated. PURE.

    ``string|min:3|max:255|regex:NAME_PATTERN`` WITHOUT ``nullable``
    (``nameRules(required: false, nullable: false)``), on the trimmed value: a
    blank name arrives as null, and a non-nullable ``string`` refuses null.
    """
    if not isinstance(name, str):
        return "is not text"
    start, end = _trim_bounds(name)
    length = end - start
    if not length:
        return "is blank, and Coolify trims a blank name to no name at all"
    problems: list[str] = []
    if not _NAME_MIN_LENGTH <= length <= _NAME_MAX_LENGTH:
        trimmed = " once Coolify trims its surrounding whitespace" if end - start < len(name) else ""
        problems.append(f"is {length} character(s) long{trimmed}")
    if refused := _refused_characters(name, start, end, _NAME_PUNCTUATION):
        problems.append(f"contains {refused}")
    return " and ".join(problems) or None


def description_rule_problem(description: object) -> str | None:
    """Why the 4.7.0 description rule refuses ``description``, or None. PURE.

    ``nullable|string|max:255|regex:DESCRIPTION_PATTERN`` on the trimmed value:
    an absent, empty or blank description arrives as null and passes.
    """
    if description is None:
        return None
    if not isinstance(description, str):
        return "is not text"
    start, end = _trim_bounds(description)
    length = end - start
    if not length:
        return None
    problems: list[str] = []
    if length > _DESCRIPTION_MAX_LENGTH:
        problems.append(f"is {length} characters long")
    if refused := _refused_characters(description, start, end, _DESCRIPTION_PUNCTUATION):
        problems.append(f"contains {refused}")
    return " and ".join(problems) or None


def name_refusals(name: str, *, version: Version | None) -> list[str]:
    """Refuse a resource of any kind whose name the 4.7.0 create would 422.

    Never answered by sending another name: PREFLIGHT, HEALTHCHECK and container
    discovery find the target's containers by the slug of the SOURCE's name
    (planner.resource_labels), so a target under another name would look like
    one without containers. The UI has applied the same pattern since 4.1.2, but
    to the UNTRIMMED value (Livewire skips TrimStrings), so a rename there fits
    once it has 3 characters besides its surrounding spaces — the remedy says
    so, since the UI would save 'ab '. Coolify writes coolify.resourceName
    only when it deploys, though, and PREFLIGHT refuses a container that still
    carries the old one (steps._assert_containers_are_discoverable) — hence the
    restart in the remedy. An unknown version refuses: the name cannot be
    changed at CREATE, and the check is free.
    """
    if not supports("api_name_rules", version):
        return []
    problem = name_rule_problem(name)
    if problem is None:
        return []
    return [
        f"the resource's name {problem}. Coolify >= 4.7 takes only 3-{_NAME_MAX_LENGTH} "
        "letters (any script), numbers, spaces and - _ . @ / & ( ) # , : + on create, so "
        "the target would be rejected outright, and it cannot be created under another "
        "name: the migration finds its containers by the source's name. Rename the "
        "resource in Coolify's UI to a name with at least 3 characters besides any "
        "leading or trailing spaces (the UI counts those, the API trims them), then "
        "restart or redeploy it so its containers carry the new name (until then the "
        "run refuses the ones that still carry the old name), then plan again."
    ]


def unsendable_description(source: dict[str, Any], *, version: Version | None) -> str | None:
    """Why the source's description cannot go into the create, or None.

    A description routes nothing, so it is left out of the body (api/resources
    create_application, create_service, create_database) and the plan warns,
    rather than refusing a cutover over prose. An unknown version leaves it out
    too: a field is sent only where it cannot 422 the resource.
    """
    if not supports("api_name_rules", version):
        return None
    return description_rule_problem(source.get("description"))


def description_warning(source: dict[str, Any], *, version: Version | None) -> str | None:
    """The plan line for a description CREATE leaves out (:func:`unsendable_description`)."""
    problem = unsendable_description(source, version=version)
    if problem is None:
        return None
    return (
        f"the description {problem}. Coolify >= 4.7 takes at most "
        f"{_DESCRIPTION_MAX_LENGTH} letters (any script), numbers, spaces and "
        "- _ . , ! ? ( ) ' \" + = * @ / & on create, so the target is created without a "
        "description. Give it one that fits in the UI if it matters."
    )


def renamed_source_name(name: str, stamp: str) -> str:
    """FINALIZE RENAME's ``{name}-old-{stamp}``, cut to what Coolify takes. PURE.

    Built from the TRIMMED name, both ends: the rule judges a name without what
    the trim strips, so a passing name may still END in a character the pattern
    refuses (U+200B, U+00AD, U+FEFF, NUL...). The suffix would put it inside the
    name, where the trim no longer reaches it. Every character left is one the
    pattern allows, and so is every one of the suffix (``-``, letters, the
    migration id's hex digits), so the result passes the 4.7.0 rule whenever the
    name does — and the plan refused it otherwise. Its LENGTH does not follow:
    every update has had max:255 (ApplicationsController v4.1.2:2371,
    ServicesController v4.1.2:965, DatabasesController v4.1.2:348), counted after
    the trim, so a name of 245+ characters would 422 this PATCH after the cutover.
    The name is cut instead of refusing the plan: nothing reads the renamed name
    back, and a rollback restores the original from the plan.
    """
    suffix = f"-old-{stamp}"
    start, end = _trim_bounds(name)
    return f"{name[start:end][: _NAME_MAX_LENGTH - len(suffix)]}{suffix}"


# ── applications ─────────────────────────────────────────────────────────────


#: Build packs that push no image of their own: Application v4.6.0:1125.
_BUILD_PACKS_WITHOUT_PUSHED_IMAGE = ("dockerimage", "dockercompose")
#: Build packs whose /restart stays a restart. The deploy job clears restart_only
#: for every other one (ApplicationDeploymentJob v4.6.0:268-271 = v4.7.0:320-323),
#: so their /restart is a full deploy. A pack not named here counts as one.
_RESTART_ONLY_BUILD_PACKS = ("nixpacks", "static", "railpack")


def _pushed_image_name(app: dict[str, Any]) -> str | None:
    """The image name this application builds and pushes, or None."""
    name = app.get("docker_registry_image_name")
    if app.get("build_pack") in _BUILD_PACKS_WITHOUT_PUSHED_IMAGE or not isinstance(name, str):
        return None
    return name or None


def unshareable_image_name(source: dict[str, Any], *, version: Version | None) -> str | None:
    """The source's image name, where a second application of the team cannot take it.

    An unknown version counts as the newest: sending the name there can 422 the
    whole create, leaving it out only costs the registry push the plan reports.
    """
    return _pushed_image_name(source) if supports("registry_image_name_unique", version) else None


#: Hosts that are Docker Hub (Application::registryRepository v4.7.13:1415).
_DOCKER_HUB_HOSTS = ("index.docker.io", "registry-1.docker.io", "registry.hub.docker.com")


def _registry_repository(image_name: str) -> str:
    """The repository an image name resolves to: Application::registryRepository
    (v4.7.13:1408-1424, new in v4.7.11), line for line."""
    name = image_name.strip().lower()
    first, slash, rest = name.partition("/")
    has_registry = bool(slash) and ("." in first or ":" in first or first == "localhost")
    registry, path = (first, rest) if has_registry else ("docker.io", name)
    if registry in _DOCKER_HUB_HOSTS:
        registry = "docker.io"
    if registry == "docker.io" and "/" not in path:
        path = f"library/{path}"
    return f"{registry}/{path}"


def _is_same_image(name: str, other: str | None, *, version: Version | None) -> bool:
    """Whether Coolify counts two image names as one (by repository from 4.7.11)."""
    if other is None:
        return False
    if supports("registry_image_name_normalised", version):
        return _registry_repository(name) == _registry_repository(other)
    return name == other


def shared_image_refusals(
    source: dict[str, Any], team_applications: list[Any], *, version: Version | None
) -> list[str]:
    """Refuse a source whose image name another application of the team also builds.

    Such a source cannot deploy at all from 4.6, /restart included, so a rollback
    would be accepted and leave it down. From 4.7.0 the check skips a restart
    (``registry_image_check_skips_restarts``), and the rollback's /restart of a
    nixpacks, static or railpack source comes back — even when it turns into a
    build because the image is gone, the check having run before that. A
    dockerfile source's /restart is a full deploy and still fails. An unknown
    version keeps refusing: the refusal costs a rename, the miss a source left
    down. ``name`` and ``uuid`` of the others are not secret.
    """
    name = unshareable_image_name(source, version=version)
    if name is None:
        return []
    if supports("registry_image_check_skips_restarts", version, if_unknown=False) and (
        source.get("build_pack") in _RESTART_ONLY_BUILD_PACKS
    ):
        return []
    others = sorted(
        str(app.get("name") or app.get("uuid"))
        for app in team_applications
        if isinstance(app, dict)
        and app.get("uuid") != source.get("uuid")
        and _is_same_image(name, _pushed_image_name(app), version=version)
    )
    if not others:
        return []
    return [
        f"this application builds the image {name!r}, and so does {', '.join(others)}. "
        "Coolify >= 4.6 fails every deploy of such an application, and its restart too "
        "(up to 4.6 for every build pack, from 4.7 for a dockerfile one, whose restart "
        "is a full deploy), so a rollback could not bring the source back. From 4.7.11 "
        "names of one repository count as the same (acme/shop and docker.io/acme/shop). "
        "Give each application its own image name first."
    ]


def _may_hold_hidden_git_password(source: dict[str, Any], *, version: Version | None) -> bool:
    """A clone that could carry a password no API shows (Application v4.6.0:1867-1872).

    A username is a refusal of its own. The URL itself never goes into a message:
    it can embed a credential.
    """
    repository = source.get("git_repository")
    return (
        supports("git_https_credentials", version)
        and isinstance(repository, str)
        and repository.lower().startswith(("http://", "https://"))
        and not source.get("git_https_username")
        and not source.get("source_type")
        and source.get("private_key_id") is None
    )


def application_refusals(source: dict[str, Any], *, version: Version | None) -> list[str]:
    """What makes this application's create 422, or its routing silently wrong."""
    out: list[str] = []

    if multi_server := multi_server_refusal(source, version=version):
        out.append(multi_server)

    if source.get("git_https_username"):
        out.append(
            "the source clones its repository with an HTTPS username and password or "
            "token. No API returns the password, so the target's deploy would fail after "
            "the source is stopped. Move the source to a deploy key or a Git source "
            "first, or migrate this application by hand."
        )

    if supports("webhook_secret_min_length", version):
        short = [
            f"{field} ({len(value)} characters)"
            for field in _WEBHOOK_SECRET_FIELDS
            if isinstance(value := source.get(field), str)
            and 0 < len(value) < _WEBHOOK_SECRET_MIN_LENGTH
        ]
        if short:
            out.append(
                f"manual webhook secret(s) shorter than {_WEBHOOK_SECRET_MIN_LENGTH} "
                f"characters: {', '.join(short)}. Coolify >= 4.4 keeps such a secret on "
                "the application that already has it, but refuses it on create, so the "
                "target would be rejected outright. Rotate it on the source — and in the "
                "git host's webhook settings — to 16+ characters, or clear it."
            )

    if supports("basic_auth_max_length", version):
        password = source.get("http_basic_auth_password")
        if isinstance(password, str) and len(password) > _BASIC_AUTH_MAX_LENGTH:
            out.append(
                f"the HTTP basic auth password is {len(password)} characters; Coolify "
                f">= 4.5 refuses more than {_BASIC_AUTH_MAX_LENGTH} on create (it was "
                "never checked before), so the target would be rejected outright. "
                "Shorten it on the source — or clear it if basic auth is off — then "
                "migrate. Truncating it here would silently change the credential."
            )

    command = source.get("health_check_command")
    if isinstance(command, str) and command and not _HEALTH_CHECK_COMMAND.fullmatch(command):
        # The UI's "Enable healthcheck" button saves without validating, so a
        # stored command can fail the API's own rule (identical v4.1.2-v4.5.1).
        out.append(
            f"the health check command ({len(command)} characters) contains characters "
            "Coolify's API refuses on create — it allows only letters, digits, spaces and "
            "- _ . / : = @ , + and at most 1000 characters — so the target would be "
            "rejected outright. Simplify it on the source (e.g. move it into a script "
            "in the image), then migrate."
        )

    if supports("health_check_validated", version):
        out.extend(_health_check_value_refusals(source))

    if supports("exposed_ports_range_checked", version):
        out.extend(_exposed_port_refusals(source))

    if supports("port_overrides_hidden", version):
        hidden = hidden_port_overrides(source)
        if hidden:
            exposed = (
                80 if _settings(source).get("is_static") else _first_port(source.get("ports_exposes"))
            )
            out.append(
                f"the source routes a domain to port(s) {hidden}, but ports_exposes "
                f"starts with {exposed}. Since 4.3.15 Coolify keeps a domain's explicit "
                "port in a hidden column no API read returns, so the target would route "
                f"every domain to {exposed} — and releasing the source's custom domains at "
                "finalize would erase that port on the source as well, beyond what a "
                "rollback restores. "
                "If every domain uses one port, put it first in ports_exposes on the "
                "source; otherwise migrate this application by hand."
            )

    if supports("compose_port_overrides_hidden", version):
        out.extend(_compose_port_refusals(source, version=version))

    return out


def _exposed_port_refusals(source: dict[str, Any]) -> list[str]:
    """Exposed ports a 4.7.11+ create refuses (exposedPortsRules v4.7.13:874-885).

    Only the range is new; the digits-and-commas form was always required, so
    anything else is left to Coolify's own answer.
    """
    ports = [p for p in str(source.get("ports_exposes") or "").split(",") if _DIGITS.fullmatch(p)]
    bad = [p for p in ports if len(p.lstrip("0")) > 5 or not 1 <= int(p) <= 65535]
    if not bad:
        return []
    return [
        f"ports_exposes names {', '.join(p[:20] for p in bad)}; Coolify >= 4.7.11 accepts "
        "only ports from 1 to 65535 on create, so the target would be rejected outright. "
        "Set the port the application listens on (any valid one if it listens on none) on "
        "the source, then migrate."
    ]


def _health_check_value_refusals(source: dict[str, Any]) -> list[str]:
    """The health check values a 4.7.7+ create refuses (api.php v4.7.10:327,329).

    Both are carried on every create (``health_check_return_code``,
    ``health_check_response_text``), and up to 4.7.6 the API took any number and
    any string, as the UI still does — so a stored value can fail the new rule,
    and the target would be refused at CREATE. The migration that came with the
    rule cleared only response texts (2026_11_16_085347), never a return code.
    """
    out: list[str] = []
    code = source.get("health_check_return_code")
    if code is not None and not _is_http_status(code):
        out.append(
            f"the health check expects return code {str(code)[:20]!r}; Coolify >= 4.7.7 "
            "accepts only an integer from 100 to 599 on create, so the target would be "
            "rejected outright. Set a valid code (200 is the default) on the source, "
            "then migrate."
        )
    text = source.get("health_check_response_text")
    if isinstance(text, str) and (
        len(text) > _RESPONSE_TEXT_MAX or _CONTROL_CHARACTER.search(text)
    ):
        out.append(
            f"the health check's expected response text ({len(text)} characters) is "
            f"longer than {_RESPONSE_TEXT_MAX} characters or holds a control character "
            "(a line break, a tab); Coolify >= 4.7.7 refuses that on create, so the "
            "target would be rejected outright. Shorten it on the source, then migrate."
        )
    return out


def _is_http_status(value: object) -> bool:
    """Laravel's ``integer|between:100,599``: an int, or a string of one."""
    if isinstance(value, bool):
        return False
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped.lstrip("+-").isdigit():
            return False
        value = int(stripped)
    return isinstance(value, int) and 100 <= value <= 599


def _count(value: object) -> int:
    """A non-negative count off the wire: an int or a digit string, never a bool."""
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return max(value, 0)
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return 0


def additional_servers(source: dict[str, Any]) -> tuple[int, tuple[str, ...]]:
    """How many additional servers an application deploys to, and their names. PURE.

    Every Application query carries a global ``withCount(additional_servers,
    additional_networks)`` scope (Application.php v4.1.2:244-249, v4.5.0:306-311),
    so GET /applications/{uuid} returns both ``*_count`` keys on every supported
    release; both count rows of the one ``additional_destinations`` pivot. The
    ``additional_servers`` rows themselves are serialised only because the status
    accessor lazy-loads them (v4.5.0:1019-1020) — so the count decides, and the
    names are display-only enrichment.

    Those rows are full Server models: on a root token they can carry proxy
    configuration (DNS provider tokens) and nested settings
    (api.php v4.5.0:130-134), so only ``name`` and ``uuid`` are ever read. Before
    4.5 the pivot could hold duplicate rows (deduplicated by migration
    2026_09_21_070754), so names are listed once each.
    """
    counts = [
        _count(source.get("additional_servers_count")),
        _count(source.get("additional_networks_count")),
    ]
    names: list[str] = []
    entries = source.get("additional_servers")
    if isinstance(entries, list):
        counts.append(len(entries))
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            label = entry.get("name") or entry.get("uuid")
            if label and str(label) not in names:
                names.append(str(label))
    return max(counts), tuple(names)


def multi_server_refusal(source: dict[str, Any], *, version: Version | None) -> str | None:
    """An application that also deploys to additional servers. NOT version-gated.

    The hazard exists on every release: the target is created on one server, so
    the additional deployments are dropped; QUIESCE can poll only the source
    server's daemon (invariant 9), while Coolify's fan-out stop returns early on
    the first non-functional server up to 4.3.x (StopApplication v4.1.2:18-25);
    and FINALIZE's delete orphans the per-server volumes (DeleteResourceJob
    v4.5.0:70-71,99-100). Only the REMEDY depends on the release: the
    destinations route exists from 4.3.0, add_destination's restrictions from 4.4.
    """
    count, names = additional_servers(source)
    if not count:
        return None
    re_add = (
        "in its Servers tab or with POST /applications/{uuid}/destinations"
        if supports("application_destinations_api", version)
        else "in its Servers tab"
    )
    rules = (
        " On Coolify >= 4.4 this removal is one-way for an application with persistent "
        "storage or built from docker compose, because Coolify will not add servers back "
        "to such an application. Deploying to several servers also needs a Docker image "
        "set in the General tab."
        if supports("multi_server_restrictions", version)
        else ""
    )
    listed = " (" + ", ".join(names) + ")" if names else ""
    return (
        f"this application also deploys to {count} additional server(s){listed}. The target "
        "would be created on the target server only, so those deployments would be "
        "dropped. Coolify's stop of the source does reach them, but this tool can check "
        "the daemon of the source server only, and a copy still running there would keep "
        "serving the domain next to the target. Remove each additional server on the "
        "source in the application's Servers tab (Configuration) while that server is "
        "reachable. Coolify stops the application there before detaching, but on an "
        "unreachable server it skips the stop and detaches anyway. The API's DELETE "
        "/applications/{uuid}/destinations/{destination_uuid} never stops anything; it "
        f"only detaches. Then migrate, and add the servers back to the target {re_add}, "
        "except the migration's target server: it becomes the primary, and Coolify "
        "refuses an additional destination on the primary's own server. If the "
        "application has persistent storage, each additional server holds its OWN copy "
        "of the volumes. Only the primary server's copy is migrated, and removing a "
        "server leaves its copy on that server." + rules
    )


def application_warnings(
    source: dict[str, Any], *, version: Version | None, source_wildcard: str | None = None
) -> list[str]:
    """Settings the target will not share. Silent on a stock application.

    A setting the create carries on ``version`` (domain/coolify_versions.py) is
    not reported: from 4.5.1 that includes the default COOLIFY_* variables and
    readonly labels. ``source_wildcard`` tells the app's own custom domains from
    the hosts bound to the source server (:func:`labels_route_beyond_domains`).
    """
    out: list[str] = []
    settings = _settings(source)

    if name := unshareable_image_name(source, version=version):
        out.append(
            f"docker_registry_image_name={name!r} is not carried: Coolify >= 4.6 refuses "
            "a second application of the team that builds the same image, and the source "
            "still holds it. The target is created without it, builds its image locally "
            "and pushes nothing to the registry. If something pulls that image, set a "
            "name on the target by hand; this one is free once the source no longer has it."
        )
    if _may_hold_hidden_git_password(source, version=version):
        out.append(
            "this application clones over HTTP(S) from a custom Git host, with no Git "
            "source or deploy key. From Coolify 4.6 it can hold an HTTPS password or token "
            "without a username, and no API shows that. If it does, the target's deploy "
            "fails after the source is stopped and the run rolls back. A public repository "
            "is fine."
        )
    if source.get("is_http_basic_auth_enabled") and (
        source.get("http_basic_auth_hash_algorithm") == "argon2id"
    ):
        out.append(
            "HTTP basic auth hashes with argon2id on the source; the target hashes the "
            "same password with bcrypt, so credentials keep working. argon2id cannot be "
            "sent on create — it is rejected unless the target server runs Caddy >= "
            "2.11 — so re-select it on the target by hand if it does."
        )
    if resolver := settings.get("traefik_certificate_resolver"):
        out.append(
            f"traefik_certificate_resolver={resolver!r} cannot be migrated, so the target "
            "uses its server's default resolver and may obtain its certificate "
            "differently. Resolver names are defined per server: make sure the target "
            "server's Traefik has it, then set it on the target by hand."
        )
    if settings.get("is_permanent_redirect_enabled") is True:
        out.append(
            "permanent redirects (301/308) cannot be migrated; the target answers the "
            "HTTP-to-HTTPS and www redirects with temporary 302/307 until you re-enable "
            "it by hand."
        )
    if settings.get("include_coolify_default_variables") is False and not (
        every_application_route_carries("include_coolify_default_variables", version)
    ):
        out.append(_DEFAULT_VARIABLES_WARNING)
    if settings.get("is_container_label_readonly_enabled") is False and source.get("custom_labels"):
        if not every_application_route_carries("is_container_label_readonly_enabled", version):
            out.append(
                "the source has readonly labels OFF, so its container labels may be "
                "hand-edited. The setting cannot be migrated, and a target created with it "
                "on regenerates its labels from its own domains — hand-made routers, "
                "middlewares or headers are lost. Re-apply them on the target by hand."
            )
        elif beyond := labels_route_beyond_domains(source, source_wildcard=source_wildcard):
            out.append(
                "the source has readonly labels OFF, but its labels route "
                f"{beyond}, which are not among its own custom domains — hosts bound to "
                "the source server, generated ones, or ones the DNS gate never checks. "
                "Kept verbatim, they would make the target answer (and request "
                "certificates) for hosts that still point at the source, so the target is "
                "created with readonly labels ON instead: it regenerates its labels from "
                "its own domains, and hand-made routers, middlewares or headers are lost. "
                "Re-apply them on the target by hand."
            )
    if settings.get("is_static") is True:
        out.append(
            "the source is a static site, and that setting rides under `settings`, which "
            "the create body never carries: the target is built and run as a regular "
            "application instead of being served by Coolify's static web server. Mark it "
            "static on the target by hand before switching traffic over."
        )
    if source.get("is_maintenance_enabled") is True:
        out.append(_MAINTENANCE_WARNING)
    if line := dockerfile_healthcheck_warning(source, version=version):
        out.append(line)
    if supports("compose_port_overrides_hidden", version) and (
        compose_hidden_port_overrides(source, version=version) is None
    ):
        out.append(_COMPOSE_PORTS_UNCHECKED_WARNING)
    if supports("run_options_parser", version) and (
        flags := newly_mapped_run_options(source.get("custom_docker_run_options"))
    ):
        out.append(
            f"custom_docker_run_options use {flags}, which Coolify ignored before 4.5 "
            "and applies from 4.5 on. The target — and the source's own next deploy — "
            "runs with them; check it behaves as the running source does."
        )
    if line := compose_image_override_warning(source):
        out.append(line)
    if line := git_known_hosts_warning(source):
        out.append(line)
    return out


def dockerfile_healthcheck_warning(source: dict[str, Any], *, version: Version | None) -> str | None:
    """The source runs its Dockerfile's HEALTHCHECK; the target runs Coolify's check.

    ``custom_healthcheck_found`` is in no create array and is set only by a deploy
    that parses the Dockerfile while Coolify's check is DISABLED, or on init
    (Application::parseHealthcheckFromDockerfile, v4.5.0:2686-2743, v4.5.1:2737).
    So a source with it set and Coolify's check enabled runs the Dockerfile's
    check — up to 4.5.0 Coolify adds its own only when none was found
    (ApplicationDeploymentJob v4.5.0:4196-4198) — while the target never learns
    of it and runs Coolify's configured check: path, port and type. From 4.5.1 an
    enabled Coolify check replaces the Dockerfile's on every deploy (v4.5.1:
    4471-4486), so the source's own next deploy switches too, and so does a
    rollback's restart of the source (a full deploy for these build packs,
    :263); an unhealthy new container is removed and the deploy fails (:5256).

    A warning, not a refusal: whether Coolify's configured check passes in this
    image cannot be known at plan time.
    """
    if source.get("custom_healthcheck_found") is not True:
        return None
    if source.get("health_check_enabled") is False:
        return None
    line = (
        "the source's Dockerfile has its own HEALTHCHECK while Coolify's health check "
        "is enabled. The running source uses the Dockerfile's check, but the target "
        "cannot know the Dockerfile had one, so it runs Coolify's configured check "
        "instead (its path, port and type). If that check does not pass in this image "
        "— a wrong path or port, no curl or wget — the target's deploy fails after the "
        "source is stopped, and the run rolls back."
    )
    if supports("coolify_healthcheck_replaces_dockerfile", version):
        return (
            line + " From Coolify 4.5.1 the source switches too: its next deploy, and a "
            "rollback's restart of it, run Coolify's check — so an unverified check can "
            "leave the SOURCE down after a rollback. Before migrating, either disable "
            "Coolify's health check on the source (the Dockerfile HEALTHCHECK then "
            "applies on both), or redeploy the source once to prove the configured "
            "check passes."
        )
    return (
        line + " Before migrating, either disable Coolify's health check on the source "
        "(the Dockerfile HEALTHCHECK then applies on both), or make sure its configured "
        "check passes in this image."
    )


_DEFAULT_VARIABLES_WARNING = (
    "include_coolify_default_variables is off on the source and cannot be migrated: "
    "the target's containers get COOLIFY_APP_NAME, COOLIFY_PROJECT_NAME, "
    "COOLIFY_ENVIRONMENT_NAME and COOLIFY_SERVER_IP until you turn it off by hand."
)

#: Maintenance mode (4.5.0+) is a UI toggle only. Its routes are a file in the
#: server's proxy configuration (dynamic/coolify-maintenance.yaml, for Caddy
#: dynamic/Caddyfile) that Server::setupMaintenancePages writes for every
#: resource with the flag set, running or not (Server v4.7.0:920-928,
#: :984-1019). Only a start, a production deploy, a delete, a proxy start or the
#: toggle rewrite it (syncMaintenancePage callers, v4.7.0: StartService:94,
#: ADJ:754, DeleteResourceJob:141, Maintenance.php:50;
#: ProxyStatusChangedNotification:38) — never a stop or a domain PATCH, so a kept
#: source's route outlives both. From 4.7.1 a readonly-labels-off app's routes
#: come from its custom_labels (Application::maintenanceProxyLabels v4.7.1:649),
#: which the release does not touch either. Turning maintenance off rewrites the
#: file without it, on every release. It is no domain holder: the conflict check
#: and the managed-DNS release read fqdn and docker_compose_domains only.
_MAINTENANCE_WARNING = (
    "the source is in maintenance mode, which cannot be migrated: the target comes up "
    "serving the real application instead of the maintenance page. Re-enable it on the "
    "target by hand before switching traffic if that is not what you want. With "
    "--finalize keep or rename, turn maintenance mode off on the source once the run "
    "has finalized: its maintenance route is a file in the source server's proxy "
    "configuration that neither the stop nor the release of its domains removes, so "
    "that proxy keeps answering 503 for the moved hosts and keeps their certificates "
    "in use."
)


def _first_port(raw: object) -> int | None:
    for part in str(raw or "").split(","):
        if part.strip().isdigit():
            return int(part.strip())
    return None


def _label_text(raw: object) -> str:
    """custom_labels as text. The UI stores them base64, the API stores plaintext."""
    if not isinstance(raw, str) or not raw.strip():
        return ""
    if "traefik." in raw or "caddy" in raw:
        return raw
    try:
        return base64.b64decode(raw, validate=True).decode("utf-8")
    except (binascii.Error, ValueError):
        return raw


_TRAEFIK_PORT = re.compile(r"\.loadbalancer\.server\.port=(\d+)")
_CADDY_PORT = re.compile(r"\{\{\s*upstreams\s+(\d+)\s*\}\}")

#: A Traefik router rule's host matchers; HostRegexp cannot be enumerated.
_TRAEFIK_HOST_RULE = re.compile(r"\b(Host|HostSNI|HostRegexp)\(([^)]*)\)")
_BACKTICKED = re.compile(r"`([^`]*)`")
#: A Caddy site address label (`caddy_0=https://a.example.com`, docker.php
#: generateLabelsApplication).
_CADDY_SITE = re.compile(r"^\s*caddy(?:_\d+)?\s*=\s*(.+?)\s*$", re.MULTILINE)


def labels_route_beyond_domains(
    source: dict[str, Any], *, source_wildcard: str | None
) -> list[str]:
    """Hosts the source's custom_labels route that are not its own custom domains.

    Asked before a target keeps those labels VERBATIM (readonly labels off,
    carried from 4.5.1): the deploy then routes exactly what the labels say
    (ApplicationDeploymentJob v4.5.1:4393-4399), never regenerating them from the
    target's domains. A server-bound host is rewritten onto the target's wildcard
    in its domains but not in hand-kept labels, a generated host names the
    source's IP, and a host only the labels name is one the DNS gate never
    checks — each would make the target route, and request a certificate for, a
    host that still resolves to the source (invariant 7). Empty means only the
    app's own custom domains are routed, which the DNS gate guards. A HostRegexp
    rule cannot be enumerated and is reported as such. PURE.
    """
    text = _label_text(source.get("custom_labels"))
    if not text:
        return []
    own = set(custom_hosts(source.get("fqdn"), source_wildcard=source_wildcard))
    return sorted({h for h in _label_routes(text) if h not in own})


def _label_routes(text: str) -> list[str]:
    """Every host a Traefik router rule or a Caddy site label in ``text`` routes.

    The ONE label parser (:func:`labels_route_beyond_domains`,
    :func:`label_routed_release_hosts`, and per proxy for a compose:
    :func:`compose_hosts_routed_after_release`). A HostRegexp rule cannot be
    enumerated and comes back as ``HostRegexp(...)``. PURE.
    """
    return [*_traefik_routes(text), *_caddy_routes(text)]


def _traefik_routes(text: str) -> list[str]:
    """What the Traefik router rules in ``text`` route (:func:`_label_routes`). PURE."""
    routed: list[str] = []
    for matcher, args in _TRAEFIK_HOST_RULE.findall(text):
        if matcher == "HostRegexp":
            routed.append(f"HostRegexp({args.strip()})")
            continue
        routed.extend(h for raw in _BACKTICKED.findall(args) if (h := normalise_host(raw)))
    return routed


def _caddy_routes(text: str) -> list[str]:
    """What the Caddy site labels in ``text`` route (:func:`_label_routes`). PURE."""
    routed: list[str] = []
    for site in _CADDY_SITE.findall(text):
        routed.extend(
            h for raw in re.split(r"[,\s]+", site.strip("\"'")) if raw and (h := normalise_host(raw))
        )
    return routed


# ── a kept source's labels (finalize keep / rename) ──────────────────────────
# FINALIZE lets a kept or renamed source go of its custom hosts with one domain
# PATCH (api/resources.release_application_domains). That PATCH rebuilds
# custom_labels from the new fqdn only while readonly labels is on
# (`is_container_label_readonly_enabled && $requestHasDomains ...`,
# ApplicationsController v4.1.2:2668, v4.3.10:3122, v4.5.0:3777, v4.5.1:3814,
# v4.6.0:3863, v4.7.2:4107). Every deploy of a non-compose application —
# /restart included — writes the STORED custom_labels into the container and
# replaces only their `coolify.*` lines (ApplicationDeploymentJob
# v4.1.2:3099-3115, v4.5.0:4118-4132, v4.7.2:4740-4763; every deploy_* but the
# compose one calls generate_compose_file). So with readonly labels off the
# release changes the fqdn and nothing the proxy reads: the next deploy of the
# kept source routes the moved hosts again, next to the target, and requests
# their certificates. Nothing in Coolify notices: the conflict check and the
# managed-DNS release read fqdn and docker_compose_domains only.
#
# Not a compose application: the labels Coolify generates for it come from
# docker_compose_domains at every parse (parsers v4.7.2:2207-2266), and
# deploy_docker_compose_buildpack (ApplicationDeploymentJob v4.7.2:876) never
# reads custom_labels. Not a service: custom_labels is an applications column
# only (migration 2023_10_18_072519_add_custom_labels_applications_table).
#
# Both still keep what the COMPOSE says: each parser starts a service's labels
# from its own `labels:` and merges the generated ones on top
# (applicationParser v4.1.2:665,1311,1400, v4.5.0:1472,2130,2263,
# v4.7.2:1520,2170,2303; serviceParser v4.1.2:1997,2588,2674,
# v4.5.0:2858,3447,3570, v4.7.2:2930,3518,3641), whatever the readonly
# setting (the parsers never read it). A router written into the compose by
# hand therefore outlives the release of the domains on every release — where
# the proxy still serves its container:
#
# * Coolify's Traefik serves only containers labelled traefik.enable=true: it
#   runs with --providers.docker.exposedbydefault=false (proxy.php v4.1.2:351,
#   v4.5.0:809, v4.7.2:809; swarm alike at :340, :798, :798). The one such
#   label Coolify writes for a resource comes from fqdnLabelsForTraefik
#   (docker.php v4.1.2:417, v4.5.0:950, v4.7.2:1048), which each parser calls
#   only for a compose service that has a domain (`$fqdns->count() > 0`:
#   applicationParser v4.1.2:1320, v4.5.0:2139, v4.7.2:2179; serviceParser
#   v4.1.2:2597, v4.5.0:3456, v4.7.2:3527). So a Traefik router routes after
#   the release only on a service that sets traefik.enable=true itself or keeps
#   a domain (:func:`_traefik_serves_after_release`); on any other the release
#   stops it, unless someone edited the proxy to expose every container, which
#   no API shows.
# * caddy-docker-proxy has no such switch (Coolify starts it with a polling
#   interval and a Caddyfile path only, proxy.php v4.1.2:372-373,
#   v4.7.2:831-832): a Caddy site label always routes.
#
# What provably routes is :func:`compose_hosts_routed_after_release`, refused
# under keep and rename like hand-kept custom_labels. What the plan cannot tell
# — a Traefik router on a service the proxy serves only if it was edited
# (:func:`compose_routes_unexposed`), a host docker compose fills in from a
# variable, the env rows a SPECIFIC_SERVICES part is routed from — is warned
# about instead (:func:`compose_routes_unseen`).

#: The build pack whose deploys never use custom_labels.
_LABELS_FROM_COMPOSE = "dockercompose"


def readonly_labels(source: Mapping[str, Any]) -> bool | None:
    """Does Coolify manage this application's labels (readonly labels on)? PURE.

    ``settings.is_container_label_readonly_enabled``, a boolean cast
    (ApplicationSetting v4.1.2:16, v4.7.2:80), on by default since migration
    2025_01_08_154008 (present at v4.1.2). ``None`` when the GET does not say:
    the application GET returns no ``settings`` on 4.1.x, and only from 4.2
    nests them under ``settings``. Read by key, never by version.
    """
    settings = source.get("settings")
    value = (
        settings.get("is_container_label_readonly_enabled")
        if isinstance(settings, Mapping)
        else None
    )
    return value if isinstance(value, bool) else None


def label_routed_release_hosts(
    source: Mapping[str, Any], *, source_wildcard: str | None, held: Iterable[str] = ()
) -> list[str]:
    """The custom hosts FINALIZE releases that this application's stored labels route.

    Whatever the readonly setting says — :func:`hosts_routed_after_release`
    adds that. The released hosts are the custom ones of the fqdn
    (domain/domains.custom_hosts: neither generated nor under the source
    wildcard), in fqdn order, then the custom ones of ``held``: the hosts the
    source held BEFORE the release (:func:`_with_held`). A HostRegexp rule
    cannot be enumerated: it is returned, after them, whenever there is a host
    to release. Empty for a dockercompose application, whose deploys never read
    custom_labels. PURE.
    """
    if source.get("build_pack") == _LABELS_FROM_COMPOSE:
        return []
    released = _with_held(
        custom_hosts(source.get("fqdn"), source_wildcard=source_wildcard),
        held,
        source_wildcard=source_wildcard,
    )
    text = _label_text(source.get("custom_labels"))
    if not released or not text:
        return []
    return _routed_among(released, _label_routes(text))


def _with_held(
    released: list[str], held: Iterable[str], *, source_wildcard: str | None
) -> list[str]:
    """``released``, then the custom hosts of ``held`` it lacks. PURE.

    ``held`` is what the source held before FINALIZE let go of it (the restore
    body CREATE journalled, api/resources.release_source_domains). A FINALIZE
    resumed after its domain PATCH reads a source that no longer holds them, so
    the current domains alone would find nothing to ask about.
    """
    hosts = (normalise_host(raw) for raw in held)
    extra = (h for h in hosts if h and is_custom(h, source_wildcard=source_wildcard))
    return list(dict.fromkeys([*released, *extra]))


def _routed_among(released: list[str], routes: list[str]) -> list[str]:
    """The ``released`` hosts ``routes`` names, then every HostRegexp rule in it."""
    named = set(routes)
    hit = [h for h in released if h in named]
    hit.extend(sorted({r for r in routes if r.startswith("HostRegexp(")}))
    return hit


def hosts_routed_after_release(
    source: Mapping[str, Any], *, source_wildcard: str | None, held: Iterable[str] = ()
) -> list[str]:
    """The released custom hosts this source still routes once FINALIZE let go of them.

    Non-empty only when readonly labels is known to be OFF and the stored labels
    route a host the release removes from the fqdn — or, with ``held``, one the
    source held before the release (:func:`label_routed_release_hosts`). The ONE
    predicate behind both the plan's keep/rename refusal
    (:func:`kept_source_label_refusals`) and FINALIZE's report, which re-reads
    the source at release time (api/resources.release_application_domains). PURE.
    """
    if readonly_labels(source) is not False:
        return []
    return label_routed_release_hosts(source, source_wildcard=source_wildcard, held=held)


def kept_source_label_refusals(
    source: Mapping[str, Any], *, source_wildcard: str | None
) -> list[str]:
    """Why a source FINALIZE keeps (keep or rename) would go on routing its moved hosts.

    A refusal, not a warning: the release is FINALIZE's promise that a kept
    source cannot claim the hosts twice, and with verbatim labels it provably
    breaks it on the next deploy. Delete removes the source, so the planner
    stores this on ``ResourcePlan.kept_source_refusals`` and the plan applies it
    under its policy at read time. PURE.
    """
    hosts = hosts_routed_after_release(source, source_wildcard=source_wildcard)
    if not hosts:
        return []
    return [
        f"readonly labels are off on this application and its labels route "
        f"{', '.join(hosts)}, which finalize moves to the target. With --finalize keep or "
        "rename the source stays, and Coolify keeps its labels exactly as stored when "
        "finalize removes those hosts from its domains: its next deploy (a restart, a "
        "redeploy, a git push) routes them again next to the target and requests their "
        "certificates. Switch the source's label management back to Coolify (Readonly "
        "labels on; 'Managed by Coolify' on newer releases), which regenerates its labels "
        "from its domains and drops hand-made routers, middlewares or headers, then plan "
        "again - or finalize with --finalize delete."
    ]


def kept_source_label_warnings(
    source: Mapping[str, Any], *, source_wildcard: str | None
) -> list[str]:
    """:func:`kept_source_label_refusals` when the readonly setting cannot be read.

    Coolify 4.1 returns no application settings, and readonly labels is on by
    default — when it is, the release regenerates the labels without the moved
    hosts. A warning, then: the plan cannot know. PURE.
    """
    if readonly_labels(source) is not None:
        return []
    hosts = label_routed_release_hosts(source, source_wildcard=source_wildcard)
    if not hosts:
        return []
    return [
        f"this application's labels route {', '.join(hosts)}, which finalize moves to the "
        "target, and the API does not show whether its readonly labels are on (Coolify 4.1 "
        "returns no application settings). They are by default, and then finalize "
        "regenerates the labels without those hosts. If they are off, a kept or renamed "
        "source routes them again on its next deploy, next to the target: check Readonly "
        "labels on the source, and switch them on (or finalize with --finalize delete) "
        "if they are off."
    ]


def _compose_released_hosts(
    source: Mapping[str, Any], *, collection: str, source_wildcard: str | None
) -> list[str]:
    """The custom hosts FINALIZE releases from a compose-backed source, in order. PURE.

    A dockercompose application gives up those of its docker_compose_domains
    (api/resources.release_application_domains), a service those of its
    sub-applications' url and fqdn (release_service_urls). Nothing else
    deploys from a compose.
    """
    if collection == "applications":
        if source.get("build_pack") != _LABELS_FROM_COMPOSE:
            return []
        values = list(compose_domains(source.get("docker_compose_domains")).values())
    elif collection == "services":
        values = [
            str(app.get(key) or "")
            for app in source.get("applications") or []
            if isinstance(app, Mapping)
            for key in ("url", "fqdn")
        ]
    else:
        return []
    hosts = (h for v in values for h in custom_hosts(v, source_wildcard=source_wildcard))
    return list(dict.fromkeys(hosts))


def _compose_backed(source: Mapping[str, Any], collection: str) -> bool:
    """A dockercompose application or a service: what deploys from a compose."""
    if collection == "applications":
        return source.get("build_pack") == _LABELS_FROM_COMPOSE
    return collection == "services"


#: The spellings Go's strconv.ParseBool takes: Traefik decodes ``traefik.enable``
#: with it (traefik/paerser).
_GO_TRUE = frozenset({"1", "t", "T", "TRUE", "true", "True"})
_GO_FALSE = frozenset({"0", "f", "F", "FALSE", "false", "False"})


def _traefik_enable(labels: str) -> bool | None:
    """A compose service's own ``traefik.enable``: None when unset or unreadable. PURE.

    The last one wins, as in docker compose's list form. A YAML boolean
    (``traefik.enable: true``) arrives here as ``True``, which Go reads too.
    """
    value: bool | None = None
    for line in labels.splitlines():
        key, sep, raw = line.partition("=")
        if sep and key.strip() == "traefik.enable":
            raw = raw.strip()
            value = True if raw in _GO_TRUE else False if raw in _GO_FALSE else None
    return value


#: A compose variable naming a service's URL: ``SERVICE_URL_WEB``,
#: ``SERVICE_FQDN_MY_APP_3000`` (parseServiceEnvironmentVariable, services.php
#: v4.7.2:597-627: an all-digit last segment is the port).
_SERVICE_URL_VARIABLE = re.compile(r"SERVICE_(?:FQDN|URL)_([A-Za-z0-9_]+)")


def _environment_text(body: Mapping[str, Any]) -> list[str]:
    """A compose service's ``environment`` and ``build.args``, as KEY=value lines. PURE.

    What both parsers read for the SERVICE_* variables (applicationParser
    v4.7.2:1239-1241, serviceParser v4.7.2:2631-2633).
    """
    build = body.get("build")
    out: list[str] = []
    for raw in (body.get("environment"), build.get("args") if isinstance(build, Mapping) else None):
        if isinstance(raw, Mapping):
            out.extend(f"{k}={'' if v is None else v}" for k, v in raw.items())
        elif isinstance(raw, list):
            out.extend(str(item) for item in raw)
    return out


def _names_own_url(services: Mapping[str, Mapping[str, Any]], name: str) -> bool:
    """Does any service's environment name ``name``'s SERVICE_URL_*/SERVICE_FQDN_*? PURE.

    Matched like Coolify matches them: lowercased, ``-`` and ``.`` read as
    ``_`` (normalizeComposeServiceName, domains.php v4.7.2:381-384), an
    all-digit last segment taken for the port.
    """
    want = name.replace("-", "_").replace(".", "_").lower()
    for body in services.values():
        for line in _environment_text(body):
            for found in _SERVICE_URL_VARIABLE.findall(line):
                head, _, last = found.rpartition("_")
                named = head if head and last.isdigit() else found
                if named.lower() == want:
                    return True
    return False


def _declares_service_url(body: Mapping[str, Any]) -> bool:
    """Does this compose service declare a SERVICE_FQDN_*/SERVICE_URL_* key itself? PURE."""
    return any(
        line.partition("=")[0].strip().startswith(("SERVICE_FQDN_", "SERVICE_URL_"))
        for line in _environment_text(body)
    )


def _keeps_domain_after_release(
    source: Mapping[str, Any],
    *,
    collection: str,
    name: str,
    services: Mapping[str, Mapping[str, Any]],
    source_wildcard: str | None,
    version: Version | None,
) -> bool:
    """Does compose service ``name`` still have a domain once FINALIZE released? PURE.

    Then Coolify generates traefik.enable=true for it on the next deploy (see the
    note above :data:`_LABELS_FROM_COMPOSE`).

    A dockercompose application keeps the generated and server-bound hosts of its
    docker_compose_domains entry (api/resources.release_application_domains). An
    entry the release leaves blank is stored ``['domain' => null]``
    (ApplicationsController v4.1.2:2605, v4.7.2:3993) and comes back generated on
    the next parse while the compose names the service's SERVICE_URL_*/FQDN_*
    variable — before 4.3.17 (``compose_blank_domain_regenerated``), or on any
    release when there is no entry at all.

    A service keeps a sub-application that held no custom host as it is; one that
    did is blanked whole (release_service_urls) and gets a generated fqdn back on
    the next parse when the service declares a SERVICE_FQDN_*/SERVICE_URL_* key
    itself (serviceParser v4.1.2:1732,1806, v4.5.0:2591,2671, v4.7.2:2663,2743).
    A SPECIFIC_SERVICES part is routed from env rows Coolify refills when blank
    (generateServiceSpecificFqdns, docker.php v4.7.2:757-855): it always keeps
    one. Any other compose service (a ServiceDatabase) has no domain.
    """
    body = services.get(name) or {}
    if collection == "applications":
        entries = compose_domains(source.get("docker_compose_domains"))
        normalised = name.replace("-", "_").replace(".", "_")
        entry = entries.get(name, entries.get(normalised))
        if entry is not None and without_custom(entry, source_wildcard=source_wildcard):
            return True
        if not _names_own_url(services, name):
            return False
        return entry is None or supports("compose_blank_domain_regenerated", version)
    parts = {
        str(app.get("name")): app
        for app in source.get("applications") or []
        if isinstance(app, Mapping)
    }
    part = parts.get(name)
    if part is None:
        return False
    if route_env_keys([part]):
        return True
    values = [str(part.get(key) or "") for key in ("url", "fqdn")]
    untouched = not any(custom_hosts(v, source_wildcard=source_wildcard) for v in values)
    if untouched and any(v.strip() for v in values):
        return True
    # Blanked by the release (or already, on a resumed FINALIZE), or never set.
    return _declares_service_url(body)


def _traefik_serves_after_release(
    source: Mapping[str, Any],
    *,
    collection: str,
    name: str,
    labels: str,
    services: Mapping[str, Mapping[str, Any]],
    source_wildcard: str | None,
    version: Version | None,
) -> bool | None:
    """Does Coolify's Traefik serve compose service ``name`` once FINALIZE released? PURE.

    True when the service keeps a domain (Coolify then labels it
    traefik.enable=true itself, on top of the compose's labels) or sets
    traefik.enable=true; False when it keeps none and sets traefik.enable=false,
    which no proxy setting overrides; None when it keeps none and sets nothing —
    the proxy then ignores it unless it was edited to expose every container.
    """
    if _keeps_domain_after_release(
        source,
        collection=collection,
        name=name,
        services=services,
        source_wildcard=source_wildcard,
        version=version,
    ):
        return True
    return _traefik_enable(labels)


def _compose_routers(
    source: Mapping[str, Any],
    *,
    collection: str,
    source_wildcard: str | None,
    version: Version | None,
) -> list[tuple[str, str, bool | None]]:
    """``(service, labels, Traefik serves it)`` for each compose service with labels. PURE.

    Read off ``docker_compose_raw``, the operator's compose: the parsed
    ``docker_compose`` holds the generated labels too. Empty when it cannot be
    read.
    """
    services = _parsed_compose_services(source.get("docker_compose_raw")) or {}
    out: list[tuple[str, str, bool | None]] = []
    for name, body in services.items():
        labels = _compose_label_text(body.get("labels"))
        if not labels:
            continue
        serves = _traefik_serves_after_release(
            source,
            collection=collection,
            name=str(name),
            labels=labels,
            services=services,
            source_wildcard=source_wildcard,
            version=version,
        )
        out.append((str(name), labels, serves))
    return out


def _release_routes(
    source: Mapping[str, Any],
    *,
    collection: str,
    source_wildcard: str | None,
    held: Iterable[str],
    version: Version | None,
) -> tuple[list[str], list[str], list[str]]:
    """``(routed, unexposed, unexposed_on)`` for a compose-backed source. PURE.

    ``routed``: the released hosts (then every HostRegexp rule) that a Caddy site
    label, or a Traefik router on a service Traefik still serves, routes after
    the release. ``unexposed``: those that only a Traefik router on a service
    that neither keeps a domain nor sets traefik.enable names, on the compose
    services ``unexposed_on``. Never a host in both.
    """
    if not _compose_backed(source, collection):
        return [], [], []
    released = _with_held(
        _compose_released_hosts(source, collection=collection, source_wildcard=source_wildcard),
        held,
        source_wildcard=source_wildcard,
    )
    if not released:
        return [], [], []
    routers = _compose_routers(
        source, collection=collection, source_wildcard=source_wildcard, version=version
    )
    routes: list[str] = []
    for _, labels, serves in routers:
        routes.extend(_caddy_routes(labels))
        if serves:
            routes.extend(_traefik_routes(labels))
    routed = _routed_among(released, routes)
    unexposed: list[str] = []
    on: list[str] = []
    for name, labels, serves in routers:
        if serves is not None:
            continue
        found = [h for h in _routed_among(released, _traefik_routes(labels)) if h not in routed]
        if found:
            on.append(name)
            unexposed.extend(found)
    return routed, list(dict.fromkeys(unexposed)), on


def compose_hosts_routed_after_release(
    source: Mapping[str, Any],
    *,
    collection: str,
    source_wildcard: str | None,
    held: Iterable[str] = (),
    version: Version | None = None,
) -> list[str]:
    """The released custom hosts that routers written into the source's compose route.

    Each parser merges a service's own compose ``labels:`` into every deploy (see
    the note above :data:`_LABELS_FROM_COMPOSE`), so releasing the domains of a
    dockercompose application or a service stops only the routers Coolify
    generates from them: one the operator wrote into the compose routes its host
    again on the kept source's next deploy, next to the target — a Caddy site
    label always, a Traefik router where Traefik still serves its container
    (:func:`_traefik_serves_after_release`; the others are
    :func:`compose_routes_unexposed`). Only literal hosts are seen; a rule built
    from a variable (``Host(`${DOMAIN}`)``) is what :func:`compose_routes_unseen`
    reports. A HostRegexp rule is returned like :func:`label_routed_release_hosts`
    returns it. ``held``: the hosts the source held before the release
    (:func:`_with_held`). ``version``: the instance's release, unknown when
    ``None`` (``compose_blank_domain_regenerated`` then holds).

    The ONE predicate behind the plan's keep/rename refusal
    (:func:`kept_source_compose_label_refusals`) and FINALIZE's report, which
    asks it of the GET its release is built from (api/resources). PURE.
    """
    routed, _, _ = _release_routes(
        source, collection=collection, source_wildcard=source_wildcard, held=held, version=version
    )
    return routed


def compose_routes_unexposed(
    source: Mapping[str, Any],
    *,
    collection: str,
    source_wildcard: str | None,
    version: Version | None = None,
) -> tuple[list[str], list[str]]:
    """Released hosts only Traefik routers on services Coolify's Traefik ignores name.

    ``(hosts, compose services)``: routers written into the compose for a host
    FINALIZE releases, on services that keep no domain after the release and set
    no ``traefik.enable`` (:func:`_traefik_serves_after_release` is None). The
    release stops them — Coolify's Traefik serves only containers labelled
    traefik.enable=true — unless the proxy was edited to expose every container,
    which the plan cannot see. A warning, then; never a host
    :func:`compose_hosts_routed_after_release` returns. PURE.
    """
    _, hosts, on = _release_routes(
        source, collection=collection, source_wildcard=source_wildcard, held=(), version=version
    )
    return hosts, on


#: A variable reference docker compose fills in: ``$X`` or ``${X...}``.
_VARIABLE = re.compile(r"\$\{?[A-Za-z_]")


def label_escaping(source: Mapping[str, Any], *, collection: str) -> bool | None:
    """Does Coolify escape ``$`` in this compose-backed source's labels? PURE.

    With escaping on (the column default, migration 2024_05_15_151236, present
    at v4.1.2) every ``$`` of a compose label becomes ``$$`` before the compose
    is written (escapeDollarSign, docker.php v4.1.2:1274, v4.7.2:2096; called
    by applicationParser v4.1.2:1313-1316, v4.5.0:2132-2135, v4.7.2:2172-2175
    and serviceParser v4.1.2:2590-2593, v4.5.0:3449-3452, v4.7.2:3520-3523), so
    docker compose fills in no variable there and ``Host(`${DOMAIN}`)`` routes
    nothing. A service carries the flag at its top level on every release (a
    column, not in Service's ``$hidden``: v4.1.2:36, v4.7.2:39,86-89); an
    application in its ``settings``, which the GET nests from 4.2 and leaves
    out on 4.1.x (``None``). Read by key, never by version.
    """
    if collection == "services":
        value = source.get("is_container_label_escape_enabled")
    else:
        settings = source.get("settings")
        value = (
            settings.get("is_container_label_escape_enabled")
            if isinstance(settings, Mapping)
            else None
        )
    return value if isinstance(value, bool) else None


def compose_routes_unseen(
    source: Mapping[str, Any],
    *,
    collection: str,
    source_wildcard: str | None,
    version: Version | None = None,
) -> tuple[list[str], list[str]]:
    """What routers written into the compose may route that the plan cannot match.

    ``(variable_rules, unmatched)``, both empty unless FINALIZE has something to
    release, and never a host :func:`compose_hosts_routed_after_release` or
    :func:`compose_routes_unexposed` returns — the first is refused, these and
    the second are only warned about. A Traefik router on a service that keeps no
    domain and sets traefik.enable=false routes nothing and is not counted:

    * ``variable_rules``: ``Host()``/``HostSNI()`` rules and Caddy site labels
      built from a variable, which docker compose fills in at every deploy
      unless Coolify escapes the labels (:func:`label_escaping` known on). The
      plan does not resolve them.
    * ``unmatched``: for a service with a SPECIFIC_SERVICES part (minio, logto,
      garage, silo), which Coolify routes from env rows rather than its fqdn
      (generateServiceSpecificFqdns, docker.php v4.5.0:660-758,
      v4.7.2:757-855; serviceParser v4.7.2:3457-3458) and FINALIZE blanks
      when they hold a custom host
      (api/resources.release_service_urls): the custom hosts the compose's
      routers name that are none of its released domains, and every HostRegexp
      rule the refusal did not take. Those rows are no part of the GET this
      reads, so the plan cannot tell whether such a host is one of them.

    PURE.
    """
    if not _compose_backed(source, collection):
        return [], []
    released = _compose_released_hosts(
        source, collection=collection, source_wildcard=source_wildcard
    )
    route_keys = (
        route_env_keys(source.get("applications")) if collection == "services" else frozenset()
    )
    if not released and not route_keys:
        return [], []
    routers = _compose_routers(
        source, collection=collection, source_wildcard=source_wildcard, version=version
    )
    # A Traefik router on a service nothing serves is no route of anything.
    traefik = "\n".join(labels for _, labels, serves in routers if serves is not False)
    caddy = "\n".join(labels for _, labels, _ in routers)
    variables: list[str] = []
    if label_escaping(source, collection=collection) is not True:
        rules = {
            f"{matcher}({args.strip()})"
            for matcher, args in _TRAEFIK_HOST_RULE.findall(traefik)
            if matcher != "HostRegexp" and _VARIABLE.search(args)
        }
        sites = {
            f"caddy {site.strip()}"
            for site in _CADDY_SITE.findall(caddy)
            if _VARIABLE.search(site)
        }
        variables = sorted(rules | sites)
    unmatched: list[str] = []
    if route_keys:
        routes = [*_traefik_routes(traefik), *_caddy_routes(caddy)]
        unmatched = [
            h
            for h in dict.fromkeys(routes)
            if not h.startswith("HostRegexp(")
            and h not in released
            and is_custom(h, source_wildcard=source_wildcard)
        ]
        if not released:
            unmatched.extend(sorted({r for r in routes if r.startswith("HostRegexp(")}))
    return variables, unmatched


_COMPOSE_ROUTER_HARM = (
    "Coolify adds a compose's own labels to every deploy, whatever its domains say, and its "
    "proxy still serves these (a Caddy site label, or a Traefik router on a service that "
    "keeps a domain or sets traefik.enable=true), so with --finalize keep or rename the kept "
    "source routes those hosts again on its next deploy (a restart, a redeploy, a git push), "
    "next to the target, and requests their certificates."
)


def _compose_router_remedy(collection: str) -> str:
    """How to clear a compose router refusal, for the source's kind. PURE."""
    if collection == "applications":
        # Every deploy of a dockercompose app reloads its compose from git — the
        # target's too — and the target routes its hosts from the
        # docker_compose_domains CREATE claimed.
        return (
            "Remove those routers from the compose file in git, reload the compose in "
            "Coolify ('Reload compose' on the source, or a redeploy) so the plan sees it, and "
            "plan again - Coolify generates the routers for these hosts from the domains, on "
            "the target as well - or finalize with --finalize delete."
        )
    # The target runs a copy of the SOURCE's compose (resources.carry_source_compose).
    return (
        "Remove those routers from the source service's compose in Coolify and plan again - "
        "the target runs a copy of that compose, and Coolify generates the routers for these "
        "hosts from the domains - or finalize with --finalize delete."
    )


def kept_source_compose_label_refusals(
    source: Mapping[str, Any],
    *,
    collection: str,
    source_wildcard: str | None,
    version: Version | None = None,
) -> list[str]:
    """Why a kept (keep or rename) compose-backed source would go on routing moved hosts.

    A refusal, like :func:`kept_source_label_refusals` and for the same reason:
    the release is FINALIZE's promise that a kept source cannot claim the
    hosts twice, and a router written into the compose that the proxy still
    serves provably breaks it on the next deploy
    (:func:`compose_hosts_routed_after_release`). Delete removes the source, so
    the planner stores this on ``ResourcePlan.kept_source_refusals`` and the plan
    applies it under its policy at read time. PURE.
    """
    hosts = compose_hosts_routed_after_release(
        source, collection=collection, source_wildcard=source_wildcard, version=version
    )
    if not hosts:
        return []
    return [
        f"routers written into its compose route {', '.join(hosts)}, which finalize moves "
        f"to the target. {_COMPOSE_ROUTER_HARM} {_compose_router_remedy(collection)}"
    ]


def kept_source_compose_label_warnings(
    source: Mapping[str, Any],
    *,
    collection: str,
    source_wildcard: str | None,
    version: Version | None = None,
) -> list[str]:
    """What a kept compose-backed source's own routers may route that the plan cannot tell.

    :func:`compose_routes_unexposed` and :func:`compose_routes_unseen` as warning
    lines, held on ``ResourcePlan.kept_source_warnings`` and shown only under keep
    and rename. Never about a host :func:`kept_source_compose_label_refusals`
    names, so the plan does not show one host as both a refusal and a warning.
    PURE.
    """
    unexposed, on = compose_routes_unexposed(
        source, collection=collection, source_wildcard=source_wildcard, version=version
    )
    variables, unmatched = compose_routes_unseen(
        source, collection=collection, source_wildcard=source_wildcard, version=version
    )
    where = (
        "the compose file in git"
        if collection == "applications"
        else "the source service's compose in Coolify"
    )
    remedy = f"remove those routers from {where}, or finalize with --finalize delete."
    tail = (
        "If one does, a kept or renamed source routes it again on its next deploy, next to "
        f"the target, and requests its certificate: {remedy}"
    )
    out: list[str] = []
    if unexposed:
        which = (
            f"compose service {on[0]}, which keeps no domain after finalize and sets"
            if len(on) == 1
            else f"compose services {', '.join(on)}, which keep no domain after finalize and set"
        )
        out.append(
            f"routers written into its compose route {', '.join(unexposed)}, which finalize "
            f"moves to the target, on {which} no traefik.enable. Coolify's Traefik serves "
            "only containers labelled "
            "traefik.enable=true (--providers.docker.exposedbydefault=false) and adds that "
            "label only for a service with a domain, so finalize stops these routers - unless "
            "this server's proxy was edited to expose every container, which the plan cannot "
            "tell. If it was, a kept or renamed source routes those hosts again on its next "
            f"deploy, next to the target, and requests their certificates: {remedy}"
        )
    if variables:
        if label_escaping(source, collection=collection) is False:
            escaping = "its label escaping is off"
        elif collection == "applications":
            escaping = (
                "the API does not show whether its label escaping is on (Coolify 4.1 "
                "returns no application settings)"
            )
        else:
            escaping = "the API does not show whether its label escaping is on"
        out.append(
            f"routers written into its compose build their hosts from variables "
            f"({', '.join(variables)}), and {escaping}, so docker compose fills them in at "
            "every deploy: the plan cannot tell whether they name a host finalize moves to "
            f"the target. {tail}"
        )
    if unmatched:
        keys = ", ".join(sorted(route_env_keys(source.get("applications"))))
        out.append(
            f"routers written into its compose route {', '.join(unmatched)}, and Coolify "
            f"routes its parts from env rows ({keys}) the plan does not read, which finalize "
            "blanks when they hold a custom host: the plan cannot tell whether one of those "
            f"hosts is among them. {tail}"
        )
    return out


def hidden_port_overrides(source: dict[str, Any]) -> list[int]:
    """Ports the proxy routes to that neither ports_exposes[0] nor the fqdn explain.

    Coolify (>= 4.3.15) strips an explicit ``:port`` out of every domain it saves
    into ``domain_port_overrides`` — in ``$hidden``, made visible by no controller —
    and routes each domain to its override, falling back to the FIRST exposed port.
    The GET therefore shows a portless fqdn, and the only place the routing
    survives is the generated proxy labels. A port the labels route to that is
    neither the fallback nor written in the fqdn is an override the target cannot
    get. Compose applications route per service and are not checked here.
    """
    if source.get("build_pack") == "dockercompose":
        return []
    # generateLabelsApplication (v4.5.0 docker.php:1229) routes a static site to 80
    # whatever ports_exposes says — switching an app to static never rewrites it.
    exposed = 80 if _settings(source).get("is_static") else _first_port(source.get("ports_exposes"))
    if exposed is None:
        return []
    labels = _label_text(source.get("custom_labels"))
    routed = {int(p) for p in _TRAEFIK_PORT.findall(labels)} | {
        int(p) for p in _CADDY_PORT.findall(labels)
    }
    explicit: set[int] = set()
    for url in str(source.get("fqdn") or "").split(","):
        try:
            if (port := urlsplit(url.strip()).port) is not None:
                explicit.add(port)
        except ValueError:
            continue
    return sorted(routed - {exposed} - explicit)


_COMPOSE_PORTS_UNCHECKED_WARNING = (
    "the parsed compose (docker_compose) could not be read — or Coolify (4.5.1+) "
    "replaced part of a domain's labels or ports with <locked> because a locked "
    "variable's value occurs there — so it is unknown whether a compose domain "
    "routes to an explicit port. Since 4.3.15 Coolify keeps such a "
    "port in a hidden column no API read returns: the target would route the domain to "
    "the service's first exposed port, and releasing the source's custom domains at "
    "finalize would erase the port on the source beyond what a rollback restores. Check "
    "the domains' ports in Coolify before migrating. From 4.7.11 changing a locked "
    "variable clears the parsed compose: redeploy the source, then plan again."
)


def compose_hidden_port_overrides(
    source: dict[str, Any], *, version: Version | None = None
) -> dict[str, list[int]] | None:
    """Per compose service: ports its domain routes to that a portless domain cannot.

    A ``docker_compose_domains`` save strips each domain's ``:port`` into the
    hidden ``domain_port_overrides`` — in the UI from 4.3.15 (Livewire
    Application/Domains.php v4.3.15:1995-2011), through the API from 4.3.18
    (normalizeDockerComposeDomainPorts, ApplicationsController v4.3.18:1459/3379,
    v4.4.0:6372, v4.5.0:6535-6551) — and the parser routes by that override,
    falling back for a portless domain to (``version``; unknown reads as newest):
    the application's first ``ports_exposes`` on 4.3.15 (parsers.php
    v4.3.15:1361), the service's first ``expose``/``ports`` entry of any protocol
    and then ``ports_exposes`` on 4.3.16-4.3.17 (v4.3.16:1361), the service's
    first tcp entry from 4.3.18 (v4.3.18:1357, v4.5.0:2158-2161, docker.php
    :883-906, :1015-1017). The GET shows only the portless domain. FINALIZE's
    release replaces the domain list, and ``DomainPortOverrides::normalize``
    drops overrides for domains that are gone (v4.5.0
    app/Support/DomainPortOverrides.php:27-75) — so neither the target nor a
    rollback's restore can bring the port back.

    The routing survives only in the generated labels of the parsed compose
    (``docker_compose``, visible with read:sensitive, v4.5.0:122-126). Coolify's
    own Traefik services are named ``http(s)-<n>-<uuid>[-<service>]``
    (docker.php :1019-1025), which keeps a port label the operator wrote into the
    compose — and which survives anyway — out of it.

    From 4.5.1 that GET replaces every locked value of 4+ characters, wherever
    it occurs, with ``<locked>`` (redactLockedValuesInGeneratedCompose,
    shared.php v4.5.1:5812-5868; ApplicationsController :156-159) — a locked
    PORT=3000 turns ``...port=3000`` into ``...port=<locked>``, which reads as
    no port at all. A domain'd service whose labels, expose or ports carry it
    therefore makes the answer unknown, never "nothing hidden". Elsewhere — an
    ``environment:`` list, another service — it is ordinary and ignored.

    Returns ``{}`` when nothing is hidden, and ``None`` when a compose app has
    domains but its parsed compose cannot be read, or not for those domains.
    """
    if source.get("build_pack") != "dockercompose":
        return {}
    domains_by_service = {
        name: domain
        for name, domain in compose_domains(source.get("docker_compose_domains")).items()
        if domain.strip()
    }
    if not domains_by_service:
        return {}
    services = _parsed_compose_services(source.get("docker_compose"))
    if services is None:
        return None
    if supports("locked_values_redacted_in_compose", version) and any(
        _routing_redacted(name, services) for name in domains_by_service
    ):
        return None
    uuid = re.escape(str(source.get("uuid") or ""))
    generated = re.compile(
        rf"traefik\.http\.services\.https?-\d+-{uuid}[^=]*\.loadbalancer\.server\.port=(\d+)"
    )
    out: dict[str, list[int]] = {}
    for name, domain in domains_by_service.items():
        body = services.get(name) or {}
        labels = _compose_label_text(body.get("labels"))
        routed = {int(p) for p in generated.findall(labels)} | {
            int(p) for p in _CADDY_PORT.findall(labels)
        }
        fallback = _compose_fallback_port(source, body, version=version)
        explicit: set[int] = set()
        for url in domain.split(","):
            try:
                if (port := urlsplit(url.strip()).port) is not None:
                    explicit.add(port)
            except ValueError:
                continue
        hidden = sorted(routed - explicit - ({fallback} if fallback is not None else set()))
        if hidden:
            out[name] = hidden
    return out


#: What Coolify writes in place of a locked value (shared.php v4.5.1:5850-5853).
_REDACTED = "<locked>"


def _routing_redacted(name: str, services: dict[str, dict[str, Any]]) -> bool:
    """Whether redaction touched what routes the domain'd service ``name``.

    Its labels, expose and ports — or its name itself, when it is missing and
    some service's name carries the marker.
    """
    body = services.get(name)
    if body is None:
        return any(_REDACTED in str(other) for other in services)
    entries = [*(body.get("expose") or []), *(body.get("ports") or [])]
    text = "\n".join([_compose_label_text(body.get("labels")), *map(str, entries)])
    return _REDACTED in text


def _compose_fallback_port(
    source: dict[str, Any], service: dict[str, Any], *, version: Version | None
) -> int | None:
    """Where the compose parser routes a portless domain on this release."""
    exposed = 80 if _settings(source).get("is_static") else _first_port(source.get("ports_exposes"))
    if not supports("compose_service_port_fallback", version):
        return exposed
    if not supports("compose_tcp_port_fallback", version):
        first = _first_compose_port(service, tcp_only=False)
        return first if first is not None else exposed
    return _first_compose_port(service)


def _compose_port_refusals(source: dict[str, Any], *, version: Version | None) -> list[str]:
    hidden = compose_hidden_port_overrides(source, version=version)
    if not hidden:
        return []
    detail = "; ".join(f"{name} -> {ports}" for name, ports in sorted(hidden.items()))
    return [
        f"compose service domains route to port(s) their domain does not name ({detail}). "
        "Since 4.3.15 Coolify keeps such a port in a hidden column no API read returns, "
        "so the target would route each domain to its service's first exposed port — and "
        "releasing the source's custom domains at finalize would erase the port on the "
        "source as well, beyond what a rollback restores. Make that port the service's "
        "first `expose:` entry in the compose (in git), redeploy the source, then migrate; "
        "or migrate it by hand."
    ]


def _parsed_compose_services(raw: object) -> dict[str, dict[str, Any]] | None:
    """``services:`` of the parsed compose, or None when it cannot be read."""
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw
    if "services" not in raw:
        try:
            text = base64.b64decode(raw, validate=True).decode("utf-8")
        except (binascii.Error, ValueError):
            return None
    try:
        return compose_mod.services(compose_mod.parse(text))
    except compose_mod.ComposeError:
        return None


def _compose_label_text(labels: object) -> str:
    if isinstance(labels, dict):
        return "\n".join(f"{k}={v}" for k, v in labels.items())
    if isinstance(labels, list):
        return "\n".join(str(item) for item in labels)
    return ""


def _first_compose_port(service: dict[str, Any], *, tcp_only: bool = True) -> int | None:
    """firstDockerComposeServicePort (docker.php v4.5.0:883-906): first tcp target.

    ``tcp_only=False`` is its 4.3.16-4.3.17 form, which took any protocol.
    """
    entries = list(service.get("expose") or []) + list(service.get("ports") or [])
    for entry in entries:
        if isinstance(entry, dict):
            if tcp_only and str(entry.get("protocol") or "tcp") != "tcp":
                continue
            port = str(entry.get("target") or "")
        else:
            text = str(entry)
            if tcp_only and "/" in text and text.rsplit("/", 1)[1] != "tcp":
                continue
            port = text.split("/", 1)[0].rsplit(":", 1)[-1]
        if port.isdigit() and 1 <= int(port) <= 65535:
            return int(port)
    return None


#: Flags convertDockerRunToCompose maps from v4.5.0 (bootstrap/helpers/constants.php
#: DOCKER_RUN_OPTION_MAPPING) that every earlier release silently ignored.
_NEWLY_MAPPED_FLAGS = frozenset(
    {"--add-host", "--pids-limit", "--read-only", "--runtime", "--tmpfs", "--interactive", "--tty"}
)
#: docker.php v4.5.0:1797 maps any `^-[dit]+$` token carrying i or t (-it, -dit, -td).
_NEWLY_MAPPED_SHORT = re.compile(r"-[dit]*[it][dit]*")
#: The only flags whose `=false` the old parser read as true (docker.php v4.5.0:1704).
_FALSE_NOW_HONOURED = frozenset({"--init", "--privileged", "--read-only"})


def newly_mapped_run_options(raw: object) -> list[str]:
    """The custom docker run flags whose meaning changed in Coolify 4.5.0."""
    if not isinstance(raw, str) or not raw.strip():
        return []
    try:
        tokens = shlex.split(raw)
    except ValueError:
        tokens = raw.split()
    found: set[str] = set()
    for token in tokens:
        flag, _, value = token.partition("=")
        if flag in _FALSE_NOW_HONOURED and value.lower() == "false":
            # `--init=false` and friends were read as TRUE before 4.5.
            found.add(token)
        elif flag in _NEWLY_MAPPED_FLAGS or _NEWLY_MAPPED_SHORT.fullmatch(token):
            found.add(flag)
    return sorted(found)


# ── Coolify 4.7: state only the UI and the deploy job write ──────────────────
#
# Both columns arrive with a v4.7.0 migration (absent at v4.6.0), are returned by
# GET /applications/{uuid} and are in no create or update array
# (ApplicationsController v4.7.0:1613, :3662; nothing in app/Http or routes names
# them). Their presence is the gate, as for the backup fields: no version check.

#: PHP trim()'s character set, which composeImageOverride compares with.
_PHP_TRIM = " \t\n\r\0\x0b"


def active_compose_image_overrides(source: dict[str, Any]) -> dict[str, tuple[str, str]]:
    """``{compose service: (from, to)}`` for each security update the source deploys. PURE.

    A security update of a dockercompose app (UpdateResourceImage v4.7.0:297-356)
    does not edit the compose in Git: it stores ``{service: {from, to}}`` in
    ``docker_compose_image_overrides`` (migration 2026_10_29_100000:133-136), and
    applicationParser deploys ``to`` while the compose still names ``from``
    (parsers.php v4.7.0:2305-2308). Mirrors Application::activeComposeImageOverrides
    (v4.7.0:2532-2565): well-formed string pairs only, against the image of the
    service in ``docker_compose_raw``, trimmed. That parser runs only from
    compose_parsing_version 3 (Application::parse, :2599) and not for a raw
    compose deployment (ApplicationDeploymentJob v4.7.0:940-942 takes the old
    parser), so an entry outliving either switch applies to nothing. A same-tag
    update is no override at all: a 6-hour start pin (ImageStartPin v4.7.0:9-18).
    """
    overrides = source.get("docker_compose_image_overrides")
    if source.get("build_pack") != "dockercompose" or not isinstance(overrides, dict):
        return {}
    if _count(source.get("compose_parsing_version")) < 3 or (
        _settings(source).get("is_raw_compose_deployment_enabled")
    ):
        return {}
    services = _parsed_compose_services(source.get("docker_compose_raw"))
    if services is None:
        return {}
    images = {str(name): body.get("image") for name, body in services.items()}
    active: dict[str, tuple[str, str]] = {}
    for name, override in overrides.items():
        if not isinstance(override, dict):
            continue
        old, new, image = override.get("from"), override.get("to"), images.get(str(name))
        if (
            isinstance(old, str)
            and isinstance(new, str)
            and isinstance(image, str)
            and image.strip(_PHP_TRIM) == old.strip(_PHP_TRIM)
        ):
            active[str(name)] = (old, new)
    return active


def compose_image_override_warning(source: dict[str, Any]) -> str | None:
    """The images a security update put on the source, which the target will not run.

    CREATE builds a git compose target without ``docker_compose_raw``, so it loads
    the compose from Git and runs ``from``. UpdateResourceImage never crosses a
    major version (v4.7.0:33-34), so this is drift, not a refusal: for a database
    service, an older minor on data a newer one wrote.
    """
    active = active_compose_image_overrides(source)
    if not active:
        return None
    detail = ", ".join(f"{name}: {old} -> {new}" for name, (old, new) in sorted(active.items()))
    return (
        f"Coolify security updates replaced the image of compose service(s) [{detail}] on "
        "the source. Coolify keeps such an update as an override beside the compose, used "
        "while the compose in Git still names the old image, and no API can set it: the "
        "target loads its compose from Git and runs the image the update replaced. Pin "
        "the new image in the compose in Git (the source's next deploy then drops the "
        "override as stale), or re-apply the security update on the target after START."
    )


#: isValidGitKnownHostsLine (bootstrap/helpers/applications.php v4.7.0:806-812):
#: `host[,host] key-type key`, no markers, hashed names or comments.
_KNOWN_HOSTS_HOST = r"(?:[A-Za-z0-9._:-]+|\[[A-Za-z0-9._:-]+\]:[0-9]{1,5})"
_KNOWN_HOSTS_LINE = re.compile(
    rf"{_KNOWN_HOSTS_HOST}(?:,{_KNOWN_HOSTS_HOST})* "
    r"(?:ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp(?:256|384|521)"
    r"|sk-ssh-ed25519@openssh\.com|sk-ecdsa-sha2-nistp256@openssh\.com) "
    r"[A-Za-z0-9+/]+={0,2}"
)
#: The hosts of GIT_PINNED_HOST_KEYS (v4.7.0:698-708, gitPinnedHosts :832-835):
#: checked strictly against Coolify's built-in keys on every server, so a target
#: never trusts them on first use. Deployments ignore a saved github or bitbucket
#: line altogether (gitKnownHostsLines :861-869).
_PINNED_GIT_HOSTS = frozenset(
    {
        "github.com",
        "ssh.github.com",
        "gitlab.com",
        "altssh.gitlab.com",
        "bitbucket.org",
        "altssh.bitbucket.org",
    }
)
#: PHP's `\s` without the /u flag.
_PHP_SPACE = re.compile(r"[ \t\n\x0b\x0c\r]+")
_PORTED_HOST = re.compile(r"\[(.+)\]:[0-9]+")


def _known_hosts_line_hosts(line: str) -> set[str]:
    """gitKnownHostsLineHosts (v4.7.0:819-825): names without brackets and ports."""
    return {
        (m.group(1) if (m := _PORTED_HOST.fullmatch(host)) else host).lower()
        for host in line.split(" ", 1)[0].split(",")
    }


def trusted_git_host_keys(raw: object) -> list[str]:
    """The saved known_hosts lines a self-hosted Git host was trusted with. PURE.

    gitKnownHostsLines (v4.7.0:861-869): each line trimmed and its whitespace
    collapsed, valid lines only, once each — less the lines of a pinned provider,
    which a target checks against Coolify's own keys instead.
    """
    if not isinstance(raw, str):
        return []
    lines: list[str] = []
    for part in raw.splitlines():
        line = _PHP_SPACE.sub(" ", part.strip(_PHP_TRIM))
        if (
            _KNOWN_HOSTS_LINE.fullmatch(line)
            and not _known_hosts_line_hosts(line) & _PINNED_GIT_HOSTS
            and line not in lines
        ):
            lines.append(line)
    return lines


def known_host_fingerprint(line: str) -> tuple[str, str, str]:
    """``(hosts, key type, SHA256:...)`` as gitKnownHostFingerprint (v4.7.0:895-905) shows it.

    The Coolify UI lists the same fingerprint, and ``ssh-keygen -lf`` prints it,
    so the operator can compare without the key itself. Like PHP's lenient
    base64_decode, this ignores missing padding and a dangling last character.
    """
    hosts, kind, key = line.split(" ")
    body = key.rstrip("=")
    if len(body) % 4 == 1:
        body = body[:-1]
    decoded = base64.b64decode(body + "=" * (-len(body) % 4))
    digest = base64.b64encode(hashlib.sha256(decoded).digest()).decode().rstrip("=")
    return hosts, kind, f"SHA256:{digest}"


def git_known_hosts_warning(source: dict[str, Any]) -> str | None:
    """The Git host keys the source pinned, which the target has to trust anew.

    ``git_ssh_known_hosts`` (migration 2026_10_30_120000, Application v4.7.0:60,
    :168, not in $hidden :290-304) holds the keys of self-hosted Git hosts that
    a deploy accepted on first use (ApplicationDeploymentJob v4.7.0:3827-3869) or
    an operator accepted by hand. Everything but a pinned provider is trusted on
    first use, seeded with these lines (gitSshSetupCommand v4.7.0:923-955). The
    target starts with none, so its first contact trusts whatever key the host
    presents. Host keys are public; only fingerprints go into the line anyway.
    """
    lines = trusted_git_host_keys(source.get("git_ssh_known_hosts"))
    if not lines:
        return None
    keys = "; ".join(" ".join(known_host_fingerprint(line)) for line in lines)
    compose = (
        " A compose application's compose load at CREATE runs on the target server "
        "itself, where an OpenSSH older than 7.6 cannot trust a new key at all: CREATE "
        "then fails before the source is stopped."
        if source.get("build_pack") == "dockercompose"
        else ""
    )
    return (
        f"the source has saved SSH host keys for its Git host(s) ({keys}). No API sets "
        "them, so the target starts without them and trusts whatever key the host "
        "presents on its first contact, then saves that one. After START, compare the "
        "keys in the target's Source > SSH host keys with these fingerprints: a "
        "different one means the host changed its key, or something else answered in "
        "its place." + compose
    )


# ── services and databases ───────────────────────────────────────────────────


#: The sub-application redirects that are not Coolify's default ('both'): one
#: of a www/non-www pair redirects to the other (RedirectTypes, column since
#: v4.5.0 migration 2026_07_29_100747, default 'both').
_SUB_APP_REDIRECTS = frozenset({"www", "non-www"})


def sub_application_redirects(source: dict[str, Any]) -> dict[str, str]:
    """``{sub-application name: redirect}`` for those not on the default. PURE."""
    return {
        str(app["name"]): str(app["redirect"])
        for app in source.get("applications") or []
        if isinstance(app, dict) and app.get("name") and app.get("redirect") in _SUB_APP_REDIRECTS
    }


def has_www_pair(urls: object) -> bool:
    """Whether a URL list holds both a www and a non-www host. PURE.

    UpdateServiceApplicationFromApi::hasWwwAndNonWwwDomains (v4.5.1:84-92): the
    sub-application PATCH refuses redirect www/non-www (422) without one.
    """
    if not isinstance(urls, str):
        return False
    hosts = [h for part in urls.split(",") if (h := normalise_host(part))]
    return any(h.startswith("www.") for h in hosts) and any(
        not h.startswith("www.") for h in hosts
    )


def service_warnings(source: dict[str, Any], *, version: Version | None = None) -> list[str]:
    """Service-level and per-sub-application settings the target will not share.

    Carried from 4.5.1, and then not reported: the default COOLIFY_* variables
    turned off (the follow-up PATCH, resources.finish_service_target) and a
    sub-application's www/non-www redirect (its own PATCH, once the target holds
    the www/non-www pair).
    """
    out: list[str] = []
    if source.get("include_coolify_default_variables") is False and not carries(
        "services.update", "include_coolify_default_variables", version
    ):
        out.append(_DEFAULT_VARIABLES_WARNING)
    if source.get("is_maintenance_enabled") is True:
        out.append(_MAINTENANCE_WARNING)
    tls = sorted(
        str(app.get("name"))
        for app in source.get("applications") or []
        if isinstance(app, dict)
        and (app.get("traefik_certificate_resolver") or app.get("is_permanent_redirect_enabled"))
    )
    if tls:
        out.append(
            f"sub-application(s) {tls} set a certificate resolver or permanent redirects, "
            "which can be set only per sub-application after create and are not "
            "migrated: the target uses its server's default resolver and temporary "
            "redirects until you re-apply them by hand."
        )
    redirects = sub_application_redirects(source)
    carried = carries("service-applications.update", "redirect", version)
    lost = sorted(
        f"{name} -> {redirect}"
        for name, redirect in redirects.items()
        if not carried or not has_www_pair(_sub_application_url(source, name))
    )
    if lost:
        out.append(
            f"sub-application(s) [{', '.join(lost)}] redirect between their www and non-www "
            "domains, which "
            + (
                "Coolify sets only together with both domains — and their URLs do not "
                "hold such a pair"
                if carried
                else "no Coolify API can set before 4.5.1"
            )
            + ". The target answers on both without redirecting (Coolify's default, "
            "'both') until you re-select the redirect by hand."
        )
    return out


def _sub_application_url(source: dict[str, Any], name: str) -> object:
    for app in source.get("applications") or []:
        if isinstance(app, dict) and app.get("name") == name:
            return app.get("url") or app.get("fqdn")
    return None


def service_storages_refusals(*, unread: bool, version: Version | None) -> list[str]:
    """A service whose storages Coolify 4.7.7 .. 4.7.9 cannot list. PURE.

    ``GET /services/{uuid}/storages`` answers 500 there for a service with any
    file storage (``service_storages_list_broken``; fixed in 4.7.10 by
    3e0c7724a). The plan then cannot see its bind mounts, and CREATE's read-back
    of the target's storages fails the same way, after the target exists. Only
    where the release is KNOWN to be one of those: anywhere else a failed read
    stays what it always was, an unknown the manifest falls back on.
    """
    if not unread or not supports("service_storages_list_broken", version, if_unknown=False):
        return []
    return [
        "Coolify 4.7.7 - 4.7.9 cannot list this service's storages (GET "
        "/services/{uuid}/storages answers 500 for a service with a file storage, "
        "fixed in 4.7.10), so neither the plan nor CREATE can see its bind mounts. "
        "Update Coolify to 4.7.10 or later, then plan again."
    ]


def service_refusals(source: dict[str, Any], *, version: Version | None) -> list[str]:
    """Sub-application URLs the target's ``urls`` update would reject, or must not see.

    Only what WILL fail. Every subtler collision — a trailing slash, http vs
    https from 4.4, a port-bearing URL against a portless one — either resolves
    through CREATE's own-conflict retry or surfaces there as a 409/422, which is
    before the stop.
    """
    parts = _service_url_parts(source)
    out: list[str] = []

    # Coolify's URL validator accepts user:password@host (domains.php
    # v4.5.0:41-49). Carried, it would ride the urls PATCH, Coolify's conflict
    # messages, our logs and the journal's restore body: refused before any of
    # those, naming only the sub-application (invariants 5 and 6).
    with_credentials = sorted({name for name, url in parts if _has_userinfo(url)})
    if with_credentials:
        out.append(
            f"sub-application(s) {with_credentials} carry a URL with credentials in it "
            "(user:password@host). It would be sent to Coolify for the target and "
            "repeated in its errors, and this tool never handles a credential it could "
            "log. Remove the credentials from the URL on the source (Coolify's basic "
            "auth does not live there), then migrate."
        )

    # applyServiceUrls rejects the WHOLE request when one URL is set on two
    # containers (ServicesController v4.1.2:73-76, v4.5.0:166-169) — before any
    # conflict check, so no retry helps. From 4.2.0 it compares the URLs with
    # scheme and host lowercased; 4.1.x compares the trimmed strings. A part
    # removed from the compose (4.7.0+) is never in that request: it shares a
    # URL with its renamed successor without anything to refuse.
    removed = removed_part_names(source)
    normalised = supports("service_urls_normalised", version)
    owners: dict[str, set[str]] = {}
    for name, url in parts:
        if name not in with_credentials and name not in removed:
            owners.setdefault(_duplicate_key(url, normalised=normalised), set()).add(name)
    for key, names in sorted(owners.items()):
        if len(names) > 1:
            out.append(
                f"sub-applications {sorted(names)} share the URL {key!r}. Coolify rejects "
                "the target's whole domain update when one URL is set on two containers, "
                "so none of this service's domains could be carried. Give each "
                "sub-application its own URL on the source, then migrate."
            )

    # 4.5.0-4.6.x: every urls PATCH (and sub-application PATCH) runs updateCompose
    # for each part it names, which writes `services.{name}.image` through a
    # dotted path (coolify_versions "service_url_patch_splits_dotted_names"). The
    # target's claim names every part holding a host that is not generated — a
    # custom one, or a server-bound one rewritten — so a dotted name there gets a
    # nested key in the target's compose, latent until START parses it after the
    # stop. FINALIZE's release would do the same to a kept source. A rename alone
    # is no way out there: the old part stays, unflagged before 4.7.0
    # (kinds.removed_from_compose), with its dotted name and its domain.
    if supports("service_url_patch_splits_dotted_names", version):
        dotted = sorted(
            {
                name
                for name, url in parts
                if "." in name and name not in removed and normalise_host(without_generated(url))
            }
        )
        if dotted:
            out.append(
                f"sub-application(s) {dotted} have a '.' in their compose service name. "
                "Coolify 4.5.0-4.6.x writes a nested key into the compose on every URL "
                "update, so the target would not start after the stop. Upgrade Coolify to "
                "4.7.0+, or rename the compose service without '.' and clear the domain "
                "of the old part (Coolify keeps it under the old name), then migrate."
            )
    return out


def removed_part_names(source: Mapping[str, Any]) -> frozenset[str]:
    """The names of a service GET's parts that left its compose (4.7.0+). PURE.

    Applications and databases alike (kinds.removed_from_compose). Empty before
    4.7.0, where no part carries the flag.
    """
    return frozenset(
        str(part["name"])
        for key in ("applications", "databases")
        for part in source.get(key) or []
        if removed_from_compose(part) and part.get("name")
    )


def removed_part_refusals(
    source: Mapping[str, Any],
    *,
    storages: Mapping[str, Any] | None,
    migrating: Collection[str],
    source_wildcard: str | None,
) -> list[str]:
    """Parts that left the compose but still hold what only a running part can. PURE.

    The target is built from the source's compose, so it has no such part
    (kinds.removed_from_compose). Two things cannot be left with nothing:

    * a CUSTOM host. Nothing on the target would hold it, FINALIZE would still
      have to release it on the source, and once no live resource holds a
      hostname Coolify (4.4+) deletes the managed DNS record of it — the hand-over
      is make-before-break or nothing (domains.py). A generated or server-bound
      host is simply not carried.
    * a volume the plan migrates (``migrating``: the manifest's source names) that
      no LIVE part also declares: copied, it would be mounted by nothing, so
      CREATE's pairing refuses it — but only after a target was made. /storages tags
      every row with its part's ``resource_uuid`` (ServicesController
      v4.7.0:2458-2470), which is the only way to tell whose it is.

    Each line names the part only. Before 4.7.0 nothing is flagged and this says
    nothing — such a part's URL still meets CREATE's missing-part refusal there.
    """
    removed = {
        str(part.get("uuid") or ""): str(part["name"])
        for key in ("applications", "databases")
        for part in source.get(key) or []
        if removed_from_compose(part) and part.get("name")
    }
    if not removed:
        return []
    out: list[str] = []
    hosting = sorted(
        str(app["name"])
        for app in source.get("applications") or []
        if removed_from_compose(app)
        and app.get("name")
        and any(
            custom_hosts(str(app.get(k) or ""), source_wildcard=source_wildcard)
            for k in ("url", "fqdn")
        )
    )
    if hosting:
        out.append(
            f"sub-application(s) {hosting} were removed from the service's compose "
            "(Coolify keeps the part, flagged is_removed_from_compose) but still hold a "
            "custom domain. The target runs only what the compose declares, so nothing "
            "there would hold that domain, and releasing it at FINALIZE could make "
            "Coolify delete its managed DNS record. Clear the part's domain or delete "
            "the part in Coolify, then plan again."
        )
    rows = [
        s
        for s in (storages or {}).get("persistent_storages") or []
        if isinstance(s, dict) and s.get("name")
    ]
    live = {str(s["name"]) for s in rows if str(s.get("resource_uuid") or "") not in removed}
    holding = sorted(
        {
            removed[owner]
            for s in rows
            if (owner := str(s.get("resource_uuid") or "")) in removed
            and str(s["name"]) in migrating
            and str(s["name"]) not in live
        }
    )
    if holding:
        out.append(
            f"service part(s) {holding} were removed from the service's compose (Coolify "
            "keeps the part, flagged is_removed_from_compose) but a volume of theirs "
            "holds data. The target runs only what the compose declares, so no part "
            "there would mount it. Delete the part in Coolify (or put it back into the "
            "compose while its data is still needed), then plan again."
        )
    return out


def service_compose_refusals(raw: str | None) -> list[str]:
    """A service whose compose the GET did not return. PURE.

    Both service kinds' targets run the source's own compose: a compose service is
    created from it, a template one is created from its template and then given
    it (resources.carry_source_compose). Without it there is nothing to build the
    target from — refused here rather than after a target was made.
    """
    if raw:
        return []
    return [
        "Coolify returned no docker_compose_raw for this service, and its target is "
        "built from exactly that. This usually means the API token lacks "
        "read:sensitive (Coolify then omits it with no error); re-check the token, "
        "then plan again."
    ]


def leftover_template_parts(target: Mapping[str, Any], compose_raw: str) -> list[str]:
    """Parts of a template target that the source's compose lacks and nothing flags. PURE.

    The target is created from the instance's CURRENT template, then given the
    source's compose (resources.carry_source_compose). The re-parse keeps every
    part it does not name; from 4.7.0 it flags them (kinds.removed_from_compose)
    and the service status ignores them. Before 4.7.0 they stay unflagged, get no
    container, and the status job marks them exited (GetContainersStatus
    v4.6.0:357-397), so the started target reads degraded (ContainerStatusAggregator
    v4.6.0:269-271) and the scheduler skips its scheduled tasks
    (ScheduledJobManager v4.6.0:677-678). Empty when the compose does not parse:
    the PATCH accepted it, so the re-parse did, and a guess here would be noise.
    """
    try:
        declared = set(compose_mod.services(compose_mod.parse(compose_raw)))
    except compose_mod.ComposeError:
        return []
    return sorted(
        str(part["name"])
        for key in ("applications", "databases")
        for part in target.get(key) or []
        if isinstance(part, dict)
        and part.get("name")
        and str(part["name"]) not in declared
        and not removed_from_compose(part)
    )


def leftover_template_envs(
    target_envs: list[dict[str, Any]], source_envs: list[dict[str, Any]]
) -> list[tuple[str, str]]:
    """``(key, uuid)`` of a template target's env rows whose key the source has no row for. PURE.

    The ``type`` create parses the instance's CURRENT template and writes a row
    for every variable it declares. Nothing removes one later: the re-parse of
    the source's compose deletes only keys starting with ``$`` or ending with
    ``}`` (serviceParser, parsers.php v4.1.2:1533-1536, v4.7.0:2466-2475), and
    the bulk upsert copy_envs sends is an updateOrCreate per key
    (create_bulk_envs, ServicesController v4.7.0:1730). Yet saveComposeConfigs
    writes EVERY row into the service's .env (Service.php v4.1.2:1582-1593,
    v4.6.0:1673-1691, v4.7.0:1676-1694), and the parser gives every compose
    service ``env_file: .env`` (parsers.php v4.1.2:2696-2702, v4.6.0:3611-3617,
    v4.7.0:3664-3670). So a row only the template has reaches every container:
    v4.7.0's litellm added ``LITELLM_SALT_KEY=${SERVICE_PASSWORD_SALTKEY}``
    (templates/compose/litellm.yaml v4.7.0:21, absent at v4.6.0), and a source
    that never had one would get a fresh salt key, under which the credentials
    it stored encrypted no longer decrypt.

    The target now parses the source's compose, and the source has a row for
    everything that compose generates, so a key the source lacks is a template
    leftover. Compared by key, like the upsert. A source row copy_envs leaves to
    the target (a URL row naming the source) still names its key, and stays.
    """
    keys = {str(row.get("key")) for row in source_envs if row.get("key")}
    return sorted(
        (str(row["key"]), str(row.get("uuid") or ""))
        for row in target_envs
        if row.get("key") and str(row["key"]) not in keys
    )


def _service_url_parts(source: dict[str, Any]) -> list[tuple[str, str]]:
    """``(sub-application name, url)`` for every URL a sub-application routes. PURE.

    ``url`` before ``fqdn``, like the carry (resources.service_app_urls): from
    4.3.15 only ``url`` keeps a domain's port.
    """
    out: list[tuple[str, str]] = []
    for app in source.get("applications") or []:
        if not isinstance(app, dict) or not app.get("name"):
            continue
        raw = app.get("url") or app.get("fqdn")
        if not isinstance(raw, str):
            continue
        out.extend((str(app["name"]), p.strip()) for p in raw.split(",") if p.strip())
    return out


def _has_userinfo(url: str) -> bool:
    try:
        return "@" in urlsplit(url if "://" in url else f"https://{url}").netloc
    except ValueError:
        return "@" in url


def _duplicate_key(url: str, *, normalised: bool) -> str:
    """The form Coolify compares for duplicates. PURE.

    normalizeApplicationDomainUrl (ValidationPatterns v4.5.0:677-727) lowercases
    the scheme and host and keeps port, path, query and fragment as written.
    """
    if not normalised:
        return url
    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    if not parts.scheme or not parts.netloc:
        return url
    key = f"{parts.scheme.lower()}://{parts.netloc.lower()}{parts.path}"
    if parts.query:
        key += f"?{parts.query}"
    if parts.fragment:
        key += f"#{parts.fragment}"
    return key


def database_settings_patch(
    source: dict[str, Any], *, version: Version | None, target_log_drain: bool
) -> dict[str, Any]:
    """The follow-up PATCH that gives a created database its source's settings. PURE.

    No create array takes either field; the update does from 4.5.1
    (coolify_versions ``databases.update``). Only what differs from the target's
    defaults: default COOLIFY_* variables OFF, and the log drain ON — the latter
    only where the target server has a log drain, or Coolify refuses it
    (DatabasesController v4.5.1:720-725). Empty: nothing to send.
    """
    body: dict[str, Any] = {}
    if source.get("include_coolify_default_variables") is False and carries(
        "databases.update", "include_coolify_default_variables", version
    ):
        body["include_coolify_default_variables"] = False
    if (
        source.get("is_log_drain_enabled") is True
        and target_log_drain
        and carries("databases.update", "is_log_drain_enabled", version)
    ):
        body["is_log_drain_enabled"] = True
    return body


def database_warnings(
    source: dict[str, Any],
    *,
    engine: DatabaseEngine | None = None,
    tls_carried: bool = False,
    version: Version | None = None,
    target_log_drain: bool = False,
) -> list[str]:
    """Database settings the target will not share. Silent on a stock database.

    What :func:`database_settings_patch` carries for ``version`` (4.5.1+) is not
    reported; ``target_log_drain`` says whether the target server has a log drain.
    """
    out: list[str] = []
    carried = database_settings_patch(
        source, version=version, target_log_drain=target_log_drain
    )
    if (
        source.get("include_coolify_default_variables") is False
        and "include_coolify_default_variables" not in carried
    ):
        out.append(_DEFAULT_VARIABLES_WARNING)
    if source.get("is_log_drain_enabled") is True and "is_log_drain_enabled" not in carried:
        out.append(
            "the source ships this database's logs to its server's log drain"
            + (
                ", but the target server has no log drain on, so Coolify refuses to turn "
                "it on for the target. Enable a log drain on the target server, then turn "
                "it on for the database by hand."
                if carries("databases.update", "is_log_drain_enabled", version)
                else " (is_log_drain_enabled), which no Coolify API can set before 4.5.1. "
                "The target ships no logs until you turn it on by hand — on a target "
                "server that has a log drain."
            )
        )
    if lost := database_tls_lost_warning(source, engine=engine, carried=tls_carried):
        out.append(lost)
    if identity := database_tls_identity_warning(source, engine=engine):
        out.append(identity)
    if supports("requirepass_directive_only", version):
        out.extend(_commented_requirepass_warnings(source))
    return out


def _commented_requirepass_warnings(source: dict[str, Any]) -> list[str]:
    """A custom Redis/KeyDB config that mentions ``requirepass`` but does not set it.

    Up to 4.7.10 the word alone made Coolify leave its own --requirepass out, so
    such a server runs without a password until its next start on 4.7.11+. The
    config itself is never quoted.
    """
    configs = (source.get("redis_conf"), source.get("keydb_conf"))
    if not any(
        isinstance(conf, str) and "requirepass" in conf and not _REQUIREPASS_DIRECTIVE.search(conf)
        for conf in configs
    ):
        return []
    return [
        "the custom configuration mentions requirepass without setting it (a comment). Up "
        "to Coolify 4.7.10 such a server ran WITHOUT a password; from 4.7.11 every start "
        "enforces the stored one, so clients that connect without a password will fail on "
        "the target — and on the source at its own next start. Give the clients the "
        "password first."
    ]


def database_image_refusals(image: str | None, *, version: Version | None) -> list[str]:
    """An image reference a 4.7.11+ database create refuses (DockerImageFormat).

    Older releases took any string, so a stored one can fail — most likely a tag
    AND a digest together. Never rewritten: a different reference can be a
    different server version on the copied data.
    """
    if not image or not supports("database_image_validated", version):
        return []
    name, tag = image, ""
    if digest := _DOCKER_IMAGE_DIGEST.fullmatch(image):
        name = digest[1]
    else:
        colon = image.find(":", image.rfind("/") + 1)
        if colon != -1:
            name, tag = image[:colon], image[colon + 1 :]
    if (
        len(image) <= _DOCKER_IMAGE_MAX
        and not _DOCKER_IMAGE_BAD_DIGEST.search(image)
        and _DOCKER_IMAGE_NAME.fullmatch(name)
        and (not tag.strip() or _DOCKER_IMAGE_TAG.fullmatch(tag))
    ):
        return []
    return [
        f"the image {image[:120]!r} is not a reference Coolify >= 4.7.11 accepts on create: "
        "it takes name:tag or name@sha256:digest, not both, in lowercase and without "
        "variables. The target would be rejected outright. Set the same image in one of "
        "those forms on the source and restart it, then plan again."
    ]


def unsupported_engine_refusal(source: dict[str, Any]) -> str:
    """For a database whose engine this tool cannot recreate (e.g. SQLite, 4.4+)."""
    kind = source.get("type") or source.get("database_type") or source.get("image") or "unknown"
    return (
        f"database engine {kind!r} is not supported. SQLite (Coolify >= 4.4) keeps its "
        "data in a volume applications mount directly, and this tool cannot recreate "
        "that pairing through the API. Migrate it by hand."
    )


# ── database TLS ─────────────────────────────────────────────────────────────
#
# Standalone database TLS is two columns, readable in every GET since
# v4.0.0-beta.399 (fillable, not $hidden, no cast — StandalonePostgresql
# v4.5.0:49-50,71-91) and settable through NO create or update $allowedFields and
# no dedicated route at any tag v4.1.2-v4.5.1. The only API path that carries them
# is POST /databases/{uuid}/clone (v4.3.0+, routes/api.php:340), a whole-row
# server-side copy this tool does not create through. Every create helper only
# fill()s validated request fields (bootstrap/helpers/databases.php v4.5.0:83-95),
# so a target always gets the column default — false for every engine since
# beta.400 (migration 2025_03_26_104103). The reverse flip (source off, target on)
# therefore cannot happen.
#
# Read here from enable_ssl / ssl_mode / the engine ONLY — never from file
# storages: on a TLS source those carry server.key, and the storages GET returns
# its content to a read:sensitive token (DatabasesController v4.5.0:138-145).
# The plan is written by runner.save_plan without the journal's secret guard, so
# how these lines are built is the only thing keeping a secret out of them.

#: The TLS columns. Kept out of api/fields.py on purpose (no array accepts them);
#: test_database_tls_is_still_unsettable fails the day a release does.
DATABASE_TLS_FIELDS: frozenset[str] = frozenset({"enable_ssl", "ssl_mode"})

#: Only these engines have an ssl_mode column (migration 2025_01_27_102616).
_SSL_MODE_ENGINES = frozenset(
    {DatabaseEngine.POSTGRESQL, DatabaseEngine.MYSQL, DatabaseEngine.MONGODB}
)
_SSL_MODE_SHAPE = re.compile(r"[A-Za-z_-]{1,32}")


def _tls_on(value: object) -> bool:
    """No model casts enable_ssl, so accept what PDO may hand back. Absent is off."""
    return value is True or value in (1, "1", "t", "true")


def _ssl_mode(source: dict[str, Any], engine: DatabaseEngine | None) -> str | None:
    mode = source.get("ssl_mode") if engine in _SSL_MODE_ENGINES else None
    return mode if isinstance(mode, str) and _SSL_MODE_SHAPE.fullmatch(mode) else None


#: What a client of the source sees once the target serves plaintext. Evidence
#: per engine at v4.5.0: StartMysql:189-197 / StartMariadb:186-193
#: (--require-secure-transport=1), StartMongodb:205-241 (--tlsMode),
#: StartRedis:313 / StartKeydb:309 (--tls-port 6380), StartDragonfly:204-213
#: (--tls on the main port, no plaintext — FlushDatabase:18-19 agrees),
#: StartPostgresql:192-198 (ssl=on only; the mode is enforced client-side).
_TLS_LOST_CONSEQUENCE: dict[DatabaseEngine, str] = {
    DatabaseEngine.POSTGRESQL: (
        "Clients connecting with sslmode=require, verify-ca or verify-full — Coolify's "
        "own connection URL carries the mode — fail against it; prefer/allow fall back "
        "to plaintext unnoticed. If pg_hba.conf in the data directory uses hostssl "
        "rules, the target refuses EVERY TCP client while its health check still passes."
    ),
    DatabaseEngine.MYSQL: (
        "The source refuses plaintext (require_secure_transport); the target accepts "
        "it, and clients with ssl-mode=VERIFY_CA/VERIFY_IDENTITY fail."
    ),
    DatabaseEngine.MARIADB: (
        "The source refuses plaintext (require_secure_transport); the target accepts "
        "it, and clients that require TLS fail."
    ),
    DatabaseEngine.MONGODB: (
        "Clients with tls=true — Coolify's own connection URL carries it — fail to "
        "connect. Coolify switched TLS on by migration for every MongoDB that existed "
        "at v4.0.0-beta.399 or was created before beta.400, so it may be on here "
        "without anyone having chosen it."
    ),
    DatabaseEngine.REDIS: (
        "The source serves TLS on port 6380 next to 6379; rediss://…:6380 clients get "
        "connection refused."
    ),
    DatabaseEngine.KEYDB: (
        "The source serves TLS on port 6380 next to 6379; rediss://…:6380 clients get "
        "connection refused."
    ),
    DatabaseEngine.DRAGONFLY: (
        "The source serves TLS on its main port 6379 (no plaintext); the target serves "
        "plaintext there, so rediss:// clients fail and plaintext clients now connect."
    ),
}


def database_tls_lost_warning(
    source: dict[str, Any], *, engine: DatabaseEngine | None, carried: bool
) -> str | None:
    """The source serves TLS and the target will not. None when TLS is carried.

    A WARNING, not a refusal: the database deploys and runs fine without TLS, and
    whether its clients need TLS is the operator's call about their stack. The
    target is never public either way (create_database forces is_public=False).
    """
    if carried or not _tls_on(source.get("enable_ssl")):
        return None
    mode = _ssl_mode(source, engine)
    consequence = (engine is not None and _TLS_LOST_CONSEQUENCE.get(engine)) or (
        "Clients that require TLS fail to connect."
    )
    return (
        f"TLS is on for this database{f' (ssl_mode={mode!r})' if mode else ''}, but no "
        "create or update field and no dedicated route carries enable_ssl/ssl_mode "
        "(Coolify 4.1.2-4.5.1), so the target starts WITHOUT TLS. "
        f"{consequence} "
        # HasDatabaseStatusInfo::instantSaveSSL (v4.5.0:105-118) only saves the
        # column, and StartPostgresql & co. apply it at the next start — so a
        # toggle on the stopped target before START costs no outage at all.
        "The target is created stopped before the source is quiesced. Toggle SSL on "
        f"it in the UI as soon as it appears{f' (same mode, {mode!r})' if mode else ''} "
        "so its first start already serves TLS; otherwise toggle it and restart it "
        "right after cutover."
    )


def database_tls_identity_warning(
    source: dict[str, Any], *, engine: DatabaseEngine | None
) -> str | None:
    """The target's certificate identity differs, however TLS gets there.

    Kept apart from the lost warning on purpose: carrying TLS (by hand today, by
    a clone-based create some day) must not silence this. StartPostgresql
    v4.5.0:47-87 takes the CA of the DESTINATION server (Server::ensureCaCertificate)
    and issues CN = the database uuid, SAN = DNS:<uuid> + IP:<that server's IP>
    (SslHelper v4.5.0:53,76,162); each server's CA lives at
    /data/coolify/ssl/coolify-ca.crt on that server (SslHelper v4.5.0:243-256).
    """
    if not _tls_on(source.get("enable_ssl")):
        return None
    mode = _ssl_mode(source, engine)
    client_certs = (
        " The source also demands client certificates (ssl_mode='verify-full'): "
        "clients must present ones signed by the target server's CA instead."
        if engine is DatabaseEngine.MONGODB and mode == "verify-full"
        else ""
    )
    return (
        "once TLS is on for the target, its certificate is issued by the TARGET "
        "server's CA (/data/coolify/ssl/coolify-ca.crt on that server) for the "
        "target's new uuid and IP — not by the source server's. Clients that verify "
        "the server (verify-ca/verify-full, ssl-ca, tlsCAFile) or pin the source "
        "server's CA must be given the target's." + client_certs
    )


#: Directives in a carried engine config that switch TLS on by themselves. Fixed
#: labels, so a refusal names WHICH directive without echoing the config (whose
#: other lines may hold a password). Anchored to non-comment lines, and the
#: explicit-off forms (tls-port 0, require_secure_transport=OFF, mode: disabled)
#: do not count — those cannot fail the target. Each pattern follows its engine's
#: own grammar, not the canonical spelling: postgresql.conf makes the ``=``
#: optional and takes any unambiguous boolean prefix (``t``, ``ye``; never the
#: ambiguous ``o``), Redis lowercases directive names, my.cnf accepts a
#: ``loose-`` prefix, and mongod.conf is YAML, so flow style is valid.
_Directives = tuple[tuple[str, re.Pattern[str]], ...]

_POSTGRES_TLS: _Directives = (
    (
        "ssl",
        re.compile(
            r"^\s*ssl(?:\s*=\s*|\s+)'?(on|t|tr|tru|true|y|ye|yes|1)'?\s*(#|$)", re.M | re.I
        ),
    ),
)
#: MySQL and MariaDB read the same my.cnf options.
_MY_CNF_TLS: _Directives = (
    ("ssl-cert", re.compile(r"^\s*(?:loose[-_])?ssl[-_]cert\s*=", re.M | re.I)),
    ("ssl-key", re.compile(r"^\s*(?:loose[-_])?ssl[-_]key\s*=", re.M | re.I)),
    ("ssl-ca", re.compile(r"^\s*(?:loose[-_])?ssl[-_]ca\s*=", re.M | re.I)),
    (
        "require_secure_transport",
        re.compile(
            r"^\s*(?:loose[-_])?require[-_]secure[-_]transport\s*(=\s*(on|1|true)\b|$)",
            re.M | re.I,
        ),
    ),
)
#: Redis and its fork KeyDB share the keys.
_REDIS_CONF_TLS: _Directives = (
    ("tls-port", re.compile(r"^\s*tls-port\s+['\"]?[1-9]", re.M | re.I)),
    ("tls-cert-file", re.compile(r"^\s*tls-cert-file\s", re.M | re.I)),
    ("tls-key-file", re.compile(r"^\s*tls-key-file\s", re.M | re.I)),
)
#: mongod.conf YAML; the ssl/PEMKeyFile spellings are mongod's pre-4.2 aliases.
_MONGO_CONF_TLS: _Directives = (
    (
        "net.tls.mode",
        re.compile(r"^[^#\n]*\bmode\s*:\s*['\"]?(require|prefer|allow)(TLS|SSL)\b", re.M),
    ),
    ("certificateKeyFile", re.compile(r"^[^#\n]*\b(certificateKeyFile|PEMKeyFile)\s*:", re.M)),
)

#: Engine -> (the carried config field, its TLS directives). Dragonfly has no
#: config field and ClickHouse no TLS at all (supportsSsl() is false).
_TLS_CONFIG_DIRECTIVES: dict[DatabaseEngine, tuple[str, _Directives]] = {
    DatabaseEngine.POSTGRESQL: ("postgres_conf", _POSTGRES_TLS),
    DatabaseEngine.MYSQL: ("mysql_conf", _MY_CNF_TLS),
    DatabaseEngine.MARIADB: ("mariadb_conf", _MY_CNF_TLS),
    DatabaseEngine.MONGODB: ("mongo_conf", _MONGO_CONF_TLS),
    DatabaseEngine.REDIS: ("redis_conf", _REDIS_CONF_TLS),
    DatabaseEngine.KEYDB: ("keydb_conf", _REDIS_CONF_TLS),
}


def database_tls_config_refusals(
    source: dict[str, Any], *, engine: DatabaseEngine | None
) -> list[str]:
    """A TLS source whose carried engine config turns TLS on by itself.

    The *_conf fields are carried verbatim, but the certificate mounts that
    Coolify's SSL setting adds are not (and the setting itself never arrives), so
    the target points its engine at certificate files that do not exist there: it
    fails to start — or refuses every client — after the source is stopped. That
    is not a judgement, so it refuses. Silent unless the source has TLS on: a
    config that enables TLS against files in its own data volume works on the
    target, because the volume is copied.
    """
    if engine is None or not _tls_on(source.get("enable_ssl")):
        return []
    spec = _TLS_CONFIG_DIRECTIVES.get(engine)
    if spec is None:
        return []
    field, directives = spec
    config = source.get(field)
    if not isinstance(config, str) or not config.strip():
        return []
    found = [label for label, pattern in directives if pattern.search(config)]
    if not found:
        return []
    return [
        f"TLS is on for this database and its custom configuration turns TLS on by "
        f"itself ({field} sets {', '.join(found)}). The target gets that configuration "
        "verbatim but neither the SSL setting nor the source's certificate files, so "
        "after the source is stopped it would fail to start or refuse every client. "
        "Remove the TLS lines from the source's custom configuration — Coolify's SSL "
        "setting applies TLS on its own — then migrate; or migrate this database by hand."
    ]


# ── compose ──────────────────────────────────────────────────────────────────


def git_compose_shared_reference_refusals(
    raw: str | None, *, version: Version | None
) -> list[str]:
    """Shared-variable references a git compose app's target can never load (4.7.11+).

    LoadComposeFile fills the target's compose from the queue, where nobody is
    logged in, and Coolify then refuses every reference the application does not
    hold yet; a new target holds none (``compose_shared_reference_needs_user``).
    The source keeps deploying, so nothing there shows it. Only for git compose
    applications: a service's compose is written by the token's own user.

    Searched like EnvironmentVariable::composeReferenceText (v4.7.13:919-951): the
    raw text, then every decoded key and value, so an escape cannot hide one.
    """
    if not raw or not supports("compose_shared_reference_needs_user", version):
        return []
    texts = [raw]
    with contextlib.suppress(compose_mod.ComposeError):  # then the raw text alone, as upstream
        texts.extend(_strings_in(compose_mod.parse(raw)))
    names = sorted({f"{m[1]}.{m[2]}" for text in texts for m in _SHARED_REFERENCE.finditer(text)})
    if not names:
        return []
    return [
        f"the compose file refers to shared variable(s) {', '.join(names)} directly. Coolify "
        ">= 4.7.11 loads such a reference only for a logged-in user, and a target created "
        "through the API gets its compose from a background job, so it would never load. "
        "Move each reference into an environment variable of the application (for example "
        "API_URL={{team.API_URL}}), use ${API_URL} in the compose file, push and redeploy "
        "the source, then plan again."
    ]


def _strings_in(node: object, _seen: set[int] | None = None) -> list[str]:
    """Every string key and value of a decoded YAML document, each alias once."""
    seen = set() if _seen is None else _seen
    if isinstance(node, str):
        return [node]
    if not isinstance(node, dict | list) or id(node) in seen:
        return []
    seen.add(id(node))
    children = [*node.keys(), *node.values()] if isinstance(node, dict) else node
    return [text for child in children for text in _strings_in(child, seen)]


def compose_refusals(raw: str | None, *, version: Version | None) -> list[str]:
    """Compose shapes a 4.4+/4.5+ target cannot reproduce or will not accept."""
    if not raw:
        return []
    try:
        doc = compose_mod.parse(raw)
    except compose_mod.ComposeError:
        # The planner already logs an unparseable compose; refusing here would
        # duplicate a diagnosis that is not this module's to make.
        return []

    out: list[str] = []
    volumes = doc.get("volumes")
    if supports("compose_volumes_as_written", version) and isinstance(volumes, dict):
        for key in sorted(volumes, key=str):
            decl = volumes[key]
            if not isinstance(decl, dict):
                continue
            if _is_external(decl):
                # parsers.php::composeExternalVolumeDockerName (v4.5.0:614).
                external = decl["external"]
                name = (
                    decl.get("name")
                    or (external.get("name") if isinstance(external, dict) else None)
                    or key
                )
                out.append(
                    f"compose volume {key!r} is external. Coolify >= 4.4 uses it under "
                    f"its literal name {name!r} instead of a per-resource volume and "
                    "records no storage for it, so there is nothing on the target to "
                    "pair it with — and it may be shared with other stacks there. "
                    "Migrate it by hand."
                )
            elif decl.get("driver_opts") or decl.get("driver") not in (None, "", "local"):
                out.append(
                    f"compose volume {key!r} sets driver/driver_opts. From Coolify 4.4 "
                    "they are applied, so the bytes live where the driver puts them (a "
                    "bind device or a network share), not in the volume's own directory: "
                    "the copy would move nothing and verification would compare two "
                    "empty directories and pass. Migrate it by hand."
                )

    if supports("compose_scale_check", version):
        for name, service in sorted(compose_mod.services(doc).items()):
            deploy = service.get("deploy")
            for label, value in (
                ("scale", service.get("scale")),
                ("deploy.replicas", deploy.get("replicas") if isinstance(deploy, dict) else None),
            ):
                if _int_above_one(value):
                    out.append(
                        f"compose service {name!r} sets {label} to {value}. Coolify >= 4.5 "
                        "refuses that while parsing — after the target row is saved, "
                        "leaving a half-created resource. Remove it on the source first."
                    )
    return out


def _is_external(decl: dict[str, Any]) -> bool:
    """bootstrap/helpers/parsers.php::isComposeExternalVolume (v4.5.0:456)."""
    if "external" not in decl:
        return False
    external = decl["external"]
    if isinstance(external, dict):
        return True
    return external is True or str(external).strip().lower() in ("1", "true", "on", "yes")


def _int_above_one(value: object) -> bool:
    try:
        return int(str(value)) > 1
    except ValueError:
        return False


def compose_redump_warning(*, version: Version | None) -> list[str]:
    """Only true before 4.4: from then on the compose is stored verbatim."""
    if supports("compose_stored_verbatim", version):
        return []
    return [
        "Coolify re-dumps compose through Yaml::dump(Yaml::parse(...)); "
        "comments and formatting will be lost on the target"
    ]


# ── storages ─────────────────────────────────────────────────────────────────


def storage_refusals(storages: dict[str, Any] | None, *, version: Version | None) -> list[str]:
    """Persistent storages this Coolify can no longer create through its API.

    Only for resources whose storages are POSTed (plain applications) — compose
    and database volumes are materialised by Coolify itself. Refuses exactly
    where the registry's ``host_path`` row is closed (v4.3.22 on, and an
    unknown release): the field CREATE would have to drop. From 4.7.11 also a
    mount path the create's new rule rejects (``volume_mount_path_validated``).
    """
    if not storages:
        return []
    refuses_host_path = not carries("storages", "host_path", version)
    checks_mount_path = supports("volume_mount_path_validated", version)
    out: list[str] = []
    for entry in storages.get("persistent_storages") or []:
        if not isinstance(entry, dict):
            continue
        mount_path = entry.get("mount_path")
        if checks_mount_path and isinstance(mount_path, str) and not _is_volume_path(mount_path):
            out.append(
                f"persistent storage {entry.get('name')!r} is mounted at {mount_path[:120]!r}. "
                "Coolify >= 4.7.11 creates a volume only at an absolute path of letters, "
                "digits and . _ - / ~ @ +, without '..' and at most "
                f"{_VOLUME_MOUNT_PATH_MAX} characters, so the target would be rejected "
                "outright. Mount it at a plain path on the source, then migrate."
            )
        host_path = entry.get("host_path")
        if refuses_host_path and isinstance(host_path, str) and host_path.strip():
            out.append(
                f"persistent storage {entry.get('name')!r} at {entry.get('mount_path')!r} "
                f"binds host path {host_path!r}. Coolify >= 4.3.22 can no longer create a "
                "host-path storage through its API, and recreating it as a plain volume "
                "would mount an empty volume over the mirrored data. Turn it into a "
                "directory file mount on the source, or create it on the target by hand."
            )
    return out


def _is_volume_path(path: str) -> bool:
    """volumeMountPathRules, on the value as TrimStrings hands it over."""
    path = path.strip()
    return (
        len(path) <= _VOLUME_MOUNT_PATH_MAX
        and _VOLUME_MOUNT_PATH.fullmatch(path) is not None
        and ".." not in path.split("/")
    )


# ── environment variables ────────────────────────────────────────────────────

#: The magic-variable commands whose value generateEnvValue() GENERATES — upstream's
#: own list from v4.5.1 (EnvironmentVariable::GENERATED_MAGIC_VARIABLE_COMMANDS,
#: :68-74), and the same switch at every release in range (shared.php
#: v4.1.2:1427-1496, v4.5.0:2076-2145). Matched as SERVICE_<COMMAND>, the
#: <COMMAND> whole or followed by `_` — PASSWORD covers PASSWORD_64, HEX covers
#: HEX_32/64/128, BASE64 its _32/_64/_128 — so SERVICE_USERNAME_X is not one.
GENERATED_MAGIC_COMMANDS: tuple[str, ...] = (
    "PASSWORD",
    "PASSWORDWITHSYMBOLS",
    "BASE64",
    "REALBASE64",
    "HEX",
    "USER",
    "LOWERCASEUSER",
    "SUPABASEANON",
    "SUPABASESERVICE",
)
_GENERATED_SERVICE_SECRET = re.compile(rf"^SERVICE_({'|'.join(GENERATED_MAGIC_COMMANDS)})(_|$)")
_CREDENTIAL_KEY = re.compile(r"PASSWORD|PASSWD|SECRET|TOKEN|PRIVATE", re.IGNORECASE)


def is_generated_magic(key: str) -> bool:
    """Whether Coolify generates this SERVICE_* key's value itself. PURE."""
    return bool(_GENERATED_SERVICE_SECRET.match(key))


def target_regenerates(
    key: str, *, collection: str, engine: DatabaseEngine | None, compose_app: bool = False
) -> bool:
    """A locked key the target will hold a DIFFERENT value for, not merely lack.

    A new service generates its own generated magic variables — SERVICE_PASSWORD_*,
    SERVICE_USER_*, SERVICE_HEX_*, SERVICE_SUPABASEANON_* … (:data:`GENERATED_MAGIC_COMMANDS`;
    until it mirrored upstream's list only four commands were known here, so a
    locked SERVICE_HEX_32_X was merely "created without" while the target
    generated a different one) — and the bulk upsert that would overwrite them
    skips a value it cannot read. So does
    a dockercompose APPLICATION: applicationParser firstOrCreates the same magic
    rows (v4.1.2 parsers.php:630, v4.3.10:668, v4.5.0:1436-1444). A Redis takes
    its server password from REDIS_PASSWORD and gets a random one. NOT
    KeyDB/Dragonfly: their create makes no REDIS_PASSWORD row, so a target
    without the locked one falls back to the carried keydb/dragonfly_password.
    """
    if collection == "services" or (collection == "applications" and compose_app):
        return is_generated_magic(key)
    return engine is DatabaseEngine.REDIS and key == "REDIS_PASSWORD"


def _locked_production(envs: list[dict[str, Any]]) -> list[str]:
    """Keys of locked production rows still without a value (recovered ones have one)."""
    return sorted(str(e["key"]) for e in envs if is_locked(e) and not e.get("is_preview"))


def _with_reasons(keys: list[str], unrecovered: Mapping[str, str] | None) -> str:
    """``['A', 'B'] (A: why; B: why)`` — key names and reasons, never a value."""
    reasons = "; ".join(f"{k}: {unrecovered[k]}" for k in keys if unrecovered and k in unrecovered)
    return f"{keys} ({reasons})" if reasons else f"{keys}"


def env_refusals(
    envs: list[dict[str, Any]],
    *,
    collection: str,
    engine: DatabaseEngine | None,
    version: Version | None,
    compose_app: bool = False,
    unrecovered: Mapping[str, str] | None = None,
) -> list[str]:
    """Environment variables whose copy would fail the target after the stop.

    ``envs`` is the source's list with every locked value that could be read back
    filled in (locked_envs.merged_view); ``unrecovered`` says why the rest could
    not be, per key.
    """
    out: list[str] = []

    if supports("secret_manager", version):
        referencing = sorted(
            str(e["key"])
            for e in envs
            if e.get("key")
            and not e.get("is_literal")
            and isinstance(e.get("value"), str)
            and _VAULT_REFERENCE.search(e["value"])
        )
        if referencing:
            out.append(
                f"environment variable(s) {referencing} reference a secret manager "
                "({{vault.KEY}}). The link to the secret manager is returned by no API "
                "read, so the target would be created without it and its first deploy "
                "would fail — after the source had already been stopped. Remove the "
                "references, or migrate this resource by hand."
            )

    regenerated = [
        k
        for k in _locked_production(envs)
        if target_regenerates(k, collection=collection, engine=engine, compose_app=compose_app)
    ]
    if regenerated:
        out.append(
            f"locked (is_shown_once) variable(s) {_with_reasons(regenerated, unrecovered)} "
            "could not be read back from the source server, so the target would run with "
            "its OWN freshly generated value while the copied data was initialised with the "
            "source's — every client would fail to authenticate. Fix the cause above, or "
            "delete and re-add them unlocked with the same value, then migrate."
        )
    return out


def env_warnings(
    envs: list[dict[str, Any]],
    *,
    collection: str,
    engine: DatabaseEngine | None,
    compose: str | None,
    version: Version | None,
    compose_app: bool = False,
    unrecovered: Mapping[str, str] | None = None,
    builds: bool = False,
) -> list[str]:
    """Environment variables the target will get differently. Keys only, never values.

    ``envs`` and ``unrecovered`` as for :func:`env_refusals`; ``builds`` says the
    target rebuilds this application from source (START_TARGET, after the stop).
    """
    out: list[str] = []

    locked = [
        k
        for k in _locked_production(envs)
        if not target_regenerates(k, collection=collection, engine=engine, compose_app=compose_app)
    ]
    if locked:
        credentials = [k for k in locked if _CREDENTIAL_KEY.search(k)]
        out.append(
            f"locked (is_shown_once) variable(s) {_with_reasons(locked, unrecovered)} could "
            "not be read back from the source server, so the target is created WITHOUT "
            "them. Set them on the target by hand before switching traffic over."
            + (f" {credentials} look like credentials." if credentials else "")
        )
        build_only = [
            k for k in locked if unrecovered and unrecovered.get(k) == locked_envs.BUILD_TIME_ONLY
        ]
        if builds and build_only:
            out.append(
                f"{build_only} are build-time variables of an application the target "
                "rebuilds from source. That build runs AFTER the source is stopped and "
                "without them: a build that needs them fails, and the run rolls back. "
                "Delete and re-add them unlocked on the source with the same value (a "
                "lock cannot be lifted), or make sure the build does not need them."
            )
    previews = sorted(str(e["key"]) for e in envs if is_locked(e) and e.get("is_preview"))
    if previews:
        out.append(
            f"locked preview variable(s) {previews} are not carried "
            f"({locked_envs.PREVIEW_ONLY}): the target's pull-request deployments run "
            "without them until you set them by hand."
        )

    if supports("secret_manager", version):
        literal = sorted(
            str(e["key"])
            for e in envs
            if e.get("key")
            and e.get("is_literal")
            and isinstance(e.get("value"), str)
            and _VAULT_REFERENCE.search(e["value"])
        )
        if literal:
            out.append(
                f"literal variable(s) {literal} contain a {{{{vault.KEY}}}} reference. If "
                "the source links a secret manager it resolves them; the target has no "
                "link and passes the reference text through as the value."
            )

    out.extend(_server_reference_warnings(envs, compose=compose, version=version))

    if supports("exact_env_escaping", version):
        changed = sorted(
            str(e["key"])
            for e in envs
            if e.get("key")
            and _saved_before_exact_escaping(e)
            and legacy_escaping_changes_value(
                e, collection=collection, engine=engine, version=version
            )
        )
        if changed:
            credentials = [k for k in changed if _CREDENTIAL_KEY.search(k)]
            out.append(
                f"variable(s) {changed} were saved before Coolify 4.5 and keep its old "
                "escaping on the source, but are created anew on the target, where Coolify "
                "passes them exactly — so the container sees a different value "
                "(backslashes, quotes, a ' #' tail, quoting of literal values). Check them "
                "after the first start."
                + (
                    f" {credentials} look like credentials: if the copied data was "
                    "initialised with the old form, authentication will fail."
                    if credentials
                    else ""
                )
            )

    if supports("redis_password_quoting", version) and engine in _REDIS_FAMILY:
        out.extend(_redis_password_warnings(envs, engine=engine))

    if compose and supports("exact_env_escaping", version):
        # From a KNOWN 4.7 an empty value is carried as itself
        # (api/resources.build_env_entries, the same predicate); a preserved null
        # is not, there is no value to send.
        empty_carried = supports("env_value_untrimmed", version, if_unknown=False)
        empty = sorted(
            str(e["key"])
            for e in envs
            if e.get("key")
            and (
                (e.get("value") == "" and not empty_carried)
                or (e.get("value") is None and e.get("preserve_compose_null"))
            )
            and _compose_distinguishes_unset(str(e["key"]), compose)
        )
        if empty:
            out.append(
                f"variable(s) {empty} are empty on the source, which Coolify still writes "
                "as KEY= there. The target stores them as unset — its API turns '' into "
                "null — and leaves them out, and this compose reads them in a way that "
                "tells the two apart (${KEY-default}, ${KEY?}, or a bare pass-through). "
                "A ${KEY?} makes the target refuse to start; give them a value first."
            )
    return out


#: Whether a row keeps the legacy escaping — read off its `version` stamp.
_saved_before_exact_escaping = locked_envs.saved_before_exact_escaping


#: bootstrap/helpers/docker.php::escapeEnvVariables (v4.5.0:1991) — the characters
#: whose presence makes escapeEnvVariables($value) !== $value.
_LEGACY_ESCAPED = frozenset({"\\", "\r", "\t", "\x00", '"', "'"})


def legacy_escaping_changes_value(
    env: dict[str, Any],
    *,
    collection: str,
    engine: DatabaseEngine | None,
    version: Version | None = None,
) -> bool:
    """Port of HasSecretManager::legacyEscapingChangesValue (v4.5.0:189-219). PURE.

    Whether a legacy-escaped row puts a different value into the container than an
    exact one with the same saved value would. Reads the stored `value`: upstream
    reads the resolved one, so a {{team.X}}-style shared reference is judged by
    its reference text — the one approximation here.

    From 4.6.0 upstream first asks useExactEscaping (v4.6.0:224-229, v4.7.0:227-231):
    a legacy row Coolify writes exact anyway reaches the source's container exactly
    as a new row reaches the target's (:func:`_legacy_row_written_exact`). Its other
    clause, compose references that got the stored value before 4.5
    (dockerComposeVariablesWithStoredValueBeforeExactEscaping, shared.php
    v4.6.0:5673, v4.7.0:5798), is not ported: it needs upstream's compose reference
    parsers, and leaving it out costs a warning that need not fire, never a missing
    one.
    """
    value = env.get("value")
    if not isinstance(value, str) or not value.strip() or _VAULT_REFERENCE.search(value):
        return False
    app_or_service = collection in ("applications", "services")
    if app_or_service and _legacy_row_written_exact(env, value, version):
        return False

    if env.get("key") == "REDIS_PASSWORD" and engine in _REDIS_FAMILY and "$" in value:
        return True
    if value.startswith(("{", "[")) and _is_json(value):
        return "$" in value or (collection != "applications" and "\n" in value)
    if env.get("is_literal") or env.get("is_multiline"):
        # Service and application .env files strip the old single quotes;
        # database environment lists keep them.
        return "'" in value if app_or_service else True
    return bool(_LEGACY_ESCAPED & set(value)) or (app_or_service and " #" in value)


def _legacy_row_written_exact(env: dict[str, Any], value: str, version: Version | None) -> bool:
    """HasSecretManager::legacyEnvFileLineIsUnreadable, for an application or service.

    A JSON object or array holding a newline (v4.7.0:187-189), else a literal or
    multiline value holding a quote (v4.6.0:180-188, v4.7.0:191); a JSON one never
    falls through to the quote rule. Only for a KNOWN release: on an unknown one
    the warning stays, as it did before either rule existed.
    """
    if value.startswith(("{", "[")) and _is_json(value):
        return "\n" in value and supports("legacy_json_multiline_exact", version, if_unknown=False)
    return (
        bool(env.get("is_literal") or env.get("is_multiline"))
        and "'" in value
        and supports("legacy_unreadable_line_exact", version, if_unknown=False)
    )


#: PHP json_validate: strict JSON, NaN/Infinity rejected (Python's json takes them).
_is_json = locked_envs.is_json


#: StartRedis::requirePassArgument (v4.5.0:334-341, flag since v4.4.0): a legacy row
#: keeps the UNQUOTED --requirepass when the password contains one of these, and
#: Compose then splits it.
_SHELL_SPLITTING = frozenset("\\'\";&|<> \t\r\n")


def _redis_password_warnings(
    envs: list[dict[str, Any]], *, engine: DatabaseEngine | None
) -> list[str]:
    """legacy_password_quoting (v4.4.0): $hidden, true for every pre-4.4 row, false
    for every row created since — so always false on the target."""
    value = next((e.get("value") for e in envs if e.get("key") == "REDIS_PASSWORD"), None)
    if not isinstance(value, str) or not value:
        return []
    if engine is DatabaseEngine.REDIS:
        if _SHELL_SPLITTING & set(value) or "{{" in value:
            return [
                "REDIS_PASSWORD contains shell or quote characters (or a {{...}} "
                "reference). A Redis created before Coolify 4.4 passes it to "
                "--requirepass unquoted, so its server password is not the stored value; "
                "the target quotes it and enforces the stored value exactly. Clients "
                "configured with the source's effective password will fail to "
                "authenticate — check them after the first start."
            ]
        return []
    return [
        "a REDIS_PASSWORD variable is set. A KeyDB/Dragonfly created before Coolify 4.4 "
        "ignores it in favour of its own password field; the target uses it AS the "
        "server password. If the two differ, clients of the target authenticate "
        "differently — make them equal on the source first."
    ]


def _server_reference_warnings(
    envs: list[dict[str, Any]], *, compose: str | None, version: Version | None
) -> list[str]:
    """{{server.X}} references: they read the shared variables of the server the
    resource RUNS on, so the target reads the target server's. Keys and names only.

    An env row's reference has resolved that way on every release (EnvironmentVariable
    v4.1.2:323-330, v4.7.0:851-858: the application .env against the deploy's server,
    ApplicationDeploymentJob v4.7.0:2215-2235; services and databases against their
    own, HasSecretManager v4.7.0:317-324), literal rows included. From 4.7.0 a
    compose's own environment/build.args values do too
    (``compose_resolves_server_shared_vars``); up to 4.6 they stayed literal on every
    server. A server without X leaves the reference text in place (v4.7.0:872-873).
    Locked rows are left alone: a whole reference is ``is_shared`` and unrecoverable,
    and a partial one arrives resolved to the source's value.
    """
    keys: set[str] = set()
    names: set[str] = set()
    for env in envs:
        value = env.get("value")
        if not env.get("key") or env.get("is_shown_once") or not isinstance(value, str):
            continue
        if found := _SERVER_REFERENCE.findall(value):
            keys.add(str(env["key"]))
            names.update(found)
    if compose and supports("compose_resolves_server_shared_vars", version):
        for key, value in _compose_environment_values(compose):
            if found := _SERVER_REFERENCE.findall(value):
                keys.add(key)
                names.update(found)
    if not keys:
        return []
    references = sorted(f"server.{name}" for name in names)
    return [
        f"variable(s) {sorted(keys)} reference server-scoped shared variable(s) "
        f"{references}. Coolify resolves them against the server the resource runs on, "
        "so on the target they read the TARGET server's shared variables — or stay the "
        "literal {{server.X}} text where it has none. Create them on the target server "
        "before START."
    ]


def _compose_environment_values(compose: str) -> list[tuple[str, str]]:
    """``(key, value)`` of every service's ``environment`` and ``build.args``.

    Both list (``KEY=value``) and mapping forms; the parsers merge the build args
    into the environment (parsers.php v4.7.0:1532-1533, :2942-2943).
    """
    services = _parsed_compose_services(compose) or {}
    out: list[tuple[str, str]] = []
    for service in services.values():
        build = service.get("build")
        args = build.get("args") if isinstance(build, dict) else None
        for section in (service.get("environment"), args):
            if isinstance(section, dict):
                out.extend((str(k), str(v)) for k, v in section.items() if v is not None)
            elif isinstance(section, list):
                for item in section:
                    key, sep, value = str(item).partition("=")
                    if sep:
                        out.append((key, value))
    return out


def _compose_distinguishes_unset(key: str, compose: str) -> bool:
    """Does this compose read KEY in a way where unset and '' differ?

    ``${KEY-default}`` and ``${KEY?err}`` (no colon), and a bare pass-through
    (``- KEY`` or ``KEY:`` with no value). The colon forms treat both alike.
    """
    k = re.escape(key)
    return bool(
        re.search(rf"\$\{{{k}[-?]", compose)
        or re.search(rf"^\s*-\s*{k}\s*$", compose, re.MULTILINE)
        or re.search(rf"^\s*{k}:\s*$", compose, re.MULTILINE)
    )


# ── servers ──────────────────────────────────────────────────────────────────


def server_refusals(
    target_server: dict[str, Any],
    *,
    collection: str,
    source: dict[str, Any],
    version: Version | None,
) -> list[str]:
    """Server roles (Coolify >= 4.4) that make the target's deploy impossible."""
    role = _settings(target_server).get("server_role")
    name = target_server.get("name") or target_server.get("uuid")
    if role == "build":
        return [
            f"target server {name!r} is a build server, and Coolify refuses to host "
            "resources on one. Pick a server whose role is 'deployment' or 'both'."
        ]
    if (
        role != "deployment"
        or collection != "applications"
        or source.get("build_pack") in (*_BUILD_PACKS_WITHOUT_PUSHED_IMAGE, None)
    ):
        return []
    if not source.get("docker_registry_image_name"):
        return [
            f"target server {name!r} is set to deployments only, so this application "
            "must be built on a build server and pulled by image name — and it has no "
            "docker_registry_image_name. Its deploy would fail after the source is "
            "stopped. Set an image name on the source first, or pick another server."
        ]
    if unshareable_image_name(source, version=version):
        return [
            f"target server {name!r} is set to deployments only, so this application "
            "needs an image name there — and Coolify >= 4.6 refuses the source's on a "
            "second application of the team. Pick a server that can build, or migrate "
            "this application by hand."
        ]
    return []


def _truthy(value: object) -> bool:
    """A settings flag as Laravel may serialise it: bool, 0/1, or a string."""
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "t")
    return value is True or value == 1


#: Server::isLogDrainEnabled (v4.5.1:2207-2218): any of these settings.
_LOG_DRAIN_SETTINGS = (
    "is_logdrain_newrelic_enabled",
    "is_logdrain_axiom_enabled",
    "is_logdrain_custom_enabled",
    "is_logdrain_cloudwatch_enabled",
)


def server_log_drain_enabled(server: dict[str, Any] | None) -> bool:
    """Whether a server GET shows a log drain on. Unknown reads as off. PURE."""
    settings = _settings(server) if isinstance(server, dict) else {}
    return any(_truthy(settings.get(key)) for key in _LOG_DRAIN_SETTINGS)


def docker_cleanup(server: dict[str, Any]) -> tuple[bool, str]:
    """Does Coolify's Docker cleanup prune unused volumes on this server, and when?

    ``settings.delete_unused_volumes`` turns ``docker volume prune -af`` on
    (v4.1.2:CleanupDocker.php:61-63, v4.5.0:166-168). The job runs on
    ``docker_cleanup_frequency``, and then on every run with
    ``force_docker_cleanup`` (the default), otherwise only at or above
    ``docker_cleanup_threshold`` percent disk usage
    (v4.5.0:app/Jobs/DockerCleanupJob.php:115,136,156). ``GET /servers/{uuid}``
    serialises all four at every supported release, so no version gate.

    Returns ``(prunes, when)``; ``(False, "")`` when off or not reported.
    """
    settings = _settings(server)
    if not _truthy(settings.get("delete_unused_volumes")):
        return False, ""
    frequency = settings.get("docker_cleanup_frequency")
    schedule = (
        f"cron {frequency.strip()!r}"
        if isinstance(frequency, str) and frequency.strip()
        else "its schedule"
    )
    if _truthy(settings.get("force_docker_cleanup")):
        return True, f"{schedule}, on every run"
    threshold = settings.get("docker_cleanup_threshold")
    if isinstance(threshold, int | str) and str(threshold).strip().isdigit():
        return True, f"{schedule}, when disk usage is at or above {str(threshold).strip()}%"
    return True, f"{schedule}, when disk usage crosses its threshold"


def pushed_image_name(source: dict[str, Any], *, version: Version | None) -> str | None:
    """The image name the target's first deploy pushes to a registry, or None.

    CREATE carries the source's name up to 4.5.x, and a building application with
    one pushes its image after every build (push_to_docker_registry,
    ApplicationDeploymentJob v4.4.0:1290, v4.5.0:1350-1393); a failed push throws,
    so the deploy fails. From 4.6 CREATE leaves the name out
    (:func:`unshareable_image_name`), and the target pushes nothing.
    """
    if unshareable_image_name(source, version=version):
        return None
    return _pushed_image_name(source)


def _registry_unknown(ref: str) -> bool:
    """Whether a variable stands where the registry is: ``${REG}/app``, ``${IMAGE}``.

    ``ghcr.io/acme/app:${TAG:-latest}`` names its registry, so it is checked.
    """
    return "$" in ref.split("/", 1)[0]


def registry_login_warnings(
    images_by_resource: Mapping[str, Iterable[str]],
    source_logins: Collection[str] | None,
    target_logins: Collection[str] | None,
    *,
    target_server: str,
    pushes: Mapping[str, Iterable[str]] | None = None,
) -> list[str]:
    """One warning per (resource, registry) the source server is logged in to and the target is not.

    Registry logins live only in the SSH user's ``~/.docker/config.json`` on each
    server; no API copies them, and invariant 5 keeps this tool from carrying
    credentials. CREATE sends ``instant_deploy`` false, so a private image's first
    pull on the target is START, after QUIESCE removed the source's containers.
    ``pushes`` are the names the target's first deploy pushes
    (:func:`pushed_image_name`): a push needs the login, and a failed one fails it.

    That file is what the route reads (DockerRegistryLogins::READ_CONFIG
    v4.7.0:21) and all an application's deploy sees: it pulls and pushes in a
    helper container that mounts only that file (ApplicationDeploymentJob
    v4.4.0:2740-2756, v4.7.0:3392-3418; the image pull v4.4.0:4760-4765,
    v4.7.0:5664-5675). So root's login on a non-root server (``sudo docker
    login``) never counts there, as Coolify's own error says (v4.7.0:3407), and the
    remedy names the SSH user. Host-side pulls (services, databases, compose apps)
    read the same file from 4.5.1 and fall back to root's only when the SSH user
    has none (docker.php serverDockerConfigPrefix v4.5.1:529-541, v4.7.0:612-624);
    before 4.5.1 they ran under sudo with HOME=/root, as that comment says.

    A warning, never a refusal: the target's list proves no failure. A public image
    pulls anonymously from a registry the source is logged in to, and Coolify lists
    the ``auths`` and ``credHelpers`` keys only (parseConfig v4.7.0:94-119). A
    Docker Official Image is public by definition and a variable in the registry
    part leaves the registry unknown, so neither is checked. Unknown logins
    (``None``) are no warning.
    """
    if not source_logins or target_logins is None:
        return []
    missing = {images.normalise_registry(r) for r in source_logins} - {
        images.normalise_registry(r) for r in target_logins
    }
    pushes = pushes or {}
    remedy = (
        f"Log the target in first, as its SSH user: Servers > {target_server} > Registries "
        "in Coolify, or `docker login` without sudo. An application's deploy reads only "
        "that user's ~/.docker/config.json (its helper container mounts that file alone), "
        "so a login made with sudo, which is root's, does not count for it."
    )
    lines: list[str] = []
    for resource in dict.fromkeys([*images_by_resource, *pushes]):
        for registry, refs in _by_missing_registry(images_by_resource.get(resource, ()), missing):
            lines.append(
                f"{resource}: pulls {', '.join(refs)} from {registry}, which the source "
                f"server is logged in to and the target server {target_server!r} is not, "
                "as far as its Docker config shows. If the image is private, the target's "
                f"pull fails at START, after the source is stopped. {remedy}"
            )
        for registry, refs in _by_missing_registry(pushes.get(resource, ()), missing):
            lines.append(
                f"{resource}: builds and pushes {', '.join(refs)} to {registry}, which the "
                f"source server is logged in to and the target server {target_server!r} is "
                "not, as far as its Docker config shows. Coolify < 4.6 carries that name, so "
                "the target's first deploy pushes there at START, after the source is "
                f"stopped, and a failed push fails that deploy. {remedy}"
            )
    return lines


def _by_missing_registry(refs: Iterable[str], missing: set[str]) -> list[tuple[str, list[str]]]:
    """``refs`` grouped by registry, only the registries in ``missing``, sorted."""
    by_registry: dict[str, list[str]] = {}
    for ref in dict.fromkeys(refs):
        if _registry_unknown(ref) or images.is_docker_official(ref):
            continue
        registry = images.registry_of(ref)
        if registry in missing:
            by_registry.setdefault(registry, []).append(ref)
    return sorted(by_registry.items())


def server_warnings(source_server: dict[str, Any], target_server: dict[str, Any]) -> list[str]:
    """Server-level settings that change what every migrated resource gets."""
    src, tgt = _settings(source_server), _settings(target_server)
    if "traefik_certificate_resolver" not in src or "traefik_certificate_resolver" not in tgt:
        return []
    if src["traefik_certificate_resolver"] == tgt["traefik_certificate_resolver"]:
        return []
    return [
        f"the source server issues certificates with resolver "
        f"{src['traefik_certificate_resolver']!r} and the target server with "
        f"{tgt['traefik_certificate_resolver']!r} (null means the proxy's own "
        "certificates): every migrated domain will get its certificate differently."
    ]
