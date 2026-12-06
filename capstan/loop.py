"""The glue: watch, judge, wake — the three steps between an event and a run.

Designed around four invariants: a candidate key that cannot double-fire, a PR
keyed on its head commit rather than `updatedAt`, a judge that caches by key,
and a wake recorded *before* the call.

Three rules shape the code:

- **Zero model calls when nothing is new.** Discovery is `gh` reads; the judge only
  runs on candidates a previous tick has not seen. A quiet tick says nothing.
- **Fail closed.** A judge that errors escalates. An unreadable repository is a
  finding, not a calm empty list. A wake whose ledger write fails is not sent.
- **The judge is a slot.** `rules` is deterministic and free, `model` is one call
  with a cost ceiling, `external` is an HTTP POST so a private judgment layer can
  be attached without touching the runner. There is no plugin registry.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from urllib.parse import urlparse
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from . import github
from .schema import DEFAULT_LOOP_STATE

WAKE, SKIP, ESCALATE = "wake", "skip", "escalate"

# The ledger's default lives in the config schema: one place, because a scheduled
# tick and a hand-run one must write to the same file or the loop wakes twice.
DEFAULT_STATE_DIR = DEFAULT_LOOP_STATE
BODY_CHARS = 6000
MAX_CANDIDATES = 12
MAX_LIVE = 2
MIN_CONFIDENCE = 0.6
CI_MAX_AGE_DAYS = 3
KEEP = 500

MODEL_URL = "https://openrouter.ai/api/v1/chat/completions"
JUDGE_KEY = "OPENROUTER_API_KEY"
ENGINE_TOKEN = "DPI_TOKEN"
MAX_TOKENS = 800

# A cheap model's published rates, used only to bound one judge call. The ceiling
# is checked before the call, on the worst case, not after it on the invoice.
PRICE_IN = 0.10 / 1_000_000
PRICE_OUT = 0.50 / 1_000_000
CEILING_USD = 0.02


@dataclass(frozen=True)
class Candidate:
    """One thing that might deserve an agent. Fields are the union of the three kinds."""

    kind: str                       # issue | pr | ci_failure
    repo: str
    number: int
    title: str = ""
    body: str = ""
    labels: tuple[str, ...] = ()
    url: str = ""
    updated: str = ""
    draft: bool = False
    head: str = ""                  # a PR's head commit
    review: str = ""                # a PR's reviewDecision
    branch: str = ""                # a CI failure's branch

    @property
    def key(self) -> str:
        """Stable across re-runs, so a tick can never fire twice for the same event.

        A PR is keyed on its head commit, not `updatedAt`: posting a review bumps
        `updatedAt`, and keying on that would review the same code every tick.
        """
        if self.kind == "pr":
            return f"{self.repo}:pr:{self.number}:{self.head or self.updated}"
        if self.kind == "ci_failure":
            return f"{self.repo}:ci:{self.number}:{self.updated}"
        return f"{self.repo}:issue:{self.number}:{self.updated}"

    def as_json(self) -> dict:
        return {"kind": self.kind, "repo": self.repo, "number": self.number,
                "title": self.title, "body": self.body, "labels": list(self.labels),
                "url": self.url, "updated": self.updated, "draft": self.draft,
                "head": self.head, "review": self.review, "branch": self.branch,
                "key": self.key}


@dataclass(frozen=True)
class Verdict:
    verdict: str
    reasons: tuple[str, ...]
    confidence: float
    cost_usd: float = 0.0
    cached: bool = False

    def as_json(self) -> dict:
        return {"verdict": self.verdict, "reasons": list(self.reasons),
                "confidence": round(self.confidence, 3),
                "cost_usd": round(self.cost_usd, 6), "cached": self.cached}


# --- state -------------------------------------------------------------------


def empty_state() -> dict:
    return {"seen": [], "verdicts": {}, "woken": {}, "mirrors": {}, "decided": {}}


def load_state(state_dir: Path) -> dict:
    path = Path(state_dir).expanduser() / "state.json"
    if path.exists():
        try:
            stored = json.loads(path.read_text())
            if isinstance(stored, dict):
                return {**empty_state(), **stored}
        except (OSError, ValueError):
            pass
    return empty_state()


def save_state(state: dict, state_dir: Path) -> None:
    directory = Path(state_dir).expanduser()
    directory.mkdir(parents=True, exist_ok=True)
    state["seen"] = state["seen"][-KEEP:]
    mirrors = state.get("mirrors") or {}
    active_keys = {k for k, m in mirrors.items() if not (m or {}).get("closed")}
    for section in ("verdicts", "woken", "mirrors", "decided"):
        items = state[section]
        if len(items) > KEEP:
            tail = dict(list(items.items())[-KEEP:])
            if section in ("woken", "mirrors"):
                preserved = {k: items[k] for k in items if k in active_keys and k not in tail}
                state[section] = {**preserved, **tail}
            else:
                state[section] = tail
    (directory / "state.json").write_text(json.dumps(state, indent=1))


def killed(state_dir: Path) -> bool:
    """The kill switch is a file. Slice 6 owns the command that writes it."""
    return (Path(state_dir).expanduser() / "KILL").exists()


# --- watch -------------------------------------------------------------------


def _issue(repo: str, item: dict) -> Candidate:
    return Candidate(
        kind="issue", repo=repo, number=int(item["number"]),
        title=item.get("title") or "",
        # The judge decides on the work, and the work lives in the body: a title
        # alone makes every well-specified issue look vague.
        body=(item.get("body") or "")[:BODY_CHARS],
        labels=tuple(label["name"] for label in item.get("labels") or [] if label.get("name")),
        url=item.get("url") or "", updated=item.get("updatedAt") or "",
    )


def _pr(repo: str, item: dict) -> Candidate:
    return Candidate(
        kind="pr", repo=repo, number=int(item["number"]),
        title=item.get("title") or "",
        body=(item.get("body") or "")[:BODY_CHARS],
        url=item.get("url") or "", updated=item.get("updatedAt") or "",
        draft=bool(item.get("isDraft")),
        head=item.get("headRefOid") or "",
        review=item.get("reviewDecision") or "",
        branch=item.get("headRefName") or "",
    )


def _fresh(created: str, now: float, days: int = CI_MAX_AGE_DAYS) -> bool:
    try:
        return datetime.fromisoformat(created.replace("Z", "+00:00")).timestamp() >= now - days * 86400
    except (ValueError, AttributeError):
        return False


def discover(repos, now: float | None = None) -> list[Candidate]:
    """Every open candidate in the allowlist. Raises GitHubError rather than lie."""
    stamp = now if now is not None else datetime.now().timestamp()
    found: list[Candidate] = []
    for repo in repos:
        issues = github.read_json(["issue", "list", "--repo", repo, "--state", "open",
                                   "--limit", "50", "--json",
                                   "number,title,updatedAt,labels,url,body"]) or []
        found += [_issue(repo, item) for item in issues if item.get("number") is not None]

        prs = github.read_json(["pr", "list", "--repo", repo, "--state", "open",
                                "--limit", "50", "--json",
                                "number,title,updatedAt,isDraft,reviewDecision,headRefName,"
                                "headRefOid,url,body"]) or []
        found += [_pr(repo, item) for item in prs if item.get("number") is not None]

        runs = github.read_json(["run", "list", "--repo", repo, "--limit", "10",
                                 "--json", "databaseId,name,conclusion,headBranch,createdAt,url"]) or []
        for run in runs:
            if run.get("conclusion") != "failure":
                continue
            created = run.get("createdAt") or ""
            # Age and branch both matter: an unfiltered list returns the ten most
            # recent runs however old, so a failure from months ago on a tag kept
            # waking triage for work that no longer exists.
            if not _fresh(created, stamp):
                continue
            branch = run.get("headBranch") or ""
            if branch not in ("main", "master") and github.pr_for_branch(repo, branch) is None:
                continue
            found.append(Candidate(
                kind="ci_failure", repo=repo, number=int(run.get("databaseId") or 0),
                title=run.get("name") or "", url=run.get("url") or "",
                updated=created, branch=branch,
            ))
    return found


def fresh(candidates: list[Candidate], state: dict) -> list[Candidate]:
    seen = set(state.get("seen") or [])
    out = [candidate for candidate in candidates if candidate.key not in seen]
    return out[:MAX_CANDIDATES]


def mark_seen(state: dict, candidates: list[Candidate]) -> None:
    """Recorded for everything discovered, so an abandoned tick does not re-judge."""
    state["seen"] = list(dict.fromkeys([*state.get("seen", []), *(c.key for c in candidates)]))


# --- judge: rules ------------------------------------------------------------

# The plan clauses from the spec, as section names an issue template can carry.
PLAN_SECTIONS = {
    "files": ("files", "touches", "changed files", "scope"),
    "rollback": ("rollback", "revert", "undo"),
}

HEADING = re.compile(r"^#{1,6}\s*(.+?)\s*$", re.MULTILINE)
CITES_ISSUE = re.compile(r"(?<!\w)#\d+")


def sections(body: str) -> set[str]:
    return {match.group(1).strip().lower() for match in HEADING.finditer(body)}


def judge_rules(candidate: Candidate, *, budget: float, mirror_label: str) -> Verdict:
    """The deterministic judge. Every clause is a fact about the candidate, not a guess.

    The spec's plan clauses, applied to what exists at wake time: the repo is in
    the allowlist, the work cites its issue, it names the files it touches, it
    defines a rollback, and the tick can afford to think about it. The plan itself
    is written by the run; what a wake decides is whether there is enough written
    down to start one.
    """
    if budget <= 0:
        return Verdict(SKIP, ("the tick's budget is spent",), 1.0)
    if mirror_label in candidate.labels:
        # A mirror is the board's record of a run. Waking on it is the loop eating itself.
        return Verdict(SKIP, (f"it carries '{mirror_label}': it is a run mirror, not work",), 1.0)

    if candidate.kind == "pr":
        if candidate.draft:
            return Verdict(SKIP, ("a draft is not ready for a run",), 1.0)
        if candidate.review == "APPROVED":
            return Verdict(SKIP, ("a person already approved it; an approving review stays human",), 1.0)
        if not candidate.head:
            return Verdict(ESCALATE, ("the pull request has no head commit to review",), 0.5)

    if candidate.kind == "ci_failure":
        if not candidate.branch:
            return Verdict(ESCALATE, ("the failing run names no branch",), 0.5)
        return Verdict(WAKE, (f"CI is failing on {candidate.branch}",), 1.0)

    body = candidate.body.strip()
    if candidate.kind != "pr" and len(body) < 80:
        # A PR's diff is its evidence; an issue's body is all a run has to go on.
        return Verdict(ESCALATE, ("there is no body to act on, only a title",), 0.5)
    if candidate.kind == "pr" and not CITES_ISSUE.search(body):
        return Verdict(ESCALATE, ("the pull request cites no issue",), 0.5)

    named = sections(body)
    missing = [role for role, names in PLAN_SECTIONS.items() if not named & set(names)]
    if missing:
        return Verdict(ESCALATE,
                       (f"the body names no {missing[0]}; a run needs to know "
                        f"what it touches and how to undo it",), 0.5)

    return Verdict(WAKE, ("the body names its files, its rollback and the issue",), 1.0)


# --- judge: model ------------------------------------------------------------

RUBRIC = """You decide whether an event deserves an autonomous agent run. You are cheap, and you are the only thing standing between an event stream and a fleet.

