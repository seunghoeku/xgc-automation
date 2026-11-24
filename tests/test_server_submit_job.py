"""The MCP submit_job/plan_job wrappers must forward every job argument.

On 2026-11-24 submit_job dropped ``xgc_args`` (``-max_walltime 1400``) for
n713po on Polaris twice: the job script had no argument and the provenance
recorded ``resources.xgc_args: null``. These tests pin the pass-through.
"""

from __future__ import annotations

import inspect
import unittest
from unittest.mock import MagicMock, patch

from tools import hpc_runner as hr
from tools import server

# prepare_submission parameters the MCP wrappers deliberately do not expose:
# the run id and run directory are derived (run_dir defaults to case_dir in
# hpc_runner.submit), and mail settings come from the machine defaults.
NOT_EXPOSED = {"machine", "run_id", "run_dir", "mail_type", "mail_user"}


class SubmitJobForwardingTests(unittest.TestCase):
    def test_submit_job_forwards_xgc_args(self) -> None:
        with patch.object(server.hr, "submit", return_value={"submitted": False}) as submit:
            server.submit_job(
                "polaris",
                case_dir="/grand/x/n713po",
                simulation_id="n713po",
                nodes=64,
                walltime="24:00:00",
                xgc_args="-max_walltime 1400",
            )
        submit.assert_called_once()
        self.assertEqual(submit.call_args.kwargs["xgc_args"], "-max_walltime 1400")
        self.assertIs(submit.call_args.kwargs["confirm"], False)

    def test_submit_job_forwards_slurm_extras(self) -> None:
        with patch.object(server.hr, "submit", return_value={}) as submit:
            server.submit_job(
                "perlmutter",
                qos="regular",
                constraint="gpu",
                exclude_nodes="nid[001-002]",
            )
        kwargs = submit.call_args.kwargs
        self.assertEqual(kwargs["qos"], "regular")
        self.assertEqual(kwargs["constraint"], "gpu")
        self.assertEqual(kwargs["exclude_nodes"], "nid[001-002]")

    def test_plan_job_forwards_xgc_args(self) -> None:
        plan = MagicMock()
        plan.to_dict.return_value = {}
        with patch.object(server.hr, "prepare_submission", return_value=plan) as prep:
            server.plan_job("polaris", xgc_args="-max_walltime 1400", constraint="gpu")
        self.assertEqual(prep.call_args.kwargs["xgc_args"], "-max_walltime 1400")
        self.assertEqual(prep.call_args.kwargs["constraint"], "gpu")

    def test_wrappers_cover_prepare_submission(self) -> None:
        # A new prepare_submission argument must be added to both wrappers
        # (or listed in NOT_EXPOSED on purpose), not silently dropped.
        wanted = set(inspect.signature(hr.prepare_submission).parameters) - NOT_EXPOSED
        for wrapper in (server.submit_job, server.plan_job):
            exposed = set(inspect.signature(wrapper).parameters)
            missing = wanted - exposed
            if wrapper is server.plan_job:
                # plan_job renders a script only; these are provenance inputs
                # that hpc_runner.submit records.
                missing -= {"xgc_exe", "env_script", "xgc_commit", "provenance_class"}
            self.assertFalse(missing, f"{wrapper.__name__} lacks {sorted(missing)}")

    def test_submit_job_passes_every_parameter_through(self) -> None:
        # Every wrapper argument reaches hr.submit under the same name.
        params = [p for p in inspect.signature(server.submit_job).parameters if p != "machine"]
        with patch.object(server.hr, "submit", return_value={}) as submit:
            server.submit_job("polaris")
        self.assertEqual(set(submit.call_args.kwargs), set(params))


if __name__ == "__main__":
    unittest.main()
