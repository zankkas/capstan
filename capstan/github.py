"""GitHub reads and writes the installer needs. `gh` owns the credential, never this code.

Reads are what the checks run on. Writes exist only as the execution half of a
plan `tracker.plan` produced — nothing here invents a change.
"""
from __future__ import annotations

import json
import subprocess

from .host import which


class GitHubError(RuntimeError):
    pass


def _gh(args: list[str], body: str | None = None) -> str:
    try:
        completed = subprocess.run(["gh", *args], input=body, capture_output=True,
                                   text=True, check=False)
    except FileNotFoundError:
        # A missing binary is a finding, not a stack trace: this is the first thing a
        # person meets on a machine that has never had `gh`, so it names the fix.
        raise GitHubError("gh is not installed; install it, then run `gh auth login`") from None
    if completed.returncode != 0:
        raise GitHubError(completed.stderr.strip() or f"gh {' '.join(args)} failed")
    return completed.stdout


def _graphql(query: str, variables: dict) -> dict:
    """One GraphQL document, variables as JSON. `gh` exits non-zero on GraphQL errors,
    so a failed call is an exception and never a half-read shape."""
    raw = _gh(["api", "graphql", "--input", "-"],
              body=json.dumps({"query": query, "variables": variables}))
    payload = json.loads(raw)
    if payload.get("errors"):
        messages = "; ".join(error.get("message", "?") for error in payload["errors"])
        raise GitHubError(messages)
    return payload.get("data") or {}


PROJECT_QUERY = """
query($login: String!, $number: Int!) {
  %s(login: $login) {
    projectV2(number: $number) {
      id
      title
      items(first: 0) { totalCount }
      fields(first: 50) {
        nodes {
          ... on ProjectV2SingleSelectField { id name options { id name color description } }
          ... on ProjectV2FieldCommon { id name dataType }
        }
      }
    }
  }
}
"""


def project(owner: str, number: int, repo: str) -> dict:
    """Return {"id", "title", "fields", "labels"} in the shape tracker reads.

    The project may belong to a user or an organisation; the owner's login alone
    does not say which. Each scope is a separate call because GitHub answers a
    wrong-scope lookup with an error rather than null.
    """
    found = None
    for scope in ("user", "organization"):
        try:
            data = _graphql(PROJECT_QUERY % scope, {"login": owner, "number": number})
        except GitHubError:
            continue
        node = data.get(scope) or {}
        if node.get("projectV2"):
            found = node["projectV2"]
            break
    if not found:
        raise GitHubError(f"no project #{number} for {owner} (or no permission to read it)")
    return {
        "id": found.get("id"),
        "title": found.get("title", ""),
        "items": ((found.get("items") or {}).get("totalCount") or 0),
        "fields": [_field(node) for node in (found.get("fields") or {}).get("nodes", []) if node],
        "labels": labels(repo),
    }


def _field(node: dict) -> dict:
    if "options" in node:
        return {"id": node.get("id"), "name": node.get("name"), "type": "single_select",
                "options": [
                    {"id": option.get("id"), "name": option.get("name"),
                     "color": option.get("color"), "description": option.get("description")}
                    for option in node["options"]
                ]}
    return {"id": node.get("id"), "name": node.get("name"),
            "type": (node.get("dataType") or "").lower() or "unknown"}


def has_scope(scope: str) -> bool:
    """Does the token capstan is borrowing carry this scope? `gh` owns the answer."""
    if not which("gh"):
        return False
    try:
        completed = subprocess.run(["gh", "auth", "status"], capture_output=True,
                                   text=True, check=False)
    except OSError:
        return False
    for line in (completed.stdout + "\n" + completed.stderr).splitlines():
        if "Token scopes:" in line:
            scopes = {part.strip().strip("'\"") for part in line.split("Token scopes:", 1)[1].split(",") if part.strip()}
            return scope in scopes
    return False


def labels(repo: str) -> list[str]:
    """repo is the owner/name slug; labels belong to the repository, not the project."""
    raw = _gh(["api", f"repos/{repo}/labels", "--paginate", "--jq", ".[].name"])
    return [line for line in raw.splitlines() if line.strip()]


CREATE_FIELD = """
mutation($projectId: ID!, $name: String!, $options: [ProjectV2SingleSelectFieldOptionInput!]) {
  createProjectV2Field(input: {
    projectId: $projectId, dataType: SINGLE_SELECT, name: $name, singleSelectOptions: $options
  }) {
    projectV2Field { ... on ProjectV2SingleSelectField { id name options { id name } } }
  }
}
"""