WAKE when the event is concrete, self-contained work an agent can start now:
- a failing CI check on a branch someone is working
- a bug report with enough detail to reproduce
- a pull request that is not a draft and asks to be reviewed

SKIP when it is not work an agent should start:
- questions, ideas, vision items, discussions
- documentation-only or cosmetic changes
- anything explicitly waiting on a person's decision
- a draft pull request

ESCALATE when it might be work but a person must scope it first:
- ambiguous or very large scope (a rewrite, a migration)
- anything touching money, publishing, credentials or an irreversible operation
- a report with no reproduction path

The `body` is the evidence and it outranks the `title`. Judge risk by what the body actually requires: isolation, a scratch target and a read-only constraint are scoping, not ambiguity.

Answer with JSON only: {"verdict":"wake|skip|escalate","reason":"<max 15 words>","confidence":0.0-1.0}
"""


def _usage_cost(usage: dict) -> float:
    return round(usage.get("prompt_tokens", 0) * PRICE_IN
                 + usage.get("completion_tokens", 0) * PRICE_OUT, 8)


def _parse_verdict(text: str) -> tuple[str, str, float]:
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        return ESCALATE, "unparseable judge output", 0.0
    verdict = str(data.get("verdict", "")).strip().lower()
    if verdict not in (WAKE, SKIP, ESCALATE):
        return ESCALATE, f"the judge answered '{verdict}'", 0.0
    reason = str(data.get("reason") or data.get("reasons") or "").strip() or "no reason given"
    try:
        confidence = max(0.0, min(1.0, float(data.get("confidence", 0.0))))
    except (TypeError, ValueError):
        confidence = 0.0
    return verdict, reason, confidence


def judge_model(candidate: Candidate, *, model: str, key: str) -> Verdict:
    """One call, fixed rubric, no personas, and a ceiling checked before it is spent."""
    evidence = candidate.as_json()
    evidence.pop("key", None)
    worst = (len(RUBRIC) + len(json.dumps(evidence))) / 3 * PRICE_IN + MAX_TOKENS * PRICE_OUT
    if worst > CEILING_USD:
        return Verdict(ESCALATE, (f"one call would cost up to ${worst:.3f}, over the "
                                  f"${CEILING_USD:.2f} ceiling",), 0.0)

    body = {
        "model": model, "max_tokens": MAX_TOKENS, "temperature": 0,
        "response_format": {"type": "json_object"},
        "messages": [{"role": "system", "content": RUBRIC},
                     {"role": "user", "content": json.dumps(evidence)}],
    }
    request = urllib.request.Request(
        MODEL_URL, data=json.dumps(body).encode(),
        headers={"Authorization": "Bearer " + key, "content-type": "application/json"},
        method="POST")
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            payload = json.loads(response.read())
    except Exception as error:  # noqa: BLE001 — a judge that errors must not wake anything
        return Verdict(ESCALATE, (f"judge error: {type(error).__name__}",), 0.0)
    text = ((payload.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
    verdict, reason, confidence = _parse_verdict(text)
    return Verdict(verdict, (reason,), confidence, _usage_cost(payload.get("usage") or {}))


# --- judge: external ---------------------------------------------------------


def judge_external(candidate: Candidate, *, url: str, key: str | None = None) -> Verdict:
    """POST the candidate to a private judgment layer. The slot, not an implementation.

    The payload carries the spec's contract — `{task, repo, diff_or_plan}` — plus
    the whole candidate, so a layer written against either shape works.
    """
    payload = {"task": f"{candidate.title}\n\n{candidate.body}".strip(),
               "repo": candidate.repo, "diff_or_plan": None,
               "candidate": candidate.as_json()}
    headers = {"content-type": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    request = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                     headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            data = json.loads(response.read())
    except Exception as error:  # noqa: BLE001 — a hook that errors must not wake anything
        return Verdict(ESCALATE, (f"the judge hook failed: {type(error).__name__}",), 0.0)
    verdict = str(data.get("verdict", "")).strip().lower()
    if verdict not in (WAKE, SKIP, ESCALATE):
        return Verdict(ESCALATE, (f"the judge hook answered '{verdict}'",), 0.0)
    reasons = data.get("reasons") or [data.get("reason") or "no reason given"]
    try:
        confidence = max(0.0, min(1.0, float(data.get("confidence", 0.0))))
    except (TypeError, ValueError):
        confidence = 0.0
    return Verdict(verdict, tuple(str(reason) for reason in reasons), confidence)


# --- judge: dispatch ---------------------------------------------------------


def judge_candidates(candidates: list[Candidate], *, config, state: dict,
                     mirror_label: str, key_lookup=None) -> tuple[list[tuple[Candidate, Verdict]], float]:
    """Judge every candidate, caching by key so a re-run costs nothing.

    `key_lookup` returns the judge's API key when the slot needs one; it is the
    secrets layer's `Secrets.get`, so the key reaches one HTTP call and nothing
    else.
    """
    out: list[tuple[Candidate, Verdict]] = []
    spent = 0.0
    for candidate in candidates:
        cached = state["verdicts"].get(candidate.key)
        if cached:
            out.append((candidate, Verdict(cached["verdict"], tuple(cached["reasons"]),
                                           cached["confidence"], 0.0, cached=True)))
            continue
        if spent >= config.budget:
            verdict = Verdict(SKIP, ("the tick's budget is spent",), 1.0)
        elif config.judge == "model":
            verdict = judge_model(candidate, model=config.judge_model,
                                  key=(key_lookup() if key_lookup else ""))
        elif config.judge == "external":
            verdict = judge_external(candidate, url=config.judge_url or "",
                                     key=key_lookup() if key_lookup else None)
        else:
            verdict = judge_rules(candidate, budget=config.budget - spent,
                                  mirror_label=mirror_label)
        spent += verdict.cost_usd
        state["verdicts"][candidate.key] = {**verdict.as_json(), "cached": False}
        out.append((candidate, verdict))
    return out, spent


def eligible(judged: list[tuple[Candidate, Verdict]], state: dict,
             *, min_confidence: float = MIN_CONFIDENCE) -> list[Candidate]:
    """What may start a run: a wake verdict, confident enough, and not already woken."""
    woken = state.get("woken") or {}
    return [candidate for candidate, verdict in judged
            if verdict.verdict == WAKE and verdict.confidence >= min_confidence
            and candidate.key not in woken]


# --- wake --------------------------------------------------------------------


@dataclass
class Engine:
    """The engine's HTTP API, as much of it as the glue needs."""

    base: str
    session: str
    token: str

    def call(self, method: str, path: str, body: dict | None = None) -> tuple[int, object]:
        request = urllib.request.Request(
            self.base + path,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Authorization": "Bearer " + self.token, "content-type": "application/json"},
            method=method)
        try:
            open_fn = (
                urllib.request.build_opener(urllib.request.ProxyHandler({})).open
                if urlparse(self.base).hostname in ("127.0.0.1", "localhost", "::1")
                else urllib.request.urlopen
            )
            with open_fn(request, timeout=30) as response:
                return response.status, json.loads(response.read() or b"null")
        except urllib.error.HTTPError as error:
            detail = error.read().decode(errors="ignore")[:400]
            return error.code, detail
        except Exception as error:  # noqa: BLE001 — an engine that is not there is a finding
            return 0, f"{type(error).__name__}: {error}"

    def live_runs(self) -> int | None:
        """Runs actually working. A run parked at a human gate can wait all night."""
        status, tasks = self.call("GET", f"/v1/sessions/{self.session}/tasks?status=live")
        if status != 200 or not isinstance(tasks, list):
            return None
        return sum(1 for task in tasks
                   if str(task.get("kind", "")).startswith("demo.job.")
                   and (task.get("state") or {}).get("status") == "running")

    def runs(self) -> dict[str, dict] | None:
        status, document = self.call("GET", f"/v1/sessions/{self.session}/agents/main/docs/demo.job-runs")
        if status != 200 or not isinstance(document, dict):
            return None
        return ((document.get("value") or {}).get("items")) or {}

    def start(self, job: str, payload: dict | None = None) -> tuple[int, object]:
        return self.call("POST", f"/v1/sessions/{self.session}/agents/main/demo/jobs",
                         {"job": job, "input": payload or {}})

    def approval(self, task: int, approved: bool) -> tuple[int, object]:
        """The engine's gate. This is the only surface a parked run accepts a decision on."""
        return self.call("POST", f"/v1/sessions/{self.session}/agents/main/demo/jobs/{task}/approval",
                         {"approved": approved})


