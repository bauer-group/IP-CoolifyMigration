"""The interactive wizard.

Only ever reached on a TTY: in a pipe or CI the CLI requires explicit arguments
instead, because a prompt in CI is a hang.

Design rule: **the wizard chooses, it never decides.** Every question maps to a
CLI flag, so anything you can do here you can also script. A wizard that can do
something the flags cannot is a wizard you have to use.
"""

from __future__ import annotations

from typing import Any

import questionary
from rich.console import Group, RenderableType
from rich.markup import escape

from bg_coolify_migrate.domain import schedules
from bg_coolify_migrate.domain.plan import MigrationPlan, ResourcePlan
from bg_coolify_migrate.domain.statemachine import FinalizePolicy
from bg_coolify_migrate.ui import report as report_mod
from bg_coolify_migrate.ui.console import get_console, human_bytes, natural_key

_STYLE = questionary.Style(
    [
        ("qmark", "fg:cyan bold"),
        ("question", "bold"),
        ("answer", "fg:cyan bold"),
        ("pointer", "fg:cyan bold"),
        ("highlighted", "fg:cyan bold"),
        ("selected", "fg:green"),
        ("instruction", "fg:#888888"),
    ]
)


class Cancelled(Exception):
    """The operator pressed Ctrl+C or chose to abort."""


def _ask(prompt: Any) -> Any:
    answer = prompt.ask()
    if answer is None:
        raise Cancelled
    return answer


def choose_server(servers: list[dict[str, Any]], *, message: str, exclude: str | None = None) -> str:
    """Pick a server. Returns its uuid.

    Sorted, like every list here: the API imposes no ORDER BY, so an unsorted menu
    is reshuffled between runs and the entry you want is never twice in the same
    place. See :func:`~bg_coolify_migrate.ui.console.natural_key`.
    """
    choices = [
        questionary.Choice(
            title=f"{s.get('name')}  ({s.get('ip')})",
            value=str(s.get("uuid")),
        )
        for s in sorted(servers, key=lambda s: natural_key(str(s.get("name") or "")))
        if s.get("uuid") != exclude
    ]
    if not choices:
        raise Cancelled("no eligible servers")
    return str(_ask(questionary.select(message, choices=choices, style=_STYLE)))


def choose_project(projects: list[dict[str, Any]]) -> str:
    choices = [
        questionary.Choice(title=str(p.get("name")), value=str(p.get("name")))
        for p in sorted(projects, key=lambda p: natural_key(str(p.get("name") or "")))
    ]
    if not choices:
        raise Cancelled("no projects visible")
    return str(_ask(questionary.select("Which project?", choices=choices, style=_STYLE)))


def choose_environment(environments: list[str]) -> str:
    if not environments:
        return "production"
    if len(environments) == 1:
        return environments[0]
    # Bound to a typed local: inlining it makes mypy infer the sorted() element
    # type from questionary's `str | Choice | dict` parameter instead of from
    # `environments`, and natural_key then no longer matches.
    ordered: list[str] = sorted(environments, key=natural_key)
    return str(_ask(questionary.select("Which environment?", choices=ordered, style=_STYLE)))


#: Sentinel value for the "everything at this level" choice. A plain ``None``
#: cannot be used: ``_ask`` treats ``None`` as a Ctrl+C, and here it is a real,
#: selectable answer meaning "the whole project / the whole environment".
_ALL = "\x00__all__"


def choose_scope_environment(environments: list[str]) -> str | None:
    """Pick one environment, or the whole project. Returns the name, or None for all.

    The migration atom is the resource; this is one layer of the selector the
    picker offers when no ``project/environment/resource`` path was given.
    """
    choices = [questionary.Choice(title=e, value=e) for e in sorted(environments, key=natural_key)]
    # Pinned last rather than sorted among the names: it is an action, not an
    # environment, and a moving "- all ..." row is the same paper cut as a moving
    # list.
    choices.append(
        questionary.Choice(title="- all environments (migrate the whole project)", value=_ALL)
    )
    answer = questionary.select("Which environment?", choices=choices, style=_STYLE).ask()
    if answer is None:
        raise Cancelled
    return None if answer == _ALL else str(answer)


def choose_scope_resource(resources: list[tuple[str, dict[str, Any]]]) -> str | None:
    """Pick one resource, or the whole environment. Returns the name, or None for all.

    ``resources`` is the ``(collection, record)`` list from ``environment_resources``.
    """
    # Pinned first, for the same reason the environment sentinel is pinned last.
    choices = [
        questionary.Choice(title="- all resources (migrate the whole environment)", value=_ALL)
    ]
    names = sorted(
        (str(record.get("name") or record.get("uuid") or "?") for _collection, record in resources),
        key=natural_key,
    )
    for name in names:
        choices.append(questionary.Choice(title=name, value=name))
    answer = questionary.select("Which resource?", choices=choices, style=_STYLE).ask()
    if answer is None:
        raise Cancelled
    return None if answer == _ALL else str(answer)


