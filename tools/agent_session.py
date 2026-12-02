"""Which AI agent session submitted a job (provenance rule 5).

A submission records ``submitted_by = {agent, session_id, orca_session_id,
source}`` so a run can be traced back to the conversation that planned it.
The session id, not the title, is stored: titles are generated late and can
be renamed, while the id names the transcript for good.

Where each agent's id comes from:

- Claude Code exports ``CLAUDE_CODE_SESSION_ID`` to its Bash commands and to
  the MCP servers it spawns (the transcript is
  ``~/.claude/projects/<dir>/<id>.jsonl``). A long-lived MCP server keeps the
  id of the session that started it, so after ``/clear`` it can be stale.
- Codex exports ``CODEX_THREAD_ID`` to shell commands only. Its MCP servers
  are shared between threads and see no id, so a Codex agent passes it to
  ``submit_job`` explicitly (rollout file
  ``~/.codex/sessions/YYYY/MM/DD/rollout-*-<id>.jsonl``).
- opencode: ``OPENCODE_SESSION_ID`` (``ses_...``, titles in
  ``~/.local/share/opencode/opencode.db``).
- Orca adds ``ORCA_AGENT_SESSION_ID`` for the sessions it launches,
  whatever the agent.

When no id is in the environment the agent is still named from the process
ancestry (an MCP server's parent is the agent binary), and with no agent at
all the submission is recorded as ``human``.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import PurePath
from typing import Any, Mapping

# Environment variable -> agent name, in priority order.
SESSION_ENV = (
    ("CLAUDE_CODE_SESSION_ID", "claude-code"),
    ("CODEX_THREAD_ID", "codex"),
    ("OPENCODE_SESSION_ID", "opencode"),
)
# Variables that mark an agent without carrying its session id.
AGENT_MARKERS = (
    ("CLAUDECODE", "claude-code"),
    ("CODEX_SHELL", "codex"),
    ("OPENCODE", "opencode"),
)
# Executable basename (lower case) -> agent name, for the ancestry walk.
AGENT_PROCESSES = {
    "claude": "claude-code",
    "codex": "codex",
    "opencode": "opencode",
}
MAX_ANCESTORS = 16


def _parent_and_name(pid: int) -> tuple[int, str] | None:
    try:
        out = subprocess.run(
            ["ps", "-o", "ppid=,comm=", "-p", str(pid)],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    if not out:
        return None
    ppid, _, comm = out.partition(" ")
    try:
        return int(ppid), comm.strip()
    except ValueError:
        return None


def agent_from_ancestry(pid: int | None = None) -> str | None:
    """Name the agent among this process's ancestors, or None."""
    pid = os.getpid() if pid is None else pid
    for _ in range(MAX_ANCESTORS):
        if pid <= 1:
            return None
        found = _parent_and_name(pid)
        if found is None:
            return None
        ppid, comm = found
        agent = AGENT_PROCESSES.get(PurePath(comm).name.lower())
        if agent:
            return agent
        pid = ppid
    return None


def detect(
    *,
    agent: str | None = None,
    session_id: str | None = None,
    env: Mapping[str, str] | None = None,
    ancestry: bool = True,
) -> dict[str, Any]:
    """Describe the submitting session.

    Explicit ``agent``/``session_id`` win over the environment; they are how a
    Codex agent, whose MCP server cannot see its thread id, names itself.
    """
    env = os.environ if env is None else env
    agent = (agent or "").strip() or None
    session_id = (session_id or "").strip() or None
    source = "argument" if session_id else None

    if session_id is None:
        for var, name in SESSION_ENV:
            value = (env.get(var) or "").strip()
            if value and (agent is None or agent == name):
                session_id, source = value, f"env:{var}"
                agent = agent or name
                break
    if agent is None:
        for var, name in AGENT_MARKERS:
            if (env.get(var) or "").strip():
                agent, source = name, source or f"env:{var}"
                break
    if agent is None and ancestry:
        agent = agent_from_ancestry()
        if agent:
            source = source or "process"

    orca = (env.get("ORCA_AGENT_SESSION_ID") or "").strip() or None
    return {
        "agent": agent or "human",
        "session_id": session_id,
        "orca_session_id": orca,
        "source": source or "none",
    }