UPDATE_FIELD = """
mutation($fieldId: ID!, $options: [ProjectV2SingleSelectFieldOptionInput!]) {
  updateProjectV2Field(input: { fieldId: $fieldId, singleSelectOptions: $options }) {
    projectV2Field { ... on ProjectV2SingleSelectField { id name options { id name } } }
  }
}
"""


def create_field(project_id: str, name: str, options: list[dict]) -> dict:
    data = _graphql(CREATE_FIELD, {"projectId": project_id, "name": name, "options": options})
    return ((data.get("createProjectV2Field") or {}).get("projectV2Field")) or {}


def add_options(field_id: str, options: list[dict]) -> dict:
    """Replace the option set with the full list it is given.

    `updateProjectV2Field` sets the options, it does not append: every existing
    option has to travel with its id or it is dropped, and dropping an option
    drops the values set against it.
    """
    data = _graphql(UPDATE_FIELD, {"fieldId": field_id, "options": options})
    return ((data.get("updateProjectV2Field") or {}).get("projectV2Field")) or {}


def create_label(repo: str, name: str, color: str, description: str) -> None:
    _gh(["api", "-X", "POST", f"repos/{repo}/labels",
         "-f", f"name={name}", "-f", f"color={color}", "-f", f"description={description}"])


def execute(project: dict, step, repo: str) -> None:
    """Run one planned step. Steps are already known to be non-manual."""
    if step.action == "create_field":
        create_field(project["id"], step.payload["name"], step.payload["options"])
    elif step.action == "add_options":
        add_options(step.payload["field_id"], step.payload["options"])
    elif step.action == "create_label":
        payload = step.payload
        create_label(repo, payload["name"], payload["color"], payload["description"])
    else:
        raise GitHubError(f"unknown step: {step.action}")


# --- reads the glue runs on -------------------------------------------------


def read_json(args: list[str]):
    """One `gh` read, parsed. An empty answer is None, and every caller names its own empty."""
    raw = _gh(args)
    return json.loads(raw) if raw.strip() else None


def pr_for_branch(repo: str, branch: str) -> int | None:
    rows = read_json(["pr", "list", "--repo", repo, "--head", branch, "--state", "open",
                      "--json", "number", "--limit", "1"]) or []
    return int(rows[0]["number"]) if rows else None


# --- writes the board mirror needs ------------------------------------------


def issue_create(repo: str, title: str, body: str, label: str) -> str:
    """Create a mirror issue and return its URL. The label is what keeps it out of the roadmap."""
    output = _gh(["issue", "create", "--repo", repo, "--title", title,
                  "--body", body, "--label", label])
    for line in reversed(output.strip().splitlines()):
        if line.startswith("http"):
            return line.strip()
    raise GitHubError(f"gh issue create printed no URL: {output.strip()[:200]}")


def issue_edit(repo: str, number: int, body: str) -> None:
    _gh(["issue", "edit", str(number), "--repo", repo, "--body", body])


def issue_close(repo: str, number: int) -> None:
    _gh(["issue", "close", str(number), "--repo", repo, "--reason", "completed"])


def issue_comments(repo: str, number: int) -> list[dict]:
    """The comments on one issue, oldest first, as `gh` returns them.

    Read for one purpose: a decision on a run that is parked at an approval gate.
    Nothing else on an issue is read back into the loop.
    """
    found = read_json(["issue", "view", str(number), "--repo", repo, "--json", "comments"]) or {}
    return [comment for comment in found.get("comments") or [] if isinstance(comment, dict)]


ITEM_STATUS = """
mutation($projectId: ID!, $itemId: ID!, $fieldId: ID!, $optionId: String!) {
  updateProjectV2ItemFieldValue(input: {
    projectId: $projectId, itemId: $itemId, fieldId: $fieldId,
    value: { singleSelectOptionId: $optionId }
  }) {
    projectV2Item { id }
  }
}
"""


def item_add(owner: str, number: int, url: str) -> str:
    """Add an existing issue to the project; returns the project item's id."""
    found = read_json(["project", "item-add", str(number), "--owner", owner,
                       "--url", url, "--format", "json"]) or {}
    item = found.get("id")
    if not item:
        raise GitHubError(f"could not add {url} to {owner}/#{number}")
    return item


def item_status(project_id: str, item_id: str, field_id: str, option_id: str) -> None:
    _graphql(ITEM_STATUS, {"projectId": project_id, "itemId": item_id,
                           "fieldId": field_id, "optionId": option_id})