def wake(candidate: Candidate, engine: Engine, *, job: str, state: dict) -> str:
    """Start one engine job, once. Recorded before the call: a crash must not double-fire."""
    record = {"job": job, "session": engine.session, "repo": candidate.repo,
              "number": candidate.number, "title": candidate.title,
              "at": datetime.now().timestamp(), "taskId": None}
    state["woken"][candidate.key] = record
    status, body = engine.start(job)
    if status != 201:
        record["error"] = f"{status}: {body}"
        return f"could not wake {job} for {candidate.repo}#{candidate.number} ({status}: {body})"
    record["taskId"] = (body or {}).get("taskId") if isinstance(body, dict) else None
    return f"woke {job} for {candidate.repo}#{candidate.number} (task {record['taskId']})"


# --- the gate ----------------------------------------------------------------

GATE_WORDS = {"approve": True, "decline": False}


@dataclass(frozen=True)
class Gate:
    """A run parked at an approval gate, and the mirror a person reads it on."""

    task: int
    key: str
    repo: str
    number: int
    title: str
    phase: str
    mirror: int | None

    def as_json(self) -> dict:
        return {"task": self.task, "repo": self.repo, "number": self.number,
                "title": self.title, "phase": self.phase, "mirror": self.mirror}


@dataclass(frozen=True)
class Decision:
    """One `/approve` or `/decline`, and whether it came from the person who owns the board."""

    approved: bool
    marker: str
    by: str
    allowed: bool


