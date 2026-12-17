"""`capstan gate` — a GitHub-native human gate, with no daemon to keep alive.

A comment on the issue is the whole state machine: `/approve` or `/decline` at
the start of a line, written by the authorized owner (default: the repository
owner). The latest decision from that login wins. Any other comment stays a
comment: it cannot approve, and it cannot override an owner who already decided.
Exit 0 means approved and nothing else.

The command only reads. It never posts a comment, so it can be called from a
workflow or a terminal without granting itself write access to the issue.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass

from .. import github, schema

OK, DRIFT, USAGE = 0, 1, 2

DECISION_PATTERN = re.compile(r"^\s*/(approve|decline)(?:\s|$)", re.IGNORECASE)

APPROVED, DECLINED = "approved", "declined"
PENDING, UNAUTHORIZED, ERROR = "pending", "unauthorized", "error"


@dataclass(frozen=True)
class Outcome:
    status: str
    decision: str | None
    author: str | None
    comment: dict | None

    def as_json(self, issue: int, repo: str, owner: str, error: str | None = None) -> dict:
        payload = {
            "issue": issue,
            "repo": repo,
            "owner": owner,
            "status": self.status,
            "decision": self.decision or "",
            "author": self.author,
            "url": (self.comment or {}).get("url"),
            "decided_at": (self.comment or {}).get("createdAt"),
        }
        if error is not None:
            payload["error"] = error
        return payload


def _login(comment: dict) -> str:
    author = comment.get("author")
    if isinstance(author, dict):
        author = author.get("login")
    return author.strip() if isinstance(author, str) else ""


def _decision(comment: dict) -> str | None:
    body = comment.get("body")
    if not isinstance(body, str):
        return None
    for line in body.splitlines():
        found = DECISION_PATTERN.match(line)
        if found:
            return found.group(1).lower()
    return None


def _ordered(comments: list[dict]) -> list[dict]:
    """Oldest first by createdAt; preserve gh's order when timestamps are absent."""
    indexed = list(enumerate(comments))
    ordered = sorted(indexed, key=lambda pair: (str(pair[1].get("createdAt") or ""), pair[0]))
    return [comment for _, comment in ordered]


def evaluate(comments: list[dict], owner: str) -> Outcome:
    """The latest decision from the authorized owner, or pending / unauthorized."""
    authorized = owner.strip().lstrip("@").casefold()
    decisions = [(comment, decision) for comment in _ordered(comments)
                 if (decision := _decision(comment))]
    mine = [(comment, decision) for comment, decision in decisions
            if _login(comment).casefold() == authorized]
    if mine:
        comment, decision = mine[-1]
        status = APPROVED if decision == "approve" else DECLINED
        return Outcome(status, decision, _login(comment) or None, comment)
    if decisions:
        comment, decision = decisions[-1]
        return Outcome(UNAUTHORIZED, decision, _login(comment) or None, comment)
    return Outcome(PENDING, None, None, None)


def _repo_parts(repo: str) -> tuple[str, str] | None:
    parts = repo.split("/")
    if len(parts) != 2 or not all(part.strip() for part in parts):
        return None
    return parts[0], parts[1]


def run(args: argparse.Namespace) -> int:
    try:
        spec = schema.load(args.config)
    except schema.SchemaError as error:
        print(f"gate: {error}", file=sys.stderr)
        return USAGE

    repo = args.repo or spec.repo
    if not repo:
        print("gate: no repository — pass --repo owner/repo or set it under [tracker] "
              "in capstan.toml", file=sys.stderr)
        return USAGE
    parts = _repo_parts(repo)
    if parts is None:
        print(f"gate: repo must be owner/name, got {repo!r}", file=sys.stderr)
        return USAGE
    repo_owner, _ = parts
    owner = (args.owner or repo_owner).strip().lstrip("@")
    if not owner:
        print("gate: --owner needs a GitHub login", file=sys.stderr)
        return USAGE

    try:
        comments = github.issue_comments(repo, args.issue)
    except github.GitHubError as error:
        failure = Outcome(ERROR, None, None, None)
        if args.json:
            print(json.dumps(failure.as_json(args.issue, repo, owner, error=str(error)), indent=1))
        else:
            print(f"gate: {error}", file=sys.stderr)
        return DRIFT

    outcome = evaluate(comments, owner)
    if args.json:
        print(json.dumps(outcome.as_json(args.issue, repo, owner), indent=1))
    else:
        print(_line(outcome, args.issue, repo, owner))
    return OK if outcome.status == APPROVED else DRIFT


def _line(outcome: Outcome, issue: int, repo: str, owner: str) -> str:
    subject = f"{repo}#{issue}"
    if outcome.status == APPROVED:
        return f"capstan gate — {subject} — approved by @{outcome.author} ({_url(outcome)})"
    if outcome.status == DECLINED:
        return f"capstan gate — {subject} — declined by @{outcome.author} ({_url(outcome)})"
    if outcome.status == UNAUTHORIZED:
        return (f"capstan gate — {subject} — unauthorized: latest /{outcome.decision} by "
                f"@{outcome.author or 'unknown'}; only @{owner} may decide")
    return f"capstan gate — {subject} — pending: no /approve or /decline from @{owner} yet"


def _url(outcome: Outcome) -> str:
    url = (outcome.comment or {}).get("url")
    return url if isinstance(url, str) and url else "no comment URL"