def choose_finalize_policy() -> FinalizePolicy:
    """What happens to the source once the target is verified healthy.

    `rename` is default and listed first because it is the reversible one.
    `delete` is described honestly rather than sold.
    """
    choice = _ask(
        questionary.select(
            "When the target is verified and healthy, the source should be:",
            choices=[
                questionary.Choice(
                    title="renamed and kept stopped  (reversible, releases the FQDN)",
                    value=FinalizePolicy.RENAME,
                ),
                questionary.Choice(
                    title="left exactly as it is  (safest; you clean up by hand)",
                    value=FinalizePolicy.KEEP,
                ),
                questionary.Choice(
                    title="deleted with its volumes  (IRREVERSIBLE)",
                    value=FinalizePolicy.DELETE,
                ),
            ],
            style=_STYLE,
        )
    )
    return FinalizePolicy(choice)


def confirm_drift(plan: MigrationPlan) -> bool:
    """Ask about anything the target may run that the source does not.

    Separate from :func:`confirm_plan` and asked FIRST, because it is a different
    kind of question. "Do you want to migrate?" is about intent; "is postgres:16
    resolving to a newer minor acceptable for your data?" is about compatibility,
    and only the operator can answer it.

    We do not refuse — new image versions and moved branches are normal. We make
    the question concrete and let them decide.
    """
    undecided = [r for r in plan.resources if r.needs_confirmation]
    if not undecided:
        return True

    console = get_console()
    console.print(
        "\n[warn]The target will be built exactly as the source is configured, "
        "but it may not end up running exactly the same thing:[/warn]\n"
    )
    for resource in undecided:
        panel = report_mod.drift_panel(resource.drift) if resource.drift else None
        if panel is not None:
            console.print(panel)

    console.print(
        "Your data is copied byte-exactly either way, and your source stays untouched "
        "until the very last step.",
        style="muted",
    )
    return bool(
        _ask(questionary.confirm("Continue with the above?", default=False, style=_STYLE))
    )


def confirm_plan(plan: MigrationPlan) -> bool:
    """Show the plan and ask. Returns False if the operator declines."""
    console = get_console()
    renderables: list[RenderableType] = [
        report_mod.plan_summary(plan),
        report_mod.resources_table(plan),
    ]

    for resource in plan.resources:
        if resource.manifest.items:
            renderables.append(
                report_mod.manifest_table(
                    resource.manifest, title=f"Volumes - {resource.snapshot.name}"
                )
            )

    warnings = report_mod.warnings_panel(plan)
    if warnings is not None:
        renderables.append(warnings)

    blocking = report_mod.blocking_panel(plan)
    if blocking is not None:
        renderables.append(blocking)

    console.print(Group(*renderables))

    if plan.is_blocked:
        console.print("\n[err]This migration cannot proceed.[/err] Nothing has been changed.")
        return False

    # escape(): names may carry '[' etc.; only our own [host]/[count] tags are markup.
    console.print(
        f"\nThis will STOP {escape(plan.project)}/{escape(plan.environment)} on "
        f"[host]{escape(plan.source_server.name)}[/host] and move "
        f"[count]{human_bytes(plan.total_bytes)}[/count] to "
        f"[host]{escape(plan.target_server.name)}[/host].",
    )
    if not bool(_ask(questionary.confirm("Proceed?", default=False, style=_STYLE))):
        return False

    # Asked last, so the operator has seen the whole plan before adjudicating the
    # compatibility question.
    return confirm_drift(plan)


def confirm_offline(plan: MigrationPlan, resources: list[ResourcePlan]) -> bool:
    """Ask to stop a stack that only migrates offline (``ResourcePlan.offline_only``).

    The downtime starts now instead of at QUIESCE, and what the anonymous
    volumes hold is not carried — both said before the question, not after.
    """
    console = get_console()
    for resource in resources:
        console.print(
            f"\n[warn]{escape(resource.snapshot.name)}[/warn] runs with anonymous volume(s) at "
            f"{escape(', '.join(resource.anonymous_mount_paths))}. Coolify recreates them empty "
            "on every restart, so this stack can only be migrated offline; their contents are "
            "not carried."
        )
    console.print(
        "Stopping it now starts the downtime before the target is created. If the migration "
        "stops before it would have stopped the source itself, the source is started again."
    )
    names = ", ".join(r.snapshot.name for r in resources)
    return bool(
        _ask(questionary.confirm(f"Stop {names} now and migrate offline?", default=False))
    )


def confirm_destructive(plan: MigrationPlan) -> bool:
    """Typed confirmation for `--finalize delete`.

    A yes/no prompt is too cheap for an irreversible action: it is one keystroke
    from muscle memory. Typing the project name is a deliberate speed bump, and
    it also proves the operator knows *which* project they are about to destroy.
    """
    if plan.finalize_policy is not FinalizePolicy.DELETE:
        return True

    console = get_console()
    console.print(
        f"\n[err]--finalize delete[/err] will DELETE the source resources and their "
        f"volumes on [host]{escape(plan.source_server.name)}[/host] after the target is "
        "verified.\nThis is the only irreversible step. Everything else can be rolled back.",
    )
    if names := plan.volume_backup_archives_deleted:
        console.print(f"[warn]{escape(schedules.volume_backup_delete_caveat(names))}[/warn]")
    typed = _ask(
        questionary.text(
            f"Type the project name ({plan.project}) to confirm:",
            style=_STYLE,
        )
    )
    if typed.strip() != plan.project:
        console.print("[warn]Names do not match - aborting.[/warn]")
        return False
    return True