def parked(state: dict, runs: dict | None) -> list[Gate]:
    """Every run this loop woke that is now waiting for a person.

    Read from the engine's own runs, joined to the mirror recorded for each wake —
    the ledger is the only thing that can say which issue is this run's surface.
    """
    found: list[Gate] = []
    for key, record in (state.get("woken") or {}).items():
        task = record.get("taskId")
        if not task:
            continue
        run = (runs or {}).get(str(task))
        if not run:
            continue
        if run.get("status") != "waiting" and run.get("approval") != "pending":
            continue
        mirror = (state.get("mirrors") or {}).get(key) or {}
        found.append(Gate(task=int(task), key=key, repo=record.get("repo", ""),
                          number=int(record.get("number") or 0), title=record.get("title", ""),
                          phase=str(run.get("phase") or ""),
                          mirror=mirror.get("number")))
    return found


def decision_in(comments: list[dict], owner: str) -> Decision | None:
    """The newest decision comment, and whether its author may make it.

    Anybody can comment on a public issue, so the author is checked against the
    board's owner. The newest decision comment wins even when it is not the
    owner's: falling back to an older one would replay a decision the person may
    already have changed their mind about.
    """
    for comment in reversed(comments or []):
        body = str(comment.get("body") or "").strip()
        token = body.split()[0].lower().rstrip(":,.!") if body else ""
        if not token.startswith("/"):
            continue
        word = token[1:]
        if word not in GATE_WORDS:
            continue
        by = str(((comment.get("author") or {}).get("login")) or "")
        marker = str(comment.get("url") or comment.get("createdAt") or word)
        return Decision(GATE_WORDS[word], marker, by,
                        bool(owner) and by.lower() == owner.lower())
    return None


