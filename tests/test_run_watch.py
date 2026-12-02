from __future__ import annotations

import io
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from tools import run_watch as rw
from tools import scheduler as sched

NOW = datetime(2026, 12, 2, 15, 0, tzinfo=timezone(timedelta(hours=-5)))


def ago(**kw) -> str:
    return (NOW - timedelta(**kw)).isoformat()


# Shapes follow the queue_watch cache on 2026-12-02 (aurora.json), trimmed.
def job(job_id: str, name: str, *, state: str = "pending", reason: str = "",
        elapsed: str = "", work_dir: str = "/lus/flare/projects/P/shku/x") -> dict:
    return {"display_id": job_id.split(".")[0], "job_id": job_id, "name": name,
            "nodes": "1024", "state": state, "reason": reason,
            "time_limit": "12:00:00", "elapsed": elapsed, "work_dir": work_dir}


def finished(job_id: str, name: str, outcome: str, *, exit_code=None,
             left=None, elapsed: str = "", work_dir: str = "/w/x") -> dict:
    j = job(job_id, name, elapsed=elapsed, work_dir=work_dir)
    j.update(state=outcome, exit_code=exit_code, left_queue_at=left or ago(minutes=5))
    return j


def cache(jobs=(), recent=(), polled=None) -> dict:
    return {"machine": "aurora", "polled_at": polled or ago(minutes=2),
            "connection": "ok", "jobs": {j["job_id"]: j for j in jobs},
            "recent_finished": list(recent)}


def log(status="ok", tags=()):
    return {"status": status, "files": [], "tags": list(tags)}


class IdentityTests(unittest.TestCase):
    def test_simulation_id_from_name_or_directory(self):
        self.assertEqual(rw.simulation_id_of({"name": "xgc-n717au"}), "n717au")
        self.assertEqual(rw.simulation_id_of({"name": "xgc-n724au-dryrun"}), "n724au")
        self.assertEqual(rw.simulation_id_of({"name": "d0584po"}), "d0584po")
        self.assertEqual(
            rw.simulation_id_of({"name": "tcv_nt",
                                 "work_dir": "/p/n645pe_TCV_NT_PT_totalf_ES/"}), "n645pe")
        self.assertIsNone(rw.simulation_id_of({"name": "tcv_nt", "work_dir": "/p/scan3"}))

    def test_series(self):
        self.assertEqual(rw.series_of("n717au"), "production")
        self.assertEqual(rw.series_of("d0584po"), "dev")
        self.assertEqual(rw.series_of(None), "hand")


class DetectTests(unittest.TestCase):
    def test_terminal_departure_becomes_event_once(self):
        state = rw.empty_state()
        caches = {"aurora": cache(recent=[finished("1.a", "xgc-n717au", sched.FAILED)])}
        self.assertEqual(len(rw.detect(state, caches, now=NOW)), 1)
        state["events"]["aurora:1.a"] = {}
        self.assertEqual(rw.detect(state, caches, now=NOW), [])

    def test_unknown_outcome_waits_then_reports(self):
        state = rw.empty_state()
        fresh = {"aurora": cache(recent=[finished("1.a", "n1", sched.UNKNOWN)])}
        self.assertEqual(rw.detect(state, fresh, now=NOW), [])
        late = {"aurora": cache(recent=[finished("1.a", "n1", sched.UNKNOWN,
                                                 left=ago(hours=3))])}
        self.assertEqual(len(rw.detect(state, late, now=NOW)), 1)

    def test_job_pushed_out_of_history_is_still_caught(self):
        state = rw.empty_state()
        rw.detect(state, {"aurora": cache(jobs=[job("9.a", "xgc-n800au")])}, now=NOW)
        found = rw.detect(state, {"aurora": cache()}, now=NOW)
        self.assertEqual([e["key"] for e in found], ["aurora:9.a"])
        self.assertEqual(found[0]["source"], "overflow")
        self.assertEqual(found[0]["state"], sched.UNKNOWN)

    def test_waiting_job_that_falls_out_of_history_is_caught(self):
        state = rw.empty_state()
        waiting = finished("1.a", "xgc-n801au", sched.UNKNOWN)
        rw.detect(state, {"aurora": cache(recent=[waiting])}, now=NOW)
        found = rw.detect(state, {"aurora": cache()}, now=NOW)
        self.assertEqual([e["key"] for e in found], ["aurora:1.a"])


