from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from tools import analysis_runner as ar
from tools.ssh import CommandResult

try:
    import numpy as np
    import matplotlib  # noqa: F401
    HAVE_NUMPY = True
except ImportError:  # the core install has no numpy; figures are an extra
    HAVE_NUMPY = False


def _synthetic_basic(path: Path, last: int = 400, growth: float = 2.0e5) -> None:
    """A basic reduction with known answers: T_e 100 eV, exponential n != 0 growth."""
    npsi, nbin, nk = 30, 20, 5
    g = np.arange(10, last + 1, 10)
    t = g * 1.0e-7
    psi = np.linspace(0.0, 1.1, npsi)
    one = np.ones((len(g), npsi))
    amp = 1e-3 * np.exp(growth * t)
    d = {
        "psix": np.array(0.1), "u_sml_wedge_n": np.array(2.0), "u_eq_axis_r": np.array(1.0), "u_eq_axis_z": np.array(0.0),
        "species_prefixes": np.array(["e_", "i_"]),
        # one restart overlap: records 0..4 are written twice
        "od_gstep": np.concatenate([g[:5], g]), "od_time": np.concatenate([t[:5], t]), "od_psi": psi,
        "od_psi00": np.linspace(0.0, 1.1, 50), "od_dvdp": np.full(npsi, 3.0),
        "od_pot00_1d": np.tile(-1000.0 * np.linspace(0.0, 1.1, 50) * 0.1, (len(g) + 5, 1)),
        "omp_psin": np.linspace(0, 1.1, 12), "omp_r": np.full(12, 2.0), "omp_bp": np.full(12, 0.5), "omp_b": np.full(12, 2.0),
        "bin_psin": np.linspace(0.03, 1.07, nbin), "band_centers": np.array([0.85, 0.95]),
        "t3_gstep": g, "t3_time": t, "t3_step": g,
        "t3_dphi_rms_bin": np.outer(amp, np.ones(nbin)),
        "t3_band_power": np.einsum("t,bk->tbk", amp ** 2, np.tile(np.array([0, 1.0, 4.0, 2.0, 0.5]), (2, 1))),
    }
    for s in ("e_", "i_"):
        for ch, v in (("gc_density", 1e19), ("perp_temperature", 100.0), ("parallel_mean_en", 50.0),
                      ("radial_en_flux", 2.0e-16), ("radial_en_flux_ExB", 1.0e-16), ("radial_flux", 1.0)):
            d[f"od_{s}{ch}_df_1d"] = np.concatenate([one[:5] * v * 7, one * v])   # overlapped records are wrong on purpose
        d[f"od_{s}grad_psi_sqr_1d"] = np.concatenate([one[:5], one])
    np.savez(path, **d)


@unittest.skipUnless(HAVE_NUMPY, "numpy/matplotlib not installed")
class BasicDataTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        _synthetic_basic(self.dir / "n001xx_basic.npz")
        from analysis.lib.basicdata import Basic
        self.b = Basic(self.dir / "n001xx_basic.npz")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_restart_overlap_keeps_last_record(self) -> None:
        self.assertEqual(len(self.b.gstep), 40)
        self.assertAlmostEqual(float(self.b.n("e")[0, 0]), 1e19)

    def test_temperature_flow_and_er(self) -> None:
        self.assertAlmostEqual(float(self.b.T("e")[-1, 3]), 100.0)
        # n * flux * dV/dpsi * wedge = 1e19 * 2e-16 * 3 * 2 W
        self.assertAlmostEqual(float(self.b.flow("i")[-1, 3]), 1.2e4, places=3)
        psi00, er, method = self.b.er((300, 400))
        # pot00 = -1000 psi  ->  E_r = -R Bp dphi/dpsi = +1000 V/m
        self.assertAlmostEqual(float(np.interp(0.5, psi00, er)), 1000.0, places=3)
        self.assertIn("R Bp", method)

    def test_growth_and_dominant_mode(self) -> None:
        self.assertAlmostEqual(self.b.growth(0)["gamma_kHz"], 200.0, places=1)
        n, amp = self.b.band_spectrum(0, (300, 400))
        self.assertEqual(int(n[np.argmax(amp)]), 4)   # k = 2 with wedge_n = 2

    def test_plots_write_figures_and_digest(self) -> None:
        from analysis.lib.basicdata import Basic
        from analysis.plot import basic as pb, compare as pc
        num = pb.make(self.b, str(self.dir / "one"), (300, 400))
        self.assertTrue(all(Path(f).exists() for f in num["figures"]))
        self.assertIn("growth psi0.85: 200.0 kHz", "\n".join(num["digest"]))
        json.dumps(num)   # everything stored must be JSON-serialisable
        _synthetic_basic(self.dir / "n002xx_basic.npz", last=300)
        other = Basic(self.dir / "n002xx_basic.npz")
        cmp_ = pc.make([self.b, other], str(self.dir / "cmp"))
        self.assertEqual(cmp_["window"], [213, 300])   # last 30 % of the common range
        self.assertEqual(len(cmp_["figures"]), 4)
        json.dumps(cmp_)


class RunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _record(self, status: str = "completed") -> dict:
        return {"record_id": "n001pe", "status": status, "machines": ["perlmutter"],
                "remote_dirs": {"perlmutter": "/scratch/n001pe_x"},
                "runs": [{"run_id": "run-A", "machine": "perlmutter"}, {"run_id": "run-B", "machine": "perlmutter"}]}

    def test_resolve_uses_first_run_and_catalog_remote_dir(self) -> None:
        (self.dir / "master" / "run-A").mkdir(parents=True)
        (self.dir / "master" / "run-A" / "provenance.json").write_text("{}")
        with patch.object(ar.sc, "find_record", return_value=self._record()), patch.object(ar.paths, "RUNS_DIR", self.dir):
            t = ar.resolve("n001pe")
        self.assertEqual(t.machine, "perlmutter")
        self.assertEqual(t.remote_dir, "/scratch/n001pe_x")
        self.assertEqual(t.summaries, self.dir / "master" / "run-A" / "summaries")

    def test_resolve_without_record_falls_back_to_notebook_dir(self) -> None:
        with patch.object(ar.sc, "find_record", return_value=None), patch.object(ar.paths, "RUNS_DIR", self.dir):
            t = ar.resolve("n999pe", machine="polaris", remote_dir="/grand/x")
        self.assertEqual(t.summaries, self.dir / "notebook" / "n999pe" / "summaries")
        self.assertEqual((t.machine, t.remote_dir), ("polaris", "/grand/x"))

    def test_remote_reduce_ships_scripts_and_parses_receipt(self) -> None:
        t = ar.Target("n001pe", "perlmutter", "/scratch/n001pe_x", self.dir, "running", "n001pe")
        written, calls = [], []

        def fake_run(host, argv, **kw):
            calls.append((argv, kw))
            return CommandResult(0, 'noise\nXGC_ANALYZE_RESULT {"out": "/r/o.npz", "bytes": 10}\n', "", "cmd")

        with patch.object(ar.m, "get_machine", return_value={"analysis": {"python": "/opt/py"}}), \
                patch.object(ar.ssh, "host_for", return_value="h"), patch.object(ar.ssh, "mkdir_p"), \
                patch.object(ar.ssh, "write_file", side_effect=lambda h, p, c: written.append(p)), \
                patch.object(ar.ssh, "run", side_effect=fake_run):
            r = ar.remote_reduce(t, "basic.py", "n001pe_basic.npz", ["--force"], 600)
        wdir = "/scratch/n001pe_x/analysis/xgc_analyze"
        self.assertEqual(written, [f"{wdir}/xgcred.py", f"{wdir}/basic.py"])
        self.assertEqual(calls[0][0], ["/opt/py", f"{wdir}/basic.py", "/scratch/n001pe_x", f"{wdir}/n001pe_basic.npz", "--force"])
        self.assertEqual(r["bytes"], 10)

    def test_remote_reduce_refuses_beyond_login_limit_and_reports_failure(self) -> None:
        t = ar.Target("n001pe", "perlmutter", "/scratch/x", self.dir, None, "n001pe")
        with self.assertRaises(ar.AnalysisError):
            ar.remote_reduce(t, "basic.py", "o.npz", [], 7 * 3600)
        with patch.object(ar.m, "get_machine", return_value={}), patch.object(ar.ssh, "host_for", return_value="h"), \
                patch.object(ar.ssh, "mkdir_p"), patch.object(ar.ssh, "write_file"), \
                patch.object(ar.ssh, "run", return_value=CommandResult(1, "", "No module named adios2", "cmd")):
            with self.assertRaisesRegex(ar.AnalysisError, "adios2"):
                ar.remote_reduce(t, "basic.py", "o.npz", [], 600)

    def test_settled_run_with_local_npz_skips_ssh(self) -> None:
        t = ar.Target("n001pe", "perlmutter", "/scratch/x", self.dir / "s", "completed", "n001pe")
        args = ar.argparse.Namespace(offline=False, refresh=False, force=False, stride=1, timeout=600)
        with patch.object(ar.paths, "product_target", side_effect=lambda p: p):
            t.npz("basic").parent.mkdir(parents=True)
            t.npz("basic").write_bytes(b"x")
            with patch.object(ar, "fetch_npz") as fetch:
                self.assertIn("using local reduction", ar.ensure_basic(t, args))
                fetch.assert_not_called()
                t.status = "running"
                fetch.return_value = {"records_1d": 1, "files_3d": 2, "files_3d_new": 1, "series": "xgc.3d", "bytes": 5}
                self.assertIn("1 new", ar.ensure_basic(t, args))

    def test_cached_numbers_are_reused_until_the_source_is_newer(self) -> None:
        src, js = self.dir / "a.npz", self.dir / "a.json"
        src.write_bytes(b"x")
        js.write_text(json.dumps({"digest": ["hello"]}))
        self.assertEqual(ar._cached(js, [src], False)["digest"], ["hello"])
        self.assertIsNone(ar._cached(js, [src], True))
        import os
        os.utime(src, (js.stat().st_mtime + 10, js.stat().st_mtime + 10))
        self.assertIsNone(ar._cached(js, [src], False))

    def test_list_names_every_recipe(self) -> None:
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(ar.main(["list"]), 0)
        for name in ar.RECIPES:
            self.assertIn(name, out.getvalue())


if __name__ == "__main__":
    unittest.main()