def decide(state: dict, *, engine: Engine, owner: str, repo: str,
           commit: bool = False, log=lambda line: None) -> list[str]:
    """Apply a decision a person wrote on the mirror. Once, and only from the owner.

    This is what makes the acceptance true in GitHub rather than beside it: the
    gate stays in the engine, the decision is written where the person already is,
    and this reads it back. A decision that has already been applied is skipped by
    its comment, so a tick cannot approve the same run twice.
    """
    runs = engine.runs()
    if runs is None:
        return []  # the board sync reports an engine that does not answer
    findings: list[str] = []
    decided = state.setdefault("decided", {})

    for gate in parked(state, runs):
        if not gate.mirror:
            continue  # no mirror, no place a person could have written a decision
        decision = decision_in(github.issue_comments(repo, gate.mirror), owner)
        if decision is None:
            continue
        if not decision.allowed:
            findings.append(f"ignored a /{'approve' if decision.approved else 'decline'} on "
                            f"mirror #{gate.mirror} from '{decision.by or 'unknown'}': the "
                            f"decision has to come from {owner}")
            continue
        if (decided.get(gate.key) or {}).get("marker") == decision.marker:
            continue
        if not commit:
            log(f"    would {'approve' if decision.approved else 'decline'}: run #{gate.task} "
                f"via mirror #{gate.mirror}")
            continue
        status, body = engine.approval(gate.task, decision.approved)
        if not 200 <= int(status) < 300:
            findings.append(f"the engine refused the decision on run #{gate.task}: {status} {body}")
            continue
        decided[gate.key] = {"task": gate.task, "approved": decision.approved,
                             "marker": decision.marker, "at": datetime.now().timestamp()}
        log(f"    {'approved' if decision.approved else 'declined'}: run #{gate.task} "
            f"(mirror #{gate.mirror})")
    return findings