class ClassifyTests(unittest.TestCase):
    def event(self, name, outcome, *, log_=None, left=None, **kw):
        e = rw._event("aurora", finished("5.a", name, outcome, left=left, **kw),
                      state=outcome, exit_code=kw.get("exit_code"),
                      left_at=left or ago(minutes=5), source="queue_watch")
        e["log"] = log_
        return e

    def tier(self, event, caches=None):
        return rw.classify(event, caches or {"aurora": cache()}, now=NOW)

    def test_production_failure_is_urgent(self):
        tier, _ = self.tier(self.event("xgc-n717au", sched.FAILED, log_=log(tags=["nan"])))
        self.assertEqual(tier, rw.URGENT)

    def test_left_queue_without_running_goes_to_digest(self):
        # n717au on 2026-12-02: exit 143, never ran, no job log in its directory.
        e = self.event("xgc-n717au", sched.FAILED, exit_code="143", log_=log("no-files"))
        self.assertEqual(self.tier(e), (rw.DIGEST,
                                        "left the queue without running (no job log)"))

    def test_wall_clock_is_interrupted_not_failed(self):
        e = self.event("xgc-n717au", sched.FAILED, log_=log(tags=["walltime", "error"]))
        tier, reason = self.tier(e)
        self.assertEqual(tier, rw.DIGEST)
        self.assertIn("interrupted", reason)

    def test_restart_queued_makes_completion_and_timeout_quiet(self):
        successor = job("6.a", "xgc-n717au", reason="dependency hold; afterany:5")
        caches = {"aurora": cache(jobs=[successor])}
        for outcome in (sched.COMPLETED, sched.TIMEOUT):
            self.assertEqual(self.tier(self.event("xgc-n717au", outcome), caches)[0], rw.QUIET)

    def test_dryrun_successor_does_not_count(self):
        caches = {"aurora": cache(jobs=[job("6.a", "xgc-n717au-dryrun")])}
        self.assertEqual(self.tier(self.event("xgc-n717au", sched.COMPLETED), caches)[0],
                         rw.DIGEST)

    def test_dryrun_outcomes(self):
        self.assertEqual(self.tier(self.event("xgc-n724au-dryrun", sched.COMPLETED))[0],
                         rw.QUIET)
        self.assertEqual(self.tier(self.event("xgc-n724au-dryrun", sched.FAILED,
                                              log_=log()))[0], rw.URGENT)
        self.assertEqual(self.tier(self.event("xgc-d0599au-dryrun", sched.FAILED,
                                              log_=log()))[0], rw.DIGEST)

    def test_dev_and_hand_failures_go_to_digest(self):
        self.assertEqual(self.tier(self.event("d0584po", sched.FAILED, log_=log()))[0],
                         rw.DIGEST)
        self.assertEqual(self.tier(self.event("tcv_nt", sched.FAILED, log_=log()))[0],
                         rw.DIGEST)

    def test_unreachable_machine_still_escalates_production(self):
        e = self.event("xgc-n717au", sched.FAILED, log_=log("unavailable"))
        self.assertEqual(self.tier(e)[0], rw.URGENT)

    def test_old_on_first_sight_is_quiet(self):
        e = self.event("xgc-n717au", sched.FAILED, left=ago(days=2))
        self.assertEqual(self.tier(e), (rw.QUIET, "old on first sight"))


class RemoteLogTests(unittest.TestCase):
    def test_parse_markers_and_tags(self):
        out = ("@@FILE xgc-n717au.e9146129 5123\n@@GREP\n"
               "12:Kokkos::abort: NaN detected in pushe\n@@TAIL\nline a\nline b\n")
        parsed = rw.parse_remote_log(out)
        self.assertEqual(parsed["status"], "ok")
        self.assertEqual(parsed["files"][0]["name"], "xgc-n717au.e9146129")
        self.assertEqual(parsed["files"][0]["bytes"], 5123)
        self.assertEqual(parsed["files"][0]["tail"], ["line a", "line b"])
        self.assertIn("nan", parsed["tags"])
        self.assertIn("kokkos", parsed["tags"])

    def test_echoed_input_is_not_a_wall_clock_kill(self):
        # n717au, Aurora job 9146129 (2026-12-02): the .out echoes the input
        # with "-max_walltime 700" in a comment, while the .err holds the real
        # cause, a namelist read failure. It must not read as a timeout.
        out = ("@@FILE pbs-9146129.out 89632\n@@GREP\n"
               "1065:sml_mstep=10000 ! -max_walltime 700 (12 h job) stops it first\n"
               "@@TAIL\n Read input file\n sml_param\n"
               "@@FILE pbs-9146129.err 6395500\n@@GREP\n"
               "2:No errorforrtl: severe (19): invalid reference to variable in "
               "NAMELIST input, unit -5\n@@TAIL\n"
               "x4301c3s7b0n0: rank 9723 died from signal 9\n")
        tags = rw.parse_remote_log(out)["tags"]
        self.assertNotIn("walltime", tags)
        self.assertIn("input", tags)
        self.assertIn("killed", tags)

    def test_scheduler_kill_messages_are_wall_clock(self):
        for line in ("=>> PBS: job killed: walltime 43230 exceeded limit 43200",
                     "slurmstepd: error: *** JOB 1 ON nid1 CANCELLED AT 2026-12-01T19:38:00 "
                     "DUE TO TIME LIMIT ***"):
            tags = rw.parse_remote_log(f"@@FILE a 1\n@@GREP\n@@TAIL\n{line}\n")["tags"]
            self.assertIn("walltime", tags)

    def test_no_files_and_no_dir(self):
        self.assertEqual(rw.parse_remote_log("@@NOFILES\n")["status"], "no-files")
        self.assertEqual(rw.parse_remote_log("@@NODIR\n")["status"], "no-dir")


