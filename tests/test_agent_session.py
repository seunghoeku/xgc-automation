"""Tests for tools/agent_session.py: naming the session that submitted a job."""

from __future__ import annotations

import unittest
from unittest.mock import patch

from tools import agent_session as ag


class DetectTests(unittest.TestCase):
    def test_claude_code_session_from_environment(self) -> None:
        env = {
            "CLAUDECODE": "1",
            "CLAUDE_CODE_SESSION_ID": "bd741d45",
            "ORCA_AGENT_SESSION_ID": "51c1060e",
        }
        self.assertEqual(
            ag.detect(env=env, ancestry=False),
            {
                "agent": "claude-code",
                "session_id": "bd741d45",
                "orca_session_id": "51c1060e",
                "source": "env:CLAUDE_CODE_SESSION_ID",
            },
        )

    def test_codex_thread_from_shell_environment(self) -> None:
        by = ag.detect(env={"CODEX_THREAD_ID": "01a2"}, ancestry=False)
        self.assertEqual((by["agent"], by["session_id"]), ("codex", "01a2"))

    def test_explicit_arguments_win(self) -> None:
        # A Codex agent calling an MCP server that some Claude session started
        # must not inherit that Claude session's id.
        env = {"CLAUDE_CODE_SESSION_ID": "claude-id"}
        by = ag.detect(agent="codex", session_id="thread-9", env=env, ancestry=False)
        self.assertEqual(
            (by["agent"], by["session_id"], by["source"]),
            ("codex", "thread-9", "argument"),
        )
        by = ag.detect(agent="codex", env=env, ancestry=False)
        self.assertEqual((by["agent"], by["session_id"]), ("codex", None))

    def test_marker_without_id_and_human_fallback(self) -> None:
        by = ag.detect(env={"CODEX_SHELL": "1"}, ancestry=False)
        self.assertEqual((by["agent"], by["session_id"]), ("codex", None))
        by = ag.detect(env={}, ancestry=False)
        self.assertEqual((by["agent"], by["source"]), ("human", "none"))

    def test_agent_named_from_process_ancestry(self) -> None:
        # python -> uv -> codex: an MCP server spawned by the Codex app.
        tree = {
            100: (90, "/venv/bin/python"),
            90: (80, "uv"),
            80: (1, "/Applications/X.app/Contents/MacOS/codex"),
        }
        with patch.object(ag, "_parent_and_name", side_effect=tree.get):
            self.assertEqual(ag.agent_from_ancestry(100), "codex")
            with patch.object(ag, "agent_from_ancestry", return_value="codex"):
                by = ag.detect(env={})
            self.assertEqual((by["agent"], by["source"]), ("codex", "process"))
        with patch.object(ag, "_parent_and_name", return_value=(1, "zsh")):
            self.assertIsNone(ag.agent_from_ancestry(100))


if __name__ == "__main__":
    unittest.main()