# --- re-entry ----------------------------------------------------------------




def model_of(value: str) -> tuple[str, str]:
    provider, _, model_id = value.partition("/")
    return provider, model_id


def ensure_session(engine: Engine, *, cwd: str, model: str) -> str | None:
    """Create the session the loop wakes into, once. Idempotent by name.

    A wake needs a session, and the engine requires a model to create one. The
    model is the one install-time decision a stranger must make, so it lives in
    `[loop] model` rather than in a prompt.
    """
    status, _ = engine.call("GET", f"/v1/sessions/{engine.session}")
    if status == 200:
        return None
    if status not in (0, 404):
        return f"could not read session '{engine.session}' ({status})"
    if status == 0:
        return f"the engine is not answering at {engine.base}"
    provider, model_id = model_of(model)
    status, body = engine.call("POST", "/v1/sessions",
                               {"name": engine.session, "cwd": str(cwd),
                                "model": {"provider": provider, "modelId": model_id}})
    if status != 201:
        return f"could not create session '{engine.session}' ({status}: {body})"
    return f"created session '{engine.session}' with {model}"


def status(config, engine: Engine) -> list[str]:
    """Is the loop wired? Reads only, and every claim it makes is checked."""
    findings: list[str] = []
    if not config.repos:
        findings.append("[loop] names no repos; the watcher has nothing to look at")
    if not (Path(config.workspace).expanduser().is_dir()):
        findings.append(f"workspace {config.workspace} is not a directory")
    status_code, body = engine.call("GET", f"/v1/sessions/{engine.session}")
    if status_code == 0:
        findings.append(f"the engine is not answering at {engine.base}; start it, then re-run")
    elif status_code != 200:
        findings.append(f"the engine has no session '{engine.session}' ({status_code})")
    return findings