class FlowTests(unittest.TestCase):
    def test_scan_show_ack_cycle(self):
        state = rw.empty_state()
        caches = {"aurora": cache(recent=[
            finished("1.a", "xgc-n717au", sched.FAILED),
            finished("2.a", "xgc-n724au-dryrun", sched.COMPLETED),
            finished("3.a", "d0584po", sched.FAILED),
        ])}
        fetched = []

        def fake_fetch(event):
            fetched.append(event["key"])
            return log(tags=["nan"])

        rw.scan(state, caches, fetch=fake_fetch, now=NOW)
        self.assertEqual(sorted(fetched), ["aurora:1.a", "aurora:3.a"])
        self.assertEqual([e["key"] for e in rw.pending(state, rw.URGENT)], ["aurora:1.a"])
        self.assertEqual([e["key"] for e in rw.pending(state, rw.DIGEST)], ["aurora:3.a"])

        batch, events = rw.take_batch(state, rw.URGENT, now=NOW)
        with patch.object(rw, "_catalog_lines", return_value=["catalog: stub"]):
            text = rw.render(state, rw.URGENT, batch, events, now=NOW)
        self.assertIn("## n717au · aurora · job 1 · failed", text)
        rw.acknowledge(state, batch, now=NOW)
        self.assertEqual(rw.pending(state, rw.URGENT), [])

        batch, events = rw.take_batch(state, rw.DIGEST, now=NOW)
        text = rw.render(state, rw.DIGEST, batch, events, now=NOW)
        self.assertIn("d0584po", text)
        self.assertIn("already handled", text)
        rw.acknowledge(state, batch, now=NOW)
        self.assertEqual(state["last_digest_at"], NOW.isoformat())

    def test_unacknowledged_urgent_is_demoted(self):
        state = rw.empty_state()
        caches = {"aurora": cache(recent=[finished("1.a", "xgc-n717au", sched.FAILED)])}
        rw.scan(state, caches, fetch=lambda e: log(), now=NOW)
        for _ in range(rw.MAX_ATTEMPTS):
            rw.take_batch(state, rw.URGENT, now=NOW)
        rw.scan(state, caches, fetch=lambda e: log(), now=NOW)
        self.assertEqual(rw.pending(state, rw.URGENT), [])
        self.assertEqual(len(rw.pending(state, rw.DIGEST)), 1)

    def test_log_fetches_are_capped(self):
        state = rw.empty_state()
        recent = [finished(f"{i}.a", f"xgc-n{700 + i}au", sched.FAILED)
                  for i in range(rw.LOG_FETCHES_PER_PRECHECK + 2)]
        calls = []
        rw.scan(state, {"aurora": cache(recent=recent)},
                fetch=lambda e: calls.append(e) or log(), now=NOW)
        self.assertEqual(len(calls), rw.LOG_FETCHES_PER_PRECHECK)
        deferred = [e for e in state["events"].values() if e["log"]["status"] == "deferred"]
        self.assertEqual(len(deferred), 2)

    def test_watcher_blind_only_where_jobs_were_seen(self):
        caches = {"aurora": cache(jobs=[job("1.a", "n1")], polled=ago(hours=3)),
                  "stellar": cache(polled=ago(days=20)),
                  "flux": {"connection": "skipped"}}
        self.assertEqual(list(rw.watcher_health(caches, now=NOW)), ["aurora"])


class NoteTests(unittest.TestCase):
    def test_append_line_creates_then_extends_section(self):
        first = rw.append_line("PHASE 2 notes", "2026-12-02 a")
        self.assertEqual(first, "PHASE 2 notes\nRUN-WATCH:\n- 2026-12-02 a")
        second = rw.append_line(first, "2026-12-03 b")
        self.assertEqual(second.count("RUN-WATCH:"), 1)
        self.assertTrue(second.endswith("- 2026-12-03 b"))
        self.assertEqual(rw.append_line("", "x"), "RUN-WATCH:\n- x")


class CliTests(unittest.TestCase):
    def test_precheck_exit_codes(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(rw, "STATE_DIR", Path(tmp)), \
                 patch.object(rw, "read_caches", return_value={"aurora": cache(recent=[
                     finished("1.a", "xgc-n717au", sched.FAILED,
                              left=datetime.now().astimezone().isoformat())])}), \
                 patch.object(rw, "fetch_log", return_value=log()), \
                 patch.object(rw.machine_config, "machine_names", return_value=["aurora"]):
                with redirect_stdout(io.StringIO()):
                    self.assertEqual(rw.main(["precheck", "--tier", "digest"]), 1)
                    self.assertEqual(rw.main(["precheck"]), 0)


if __name__ == "__main__":
    unittest.main()
