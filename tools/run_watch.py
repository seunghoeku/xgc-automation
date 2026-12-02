"""Run watch: turn queue departures into a short list a bot has to judge.

``queue_watch`` already polls every machine from a local timer and records
which jobs left the queue (``recent_finished`` in its per-machine cache). That
answers "what happened" for nothing. This module answers the next question,
"does a human need to hear about it, and how soon", and it does that without a
model wherever a rule can decide:

- **quiet** -- expected and needs nobody: a completed dryrun, a completed or
  timed-out job whose chained restart is already queued.
- **digest** -- worth one line in the morning summary: a chain that finished
  or stopped at the wall clock with no successor (``interrupted``, restart to
  continue -- never ``failed``, AGENTS.md data principles), a cancelled job, a
  job that left the queue without ever running, any dev (``d``-series) or
  hand-named job that failed.
- **urgent** -- a production (``n``-series) job that failed while running, or
  whose dryrun rejected the input. These wake the bot.

The bot is an Orca automation whose ``--precheck`` is ``xgc-run-watch
precheck``. A precheck exit of 0 starts the run; anything else skips it, so a
quiet ten-minute tick costs no tokens at all. The run itself reads one bounded
digest (``show``), judges it, and acknowledges the batch (``ack``). Per-job
evidence -- the matching scheduler log files, a keyword grep and a short tail
-- is gathered here over the existing ssh session, so the bot needs no shell
access to the machines and never reads more than a few kilobytes per job.

Read-only against the machines, like ``queue_watch``: it lists a run
directory and reads the tail of its job logs. It never submits, cancels, or
writes remote files. The only catalog write is ``ack --note``, which appends
one dated line to a simulation's ``ai_note``.

State lives under ``.cache/run-watch/`` (``paths.CACHE_DIR``). Deleting it
starts over; events older than ``MAX_EVENT_AGE`` on first sight are filed as
quiet so a fresh start does not replay the past.
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterator, Sequence

from . import catalog_sync
from . import machines as machine_config
from . import queue_watch
from . import scheduler as sched
from . import simulation_catalog as catalog
from . import ssh
from tools import paths

STATE_DIR = paths.CACHE_DIR / "run-watch"

QUIET, DIGEST, URGENT = "quiet", "digest", "urgent"
TIERS = (QUIET, DIGEST, URGENT)

# An event first seen this long after its job left the queue is history, not
# news: filed quiet. Covers the first run and a watcher that was off for days.
MAX_EVENT_AGE = timedelta(hours=24)

# queue_watch keeps the outcome "unknown" while scheduler accounting lags and
# retries it. Past this, report what is known rather than wait forever.
UNKNOWN_GRACE = timedelta(hours=2)

# A queue_watch snapshot older than this means the watcher is blind to that
# machine; the digest says so.
WATCHER_STALE = timedelta(minutes=30)

# Bot runs that never acknowledged their batch. After this many, the event is
# demoted to the digest so a broken bot cannot re-fire every ten minutes.
MAX_ATTEMPTS = 2

# Bounds on what is gathered per job (AGENTS.md data principles: read tails,
# never whole logs) and per precheck (ssh time).
LOG_FILES_PER_JOB = 4
LOG_GREP_LINES = 15
LOG_TAIL_LINES = 40
LOG_TAIL_BYTES = 1800
LOG_GREP_SCAN_BYTES = 2_000_000
LOG_LINE_WIDTH = 240
LOG_FETCHES_PER_PRECHECK = 6
LOG_FETCH_TIMEOUT = 45.0
AI_NOTE_HEAD = 600

# n717au, d0584po, xgc-n724au-dryrun -> the simulation id.
SIM_ID_RE = re.compile(r"(?<![a-z0-9])([nd]\d{3,5}[a-z]{2})(?![a-z0-9])")

# Keyword -> tag. Order matters only for display. Patterns match what the
# scheduler or runtime prints, not words that also appear in the echoed input
# (an XGC .out repeats the namelist, comments included: "-max_walltime 700").
LOG_TAGS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("walltime", re.compile(
        r"job killed: walltime|walltime \d+ exceeded|due to time limit|"
        r"time limit exceeded|cancelled at .* due to time", re.I)),
    ("input", re.compile(r"namelist|invalid reference to variable", re.I)),
    ("nan", re.compile(r"\bnan\b|not a number", re.I)),
    ("memory", re.compile(r"out of memory|\boom\b|oom-kill|cannot allocate|bad_alloc", re.I)),
    ("crash", re.compile(r"segmentation fault|sigsegv|bus error|core dumped|signal 11\b", re.I)),
    ("kokkos", re.compile(r"kokkos.*(abort|error|fail)", re.I)),
    ("missing-file", re.compile(r"no such file|cannot open|could not open", re.I)),
    ("killed", re.compile(r"\bkilled\b|sigkill|signal 9\b", re.I)),
    ("network", re.compile(r"\blibfabric\b|\bcxi\b.*error|fabric error|\bofi\b.*error", re.I)),
)
GREP_PATTERN = (
    "nan|error|abort|assert|segmentation|sigsegv|bus error|core dump|"
    "out of memory|oom|bad_alloc|killed|walltime|time limit|namelist|"
    "no such file|cannot open|fabric|diverg|signal"
)
# How many grep matches to scan before de-duplication: thousands of ranks
# print the same line, and only distinct lines are worth reading.
LOG_GREP_RAW = 400

# Runs on the machine: find this job's scheduler logs in its directory, then
# for each print the distinct lines of a keyword grep over the last few MB
# (line numbers dropped for the comparison) and a short tail. Markers
# (@@) keep parsing trivial; filenames are matched on the job number as a
# whole token (slurm-123.out, n649po.o123, n649po.e123).
_REMOTE_SCRIPT = r"""
dir="$1"; id="$2"; pat="$3"; nfiles="$4"; ngrep="$5"; ntail="$6"; scan="$7"; width="$8"; raw="$9"
cd "$dir" 2>/dev/null || { echo "@@NODIR"; exit 0; }
found=0
for f in $(ls -1t 2>/dev/null | grep -E "(^|[^0-9])${id}([^0-9]|$)" | head -n "$nfiles"); do
  [ -f "$f" ] || continue
  found=1
  echo "@@FILE $f $(wc -c < "$f")"
  echo "@@GREP"
  tail -c "$scan" "$f" | grep -a -n -i -m "$raw" -E "$pat" | cut -c1-"$width" \
    | awk '{k=substr($0, index($0, ":") + 1)} !seen[k]++' | head -n "$ngrep"
  echo "@@TAIL"
  tail -n "$ntail" "$f" | cut -c1-"$width"
