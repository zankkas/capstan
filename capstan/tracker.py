"""The tracker contract: a board needs its schema before agent runs can rely on it.

A missing field does not fail loudly — a sync writes nothing and looks calm.
That is why this is a gate and not a suggestion.

Checking and planning are pure functions of a project snapshot, so the whole
layer is testable without touching GitHub. Writing lives in `github`.
"""
from __future__ import annotations

from dataclasses import dataclass, field as dc_field

from . import schema as schema_module
from .schema import Schema

MANUAL, CREATE_FIELD, ADD_OPTIONS, CREATE_LABEL = "manual", "create_field", "add_options", "create_label"


@dataclass(frozen=True)
class Step:
    """One change the board needs. `detail` is what the installer prints."""

    action: str
    target: str
    detail: str
    payload: dict = dc_field(default_factory=dict)


def _fields(project: dict) -> dict:
    return {field.get("name"): field for field in project.get("fields", [])}


def check_project(project: dict, spec: Schema | None = None) -> list[str]:
    """project: {"fields": [{"name", "type", "options": [{"name"}]}], "labels": [str]}"""
    spec = spec or schema_module.DEFAULT
    findings: list[str] = []
    fields = _fields(project)

    field = fields.get(spec.field_name)
    if field is None:
        findings.append(f"project has no '{spec.field_name}' field; there is nowhere to record run state")
    elif field.get("type") != "single_select":
        findings.append(f"'{spec.field_name}' is {field.get('type')}, not single-select")
    else:
        present = {option.get("name") for option in field.get("options", [])}
        missing = [name for name in spec.option_names() if name not in present]
        if missing:
            findings.append(f"'{spec.field_name}' is missing options: {', '.join(missing)}")
            findings.extend(_near_matches(spec, present))

    labels = project.get("labels")
    if labels is not None and spec.label not in set(labels):
        findings.append(f"label '{spec.label}' is missing; agent-run issues cannot be told from roadmap issues")

    return findings


def _near_matches(spec: Schema, present: set) -> list[str]:
    """A board that says `In progress` where capstan says `In Progress` is not
    wrong, it is differently worded. Say so, because the fix is a mapping line
    and not a rename."""
    folded = {name.casefold(): name for name in present if isinstance(name, str)}
    hints = []
    for wanted in spec.option_names():
        found = folded.get(wanted.casefold())
        if found and found != wanted:
            hints.append(f"the board says '{found}' where capstan expects '{wanted}' — "
                         f"map it in {schema_module.CONFIG_NAME} instead of renaming it")
    return hints


def plan(project: dict, spec: Schema | None = None) -> list[Step]:
    """The changes that would make the board match the schema. Never destructive.

    Applying this plan to a board it already matches yields no steps, which is
    what makes `--create` safe to run on every install and every re-run.
    """
    spec = spec or schema_module.DEFAULT
    fields = _fields(project)
    steps: list[Step] = []

    field = fields.get(spec.field_name)
    if field is None:
        steps.append(Step(
            action=CREATE_FIELD,
            target=spec.field_name,
            detail=f"create field '{spec.field_name}' with options: {', '.join(spec.option_names())}",
            payload={"name": spec.field_name,
                     "options": [spec.option(role) for role in schema_module.STATE_ROLES]},
        ))
    elif field.get("type") != "single_select":
        steps.append(Step(
            action=MANUAL,
            target=spec.field_name,
            detail=(f"'{spec.field_name}' is {field.get('type')}, not single-select — "
                    "capstan will not retype a field that holds values; rename it or make a new one"),
        ))
    else:
        existing = list(field.get("options", []))
        present = {option.get("name") for option in existing}
        missing = [spec.option(role) for role in schema_module.STATE_ROLES
                   if spec.states[role] not in present]
        if missing:
            merged = [_existing_option(option) for option in existing] + missing
            steps.append(Step(
                action=ADD_OPTIONS,
                target=spec.field_name,
                detail=(f"add options to '{spec.field_name}': "
                        f"{', '.join(option['name'] for option in missing)}"),
                payload={"field_id": field.get("id"), "options": merged},
            ))

    labels = project.get("labels")
    if labels is not None and spec.label not in set(labels):
        steps.append(Step(
            action=CREATE_LABEL,
            target=spec.label,
            detail=f"create label '{spec.label}'",
            payload={"name": spec.label,
                     "color": schema_module.DEFAULT_LABEL_COLOR,
                     "description": schema_module.DEFAULT_LABEL_DESCRIPTION},
        ))

    return steps


def _existing_option(option: dict) -> dict:
    """Keep a live option exactly as it is. Sending the id is what stops an
    update from recreating it and dropping the values already set against it."""
    return {
        "id": option.get("id"),
        "name": option.get("name"),
        "color": option.get("color") or "GRAY",
        "description": option.get("description") or "",
    }


def writable(steps: list[Step]) -> list[Step]:
    return [step for step in steps if step.action != MANUAL]


def manual(steps: list[Step]) -> list[Step]:
    return [step for step in steps if step.action == MANUAL]