done
[ "$found" = 1 ] || echo "@@NOFILES"
"""


class RunWatchError(RuntimeError):
    """The run-watch state could not be read or updated."""


# ---------------------------------------------------------------------------
# small helpers


def _now() -> datetime:
    return datetime.now().astimezone()


def _parse_time(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.astimezone()


def _short_time(value: Any) -> str:
    moment = _parse_time(value)
    return moment.strftime("%m-%d %H:%M") if moment else "?"


def simulation_id_of(job: dict[str, Any]) -> str | None:
    """The simulation a job belongs to, from its name or directory."""
    for field in ("name", "work_dir"):
        text = str(job.get(field) or "").lower()
        if field == "work_dir":
            text = text.rstrip("/").rsplit("/", 1)[-1]
        match = SIM_ID_RE.search(text)
        if match:
            return match.group(1)
    return None


def series_of(simulation_id: str | None) -> str:
    if not simulation_id:
        return "hand"
    return "production" if simulation_id.startswith("n") else "dev"


def is_dryrun(job: dict[str, Any]) -> bool:
    return "dryrun" in str(job.get("name") or "").lower()


def _elapsed_seconds(value: Any) -> int:
    """'1-02:03:04', '02:03:04', '3:04' -> seconds; '' or junk -> 0."""
    text = str(value or "").strip()
    if not text:
        return 0
    days = 0
    if "-" in text:
        head, text = text.split("-", 1)
        days = int(head) if head.isdigit() else 0
    try:
        parts = [int(p) for p in text.split(":")]
    except ValueError:
        return 0
    seconds = 0
    for part in parts:
        seconds = seconds * 60 + part
    return days * 86400 + seconds


# ---------------------------------------------------------------------------
# state


def state_file() -> Path:
    return STATE_DIR / "state.json"


def empty_state() -> dict[str, Any]:
    return {"seen": {}, "events": {}, "last_digest_at": None, "watcher": {}}


def load_state(path: Path | None = None) -> dict[str, Any]:
    path = path or state_file()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return empty_state()
    except (OSError, json.JSONDecodeError) as error:
        raise RunWatchError(f"cannot read {path}: {error}") from error
    state = empty_state()
    if isinstance(data, dict):
        state.update(data)
    return state


def save_state(state: dict[str, Any], path: Path | None = None) -> None:
    path = path or state_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8",
                                     dir=path.parent, delete=False) as out:
        temporary = Path(out.name)
        try:
            json.dump(state, out, indent=1, sort_keys=True)
            out.close()
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


@contextlib.contextmanager
def locked(path: Path | None = None) -> Iterator[None]:
    """One writer at a time: the two automations can tick together."""
    lock_path = (path or state_file()).with_suffix(".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


# ---------------------------------------------------------------------------
# detection


def _event(machine: str, job: dict[str, Any], *, state: str, exit_code: Any,
           left_at: str, source: str) -> dict[str, Any]:
    simulation_id = simulation_id_of(job)
    return {
        "key": f"{machine}:{job.get('job_id')}",
        "machine": machine,
        "job_id": job.get("job_id"),
        "display_id": job.get("display_id") or str(job.get("job_id", "")).split(".")[0],
        "name": job.get("name"),
        "simulation_id": simulation_id,
        "series": series_of(simulation_id),
        "dryrun": is_dryrun(job),
        "state": state,
        "exit_code": exit_code,
        "nodes": job.get("nodes"),
        "time_limit": job.get("time_limit"),
        "elapsed": job.get("elapsed"),
        "work_dir": job.get("work_dir"),
        "left_queue_at": left_at,
        "source": source,
        "tier": None,
        "reason": None,
        "log": None,
        "status": "new",
        "attempts": 0,
        "batches": [],
    }


def detect(state: dict[str, Any], caches: dict[str, dict[str, Any]],
           *, now: datetime | None = None) -> list[dict[str, Any]]:
    """New departures across machines, from queue_watch snapshots.

    Two sources: ``recent_finished`` (with the scheduler's final state), and
    jobs this module saw queued last time that are now in neither the queue
    nor that history -- queue_watch keeps only a few departures per machine,
    so a burst can push one out before it is read here.
    """
    now = now or _now()
    events = state["events"]
    found: list[dict[str, Any]] = []
    for machine, cache in caches.items():
        if not cache:
            continue
        current: dict[str, Any] = cache.get("jobs") or {}
        recent = cache.get("recent_finished") or []
        recent_ids = {j.get("job_id") for j in recent}
        waiting: dict[str, Any] = {}
        for job in recent:
            key = f"{machine}:{job.get('job_id')}"
            if key in events:
                continue
            outcome = job.get("state") or sched.UNKNOWN
            left_at = job.get("left_queue_at") or now.isoformat()
            left = _parse_time(left_at) or now
            if outcome not in sched.TERMINAL_STATES and now - left < UNKNOWN_GRACE:
                # Accounting still catching up; queue_watch retries. Keep it
                # in ``seen`` so it is caught even if it falls out of history.
                waiting[job["job_id"]] = job
                continue
            found.append(_event(machine, job, state=outcome,
                                exit_code=job.get("exit_code"),
                                left_at=left_at, source="queue_watch"))
        seen: dict[str, Any] = state["seen"].get(machine) or {}
        for job_id, job in seen.items():
            key = f"{machine}:{job_id}"
            if job_id in current or job_id in recent_ids or key in events:
                continue
            found.append(_event(machine, job, state=sched.UNKNOWN, exit_code=None,
                                left_at=(job.get("left_queue_at") or cache.get("polled_at")
                                         or now.isoformat()),
                                source="overflow"))
        state["seen"][machine] = {**current, **waiting}
    return found


def successor_queued(event: dict[str, Any], caches: dict[str, dict[str, Any]]) -> bool:
    """A later job of the same simulation is in the queue (chained restart)."""
    jobs = (caches.get(event["machine"]) or {}).get("jobs") or {}
    display = str(event.get("display_id") or "")
    for job_id, job in jobs.items():
        if job_id == event.get("job_id") or is_dryrun(job):
            continue
        if display and display in str(job.get("reason") or ""):
            return True
        sim = event.get("simulation_id")
        if sim and simulation_id_of(job) == sim:
            return True
    return False


def classify(event: dict[str, Any], caches: dict[str, dict[str, Any]],
             *, now: datetime | None = None) -> tuple[str, str]:
    """(tier, reason) by rule. The log, when fetched, refines failures."""
    now = now or _now()
    left = _parse_time(event.get("left_queue_at")) or now
    if now - left > MAX_EVENT_AGE:
        return QUIET, "old on first sight"

    state = event["state"]
    log = event.get("log") or {}
    tags = set(log.get("tags") or [])
    has_successor = successor_queued(event, caches)

    if state in (sched.FAILED, sched.UNKNOWN) and "walltime" in tags:
        state = sched.TIMEOUT  # PBS reports some wall-clock kills as failures

    if event["dryrun"]:
        if state == sched.COMPLETED:
            return QUIET, "dryrun passed"
        if event["series"] == "production" and state in (sched.FAILED, sched.UNKNOWN):
            return URGENT, "dryrun of a production run did not pass"
        return DIGEST, f"dryrun {state}"

    if state == sched.COMPLETED:
        if has_successor:
            return QUIET, "completed; restart already queued"
        return DIGEST, "completed; no further job queued"
    if state == sched.TIMEOUT:
        if has_successor:
            return QUIET, "hit wall clock; restart already queued"
        return DIGEST, "interrupted at wall clock; restart to continue"
    if state == sched.CANCELLED:
        return DIGEST, "cancelled"

    # failed or unknown
    if log.get("status") == "no-files":
        return DIGEST, "left the queue without running (no job log)"
    if log.get("status") == "no-dir":
        return DIGEST, "run directory not found"
    if event["series"] == "production":
        if state == sched.UNKNOWN:
            return URGENT, "outcome unknown; scheduler accounting has no answer"
        return URGENT, "failed while running"
    return DIGEST, f"{event['series']} job {state}"


# ---------------------------------------------------------------------------
# evidence from the machine


def parse_remote_log(stdout: str) -> dict[str, Any]:
    if "@@NODIR" in stdout:
        return {"status": "no-dir", "files": [], "tags": []}
    if "@@NOFILES" in stdout:
        return {"status": "no-files", "files": [], "tags": []}
    files: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    section = None
    for line in stdout.splitlines():
        if line.startswith("@@FILE "):
            parts = line.split()
            current = {"name": parts[1] if len(parts) > 1 else "?",
                       "bytes": int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else None,
                       "grep": [], "tail": []}
            files.append(current)
            section = None
        elif line == "@@GREP":
            section = "grep"
        elif line == "@@TAIL":
            section = "tail"
        elif current is not None and section:
            current[section].append(line)
    tags: list[str] = []
    for file in files:
        text = "\n".join(file["grep"] + file["tail"])
        for tag, pattern in LOG_TAGS:
            if tag not in tags and pattern.search(text):
                tags.append(tag)
        tail = "\n".join(file["tail"])
        file["tail"] = tail[-LOG_TAIL_BYTES:].splitlines()
    return {"status": "ok", "files": files, "tags": tags}


def fetch_log(event: dict[str, Any]) -> dict[str, Any]:
    """Bounded evidence for one job: its log files' grep and tail."""
    work_dir = event.get("work_dir")
    if not work_dir:
        return {"status": "unavailable", "detail": "no working directory recorded",
                "files": [], "tags": []}
    try:
        cfg = machine_config.get_machine(event["machine"])
        target = ssh.host_for(cfg)
        result = ssh.run(
            target,
            ["bash", "-c", _REMOTE_SCRIPT, "run-watch", str(work_dir),
             str(event["display_id"]), GREP_PATTERN, str(LOG_FILES_PER_JOB),
             str(LOG_GREP_LINES), str(LOG_TAIL_LINES), str(LOG_GREP_SCAN_BYTES),
             str(LOG_LINE_WIDTH), str(LOG_GREP_RAW)],
            timeout=LOG_FETCH_TIMEOUT,
        )
    except (KeyError, ssh.SSHError) as error:
        return {"status": "unavailable", "detail": str(error)[:300], "files": [], "tags": []}
    if not result.ok:
        return {"status": "unavailable",
                "detail": (result.stderr or result.stdout).strip()[:300],
                "files": [], "tags": []}
    return parse_remote_log(result.stdout)


def needs_log(event: dict[str, Any], *, now: datetime | None = None) -> bool:
    now = now or _now()
    left = _parse_time(event.get("left_queue_at")) or now
    if now - left > MAX_EVENT_AGE:
        return False
    return event["state"] in (sched.FAILED, sched.UNKNOWN)


# ---------------------------------------------------------------------------
# precheck / show / ack


def read_caches(machines: Sequence[str]) -> dict[str, dict[str, Any]]:
    return {m: queue_watch.load_state(queue_watch.state_path(m)) for m in machines}


def watcher_health(caches: dict[str, dict[str, Any]], *,
                   now: datetime | None = None) -> dict[str, str]:
    """Machines whose queue_watch snapshot is stale or missing."""
    now = now or _now()
    health: dict[str, str] = {}
    for machine, cache in caches.items():
        # Blindness matters only where something was last seen queued; an
        # idle or never-configured machine going unpolled is not news.
        if not cache or not cache.get("jobs"):
            continue
        polled = _parse_time(cache.get("polled_at"))
        if polled is None or now - polled > WATCHER_STALE:
            detail = f"{len(cache['jobs'])} job(s) as of {_short_time(cache.get('polled_at'))}"
            if cache.get("detail"):
                detail += f"; {str(cache['detail'])[:160]}"
            health[machine] = detail
    return health


def scan(state: dict[str, Any], caches: dict[str, dict[str, Any]], *,
         fetch: Any = None, now: datetime | None = None) -> list[dict[str, Any]]:
    """Detect, gather evidence, classify, and file new events into ``state``."""
    now = now or _now()
    fetch = fetch or fetch_log
    new = detect(state, caches, now=now)
    fetched = 0
    for event in new:
        if needs_log(event, now=now):
            if fetched < LOG_FETCHES_PER_PRECHECK:
                event["log"] = fetch(event)
                fetched += 1
            else:
                event["log"] = {"status": "deferred", "files": [], "tags": [],
                                "detail": "too many jobs this tick; not fetched"}
        event["tier"], event["reason"] = classify(event, caches, now=now)
        event["detected_at"] = now.isoformat()
        event["status"] = "done" if event["tier"] == QUIET else "pending"
        state["events"][event["key"]] = event
    for event in state["events"].values():
        if (event["tier"] == URGENT and event["status"] == "pending"
                and event["attempts"] >= MAX_ATTEMPTS):
            event["tier"] = DIGEST
            event["reason"] += f" (bot did not acknowledge after {MAX_ATTEMPTS} runs)"
    state["watcher"] = watcher_health(caches, now=now)
    return new


def pending(state: dict[str, Any], tier: str) -> list[dict[str, Any]]:
    rows = [e for e in state["events"].values()
            if e["tier"] == tier and e["status"] == "pending"]
    return sorted(rows, key=lambda e: e.get("left_queue_at") or "")


def prune(state: dict[str, Any], *, now: datetime | None = None,
          keep: timedelta = timedelta(days=14)) -> None:
    now = now or _now()
    for key in list(state["events"]):
        event = state["events"][key]
        detected = _parse_time(event.get("detected_at")) or now
        if event["status"] == "done" and now - detected > keep:
            del state["events"][key]


def _catalog_lines(simulation_id: str | None) -> list[str]:
    if not simulation_id:
        return ["catalog: no simulation id in job name or directory (hand-named job)"]
    try:
        record = catalog.find_record(simulation_id)
    except Exception as error:  # a broken record must not hide the event
        return [f"catalog: unreadable ({error})"]
    if not record:
        return [f"catalog: no record for {simulation_id}"]
    lines = [f"catalog: {simulation_id} status={record.get('status')} "
             f"kind={record.get('kind')} runs={len(record.get('runs') or [])}"]
    note = str(record.get("ai_note") or "").strip()
    if note:
        head = note[:AI_NOTE_HEAD]
        more = " [...]" if len(note) > AI_NOTE_HEAD else ""
        lines.append("ai_note (head):")
        lines.extend("  " + line for line in (head + more).splitlines())
    return lines


def render_event(event: dict[str, Any], *, full: bool) -> list[str]:
    ident = event.get("simulation_id") or event.get("name") or "?"
    code = f" exit {event['exit_code']}" if event.get("exit_code") not in (None, "") else ""
    head = (f"## {ident} · {event['machine']} · job {event['display_id']}"
            f" · {event['state']}{code}")
    if not full:
        return [f"- {ident} ({event['machine']} {event['display_id']}): "
                f"{event['reason']}; left queue {_short_time(event.get('left_queue_at'))}"]
    lines = [head,
             f"rule: {event['reason']}",
             f"name {event.get('name')}, {event.get('nodes')} node(s), limit "
             f"{event.get('time_limit') or '?'}, last elapsed seen "
             f"{event.get('elapsed') or '-'}, left queue "
             f"{_short_time(event.get('left_queue_at'))}",
             f"work_dir: {event.get('work_dir') or '?'}"]
    lines.extend(_catalog_lines(event.get("simulation_id")))
    log = event.get("log") or {}
    if log:
        status = log.get("status")
        if status != "ok":
            lines.append(f"log: {status}" + (f" -- {log['detail']}" if log.get("detail") else ""))
        else:
            lines.append(f"log tags: {', '.join(log.get('tags') or []) or 'none'}")
            for file in log.get("files") or []:
                lines.append(f"### {file['name']} ({file.get('bytes')} bytes)")
                if file.get("grep"):
                    lines.append("grep, distinct lines (numbers count from the scanned tail):")
                    lines.extend("  " + l for l in file["grep"])
                lines.append("tail:")
                lines.extend("  " + l for l in file.get("tail") or [])
    return lines


def render(state: dict[str, Any], tier: str, batch: str,
           events: list[dict[str, Any]], *, now: datetime | None = None) -> str:
    now = now or _now()
    out = [f"# run-watch {tier} batch {batch} ({len(events)} event(s))"]
    if tier == URGENT:
        for event in events:
            out.append("")
            out.extend(render_event(event, full=True))
    else:
        since = _parse_time(state.get("last_digest_at")) or (now - timedelta(days=1))
        out.append(f"since {since.strftime('%m-%d %H:%M')}")
        if events:
            out.append("")
            out.append("needs a look:")
            for event in events:
                out.extend(render_event(event, full=False))
        recap = [e for e in state["events"].values()
                 if e["tier"] in (URGENT, QUIET) and e["status"] == "done"
                 and (_parse_time(e.get("detected_at")) or now) > since
                 and e.get("reason") != "old on first sight"]
        if recap:
            out.append("")
            out.append("already handled (urgent runs, or quiet by rule):")
            for event in sorted(recap, key=lambda e: e.get("left_queue_at") or ""):
                out.extend(render_event(event, full=False))
        if state.get("watcher"):
            out.append("")
            out.append("watcher blind (refresh credentials on these):")
            for machine, detail in sorted(state["watcher"].items()):
                out.append(f"- {machine}: {detail}")
    return "\n".join(out)


def take_batch(state: dict[str, Any], tier: str, *,
               now: datetime | None = None) -> tuple[str, list[dict[str, Any]]]:
    now = now or _now()
    events = pending(state, tier)
    batch = f"{now.strftime('%Y%m%dT%H%M%S')}-{tier}"
    for event in events:
        event["attempts"] += 1
        event["batches"].append(batch)
    return batch, events


def acknowledge(state: dict[str, Any], batch: str, *,
                now: datetime | None = None) -> list[dict[str, Any]]:
    now = now or _now()
    done = [e for e in state["events"].values()
            if batch in (e.get("batches") or []) and e["status"] == "pending"]
    for event in done:
        event["status"] = "done"
        event["acked_at"] = now.isoformat()
    if batch.endswith(f"-{DIGEST}"):
        state["last_digest_at"] = now.isoformat()
    return done


RUN_WATCH_HEADING = "RUN-WATCH:"


def append_line(note: str, line: str) -> str:
    """Add one bullet under the RUN-WATCH section at the end of an ai_note."""
    note = note.rstrip()
    bullet = f"- {line}"
    if f"\n{RUN_WATCH_HEADING}\n" in f"\n{note}\n":
        return f"{note}\n{bullet}"
    joiner = "\n" if note else ""
    return f"{note}{joiner}{RUN_WATCH_HEADING}\n{bullet}"


@catalog_sync.synced(lambda result, **k: f"run-watch note {k.get('record_id', '')}")
def append_ai_note(record_id: str, line: str, *,
                   catalog_dir: Path | None = None) -> dict[str, Any]:
    record = catalog.read_record(record_id, catalog_dir=catalog_dir)
    text = append_line(str(record.get("ai_note") or ""), line)
    return catalog.set_ai_note(record_id, text, catalog_dir=catalog_dir)


# ---------------------------------------------------------------------------
# CLI


def _cmd_precheck(args: argparse.Namespace) -> int:
    machines = args.machine or machine_config.machine_names()
    with locked():
        state = load_state()
        caches = read_caches(machines)
        new = scan(state, caches)
        prune(state)
        save_state(state)
    waiting = pending(state, args.tier)
    counts = {t: sum(1 for e in new if e["tier"] == t) for t in TIERS}
    print(f"run-watch: {len(new)} new ({counts[URGENT]} urgent, {counts[DIGEST]} digest, "
          f"{counts[QUIET]} quiet); {len(waiting)} {args.tier} pending")
    return 0 if waiting else 1


def _cmd_show(args: argparse.Namespace) -> int:
    with locked():
        state = load_state()
        batch, events = take_batch(state, args.tier)
        if events or args.tier == DIGEST:
            save_state(state)
    print(render(state, args.tier, batch, events))
    if not events and args.tier == URGENT:
        print("\nnothing pending")
    return 0


def _parse_notes(values: Sequence[str]) -> list[tuple[str, str]]:
    notes = []
    for value in values:
        record_id, sep, text = value.partition("=")
        if not sep or not record_id.strip() or not text.strip():
            raise SystemExit(f"--note expects SIMULATION_ID=TEXT, got {value!r}")
        notes.append((record_id.strip(), text.strip()[:300]))
    return notes


def _cmd_ack(args: argparse.Namespace) -> int:
    notes = _parse_notes(args.note or [])
    with locked():
        state = load_state()
        done = acknowledge(state, args.batch)
        save_state(state)
    print(f"run-watch: acknowledged {len(done)} event(s) in {args.batch}")
    today = _now().strftime("%Y-%m-%d")
    status = 0
    for record_id, text in notes:
        try:
            append_ai_note(record_id, f"{today} {text}")
            print(f"  ai_note {record_id}: appended")
        except Exception as error:
            print(f"  ai_note {record_id}: not written ({error})", file=sys.stderr)
            status = 1
    return status


def _cmd_status(args: argparse.Namespace) -> int:
    state = load_state()
    rows = sorted(state["events"].values(), key=lambda e: e.get("left_queue_at") or "",
                  reverse=True)[: args.limit]
    if args.json:
        print(json.dumps(rows, indent=1, default=str))
        return 0
    for e in rows:
        print(f"{_short_time(e.get('left_queue_at'))}  {e['tier']:<6} {e['status']:<7} "
              f"{e['machine']:<10} {e['display_id']:<10} "
              f"{e.get('simulation_id') or e.get('name') or '?':<20} {e['state']:<9} "
              f"{e['reason']}")
    if state.get("watcher"):
        print("watcher blind: " + ", ".join(f"{m} ({d})" for m, d in state["watcher"].items()))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="xgc-run-watch",
        description="Triage finished jobs from queue_watch for the run-watch bot "
                    "(docs/run-watch.md).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    pre = sub.add_parser("precheck", help="scan for new departures; exit 0 if TIER has "
                                          "pending events (Orca automation --precheck)")
    pre.add_argument("--tier", choices=(URGENT, DIGEST), default=URGENT)
    pre.add_argument("--machine", action="append",
                     help="limit to this machine; repeatable (default: all configured)")
    pre.set_defaults(func=_cmd_precheck)

    show = sub.add_parser("show", help="print pending events of TIER as one batch")
    show.add_argument("--tier", choices=(URGENT, DIGEST), default=URGENT)
    show.set_defaults(func=_cmd_show)

    ack = sub.add_parser("ack", help="mark a batch handled; optionally note simulations")
    ack.add_argument("batch")
    ack.add_argument("--note", action="append", metavar="SIMULATION_ID=TEXT",
                     help="append one dated line to that simulation's ai_note; repeatable")
    ack.set_defaults(func=_cmd_ack)

    status = sub.add_parser("status", help="recent events and their tiers")
    status.add_argument("--limit", type=int, default=30)
    status.add_argument("--json", action="store_true")
    status.set_defaults(func=_cmd_status)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except RunWatchError as error:
        print(f"run-watch: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
