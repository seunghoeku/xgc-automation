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
        "omp_psin": np.linspace(0, 1.1, 12), "omp_r": 2.0 + 0.2 * np.linspace(0, 1.1, 12), "omp_bp": np.full(12, 0.5), "omp_b": np.full(12, 2.0),
        "omp_nodes": np.arange(12), "t3_pot0_omp": np.tile(-1000.0 * np.linspace(0, 1.1, 12) * 0.1, (len(g), 1)),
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
        self.assertAlmostEqual(float(np.interp(0.5, psi00, er)), 0.5 * (2.0 + 0.2 * 0.5) * 1000.0, places=2)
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


@unittest.skipUnless(HAVE_NUMPY, "numpy/matplotlib not installed")
class Phase2PlotTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_er_map_recovers_a_uniform_field(self) -> None:
        from analysis.lib.basicdata import Basic
        from analysis.plot import er
        _synthetic_basic(self.dir / "n001xx_basic.npz")
        b = Basic(self.dir / "n001xx_basic.npz")
        # pot0 = -100 psi_N and R = 2 + 0.2 psi_N  ->  E_r = -dphi/dR = +500 V/m everywhere
        g3, pn, R, e, zf = er.er_map(b)
        self.assertTrue(np.allclose(e, 500.0))
        num = er.make([b], str(self.dir / "er"), (300, 400))
        self.assertEqual(len(num["figures"]), 2)
        json.dumps(ar._clean(num), allow_nan=False)

    def test_flux_sums_channels_and_f0(self) -> None:
        from analysis.plot import flux
        g = np.arange(10, 210, 10)
        psin = np.linspace(0.3, 0.99, 12)
        d = {"gstep": g, "step": g, "time": g * 1e-7, "mtime": g * 1.0, "psin": psin, "Vp": np.ones(12), "has_f0": np.array(1)}
        for sp in ("i", "e"):
            for q in ("en", "pt"):
                for ch, val in (("ExB_turb", 3.0e5), ("ExB_n0", -1.0e5), ("mag_n0", 2.0e5), ("mag_turb", 0.0), ("3db_n0", 0.0), ("3db_turb", 0.0)):
                    d[f"P_{sp}_{q}_{ch}"] = np.full((len(g), 12), val)
        np.savez(self.dir / "f.npz", **d)
        num = flux.make([("n001xx", "n001xx", str(self.dir / "f.npz"))], str(self.dir / "flux"), (100, 200))
        row = num["per_run"]["n001xx"]["heat_flow"]["i"]["psi0.9"]
        self.assertAlmostEqual(row["total"], 0.4)
        self.assertEqual(set(row), {"total", "ExB_turb", "ExB_n0", "mag_n0"})   # all-zero channels are dropped
        self.assertEqual(len(num["figures"]), 3)

    def test_modes_remap_reports_physical_n(self) -> None:
        from analysis.plot import modes
        g = np.arange(10, 210, 10)
        nphi, wedge = 8, 2
        n = np.arange(nphi // 2 + 1) * wedge
        h = np.ones((len(g), len(n))) * 1e-3
        h[:, 2] = 1e-3 * np.exp(1.0e5 * g * 1e-7)          # plane-FFT n = 4 grows at 100 kHz
        nt = np.zeros((len(g), 40)); nt[:, 20] = 4.0; nt[:, 4] = 1.0   # but the power sits at n_true = 20
        nm = np.zeros((nphi, 30), np.float32); nm[2, 5] = 1.0
        np.savez(self.dir / "m.npz", gstep=g, step=g, time=g * 1e-7, mtime=g * 1.0, n=n, nphi=np.array(nphi), wedge=np.array(wedge),
                 fields=np.array(["dpot"]), window=np.array([100, 200]), win_steps=g[9:], h_dpot=h, prof_dpot=np.ones((len(n), 6)),
                 psin_surf=np.linspace(0.2, 1.0, 6), surf_closed=np.ones(6, bool), n_alias=np.fft.fftfreq(nphi, 1 / nphi).astype(int) * wedge,
                 target_psin=np.array([0.9]), target_q=np.array([2.5]), target_mmax=np.array([]), target_surfs=np.array([3]),
                 nt_s0=nt, nm_s0=nm)
        num = modes.make("n001xx", "n001xx", str(self.dir / "m.npz"), str(self.dir / "modes"))
        top = num["fields"]["dpot"]["top_plane_fft_n"][0]
        self.assertEqual(top["n"], 4)
        self.assertAlmostEqual(top["growth"]["gamma_kHz"], 100.0, places=1)
        s = num["surfaces"]["psi0.90"]
        self.assertEqual(s["top_n_true"][0]["n"], 20)
        self.assertAlmostEqual(s["power_fraction_above_plane_nyquist"], 0.8)
        self.assertIn("n=20", "\n".join(num["digest"]))

    def test_heatload_recovers_an_eich_profile(self) -> None:
        from analysis.plot import heatload
        x = np.linspace(-10, 40, 120)
        y = heatload.eich(x, 8.0, 1.2, 3.0, 0.5, 0.1)
        p = heatload.fit_eich(x, y)
        self.assertAlmostEqual(p[2], 3.0, places=2)   # lambda_q
        self.assertAlmostEqual(p[1], 1.2, places=2)   # S
        # a straight wall crossing the separatrix once, power following the same profile
        nseg = 200
        psin = np.linspace(0.99, 1.04, nseg)
        mid_psin = np.linspace(0.9, 1.1, 50); mid_r = 2.0 + 0.5 * (mid_psin - 0.9)
        d = (np.interp(psin, mid_psin, mid_r) - np.interp(1.0, mid_psin, mid_r)) * 1e3
        r = np.full(nseg, 1.5); ds = np.full(nseg, 0.001); area = 2 * np.pi * r * ds
        prof = heatload.eich(d, 8.0e6, 1.2, 3.0, 0.5, 0.0) * area * 0.5            # cos(strike) = 0.5
        g = np.arange(10, 310, 10)
        blocks = g.reshape(3, 10)[:, [0, -1]]
        np.savez(self.dir / "h.npz", species=np.array(["e", "i"]), gstep=g, time=g * 1e-6, block_gstep=blocks, block_time=blocks.mean(1) * 1e-6,
                 block=np.array(10), r=r, z=np.linspace(-1.2, -1.0, nseg), ds=ds, strike_angle=np.full(nseg, np.arccos(0.5)),
                 psi=psin * 0.2, psix=np.array(0.2), eq_axis_r=np.array(1.7), eq_axis_z=np.array(0.0),
                 mid_psin=mid_psin, mid_r=mid_r, mid_dpdr=np.full(50, 0.6),
                 e_P=np.full(30, prof.sum() * 0.75), i_P=np.full(30, prof.sum() * 0.25),
                 e_Pseg=np.tile(prof * 0.75, (3, 1)), i_Pseg=np.tile(prof * 0.25, (3, 1)))
        num = heatload.make("n001xx", "n001xx", str(self.dir / "h.npz"), str(self.dir / "hl"), (110, 300))
        self.assertEqual(num["blocks_in_window"], 2)
        (name, s), = num["strikes"].items()
        self.assertEqual(name, "lower #0")
        self.assertAlmostEqual(s["eich"]["lambda_q_mm"], 3.0, delta=0.15)
        self.assertAlmostEqual(num["wall_power_MW"]["total"], prof.sum() / 1e6, places=3)

    def test_freq_finds_the_peak_and_direction(self) -> None:
        from analysis.plot import freq
        nt, dt, nphi = 128, 1e-6, 8
        f = np.fft.rfftfreq(nt, dt); fs = np.fft.fftshift(np.fft.fftfreq(nt, dt))
        p = np.full(len(f), 1e-6); p[20] = 5.0; p[40] = 1.0
        n = np.fft.fftfreq(nphi, 1 / nphi).astype(int) * 2
        pn = np.full((nt, nphi), 1e-9); pn[int(np.argmin(abs(fs + f[20]))), 3] = 1.0     # n = +6 at negative f
        np.savez(self.dir / "fq.npz", fields=np.array(["dpot"]), steps=np.arange(nt) * 10, time=np.arange(nt) * dt, freq=f, freq_signed=fs,
                 nphi=np.array(nphi), wedge=np.array(2), psin=np.array([0.95]), surf=np.array([7]), uniform=np.array(1), dt=np.array(dt),
                 n=n, p_dpot_0_lfs=p, pn_dpot_0=pn, rms_dpot=np.ones((1, nt)))
        num = freq.make("n001xx", "n001xx", str(self.dir / "fq.npz"), str(self.dir / "fq"))
        e = num["fields"]["dpot"]["psi0.950"]
        self.assertAlmostEqual(e["lfs"]["peaks"][0]["f_kHz"], f[20] / 1e3, places=1)
        self.assertEqual((e["midplane_peak"]["n"], e["midplane_peak"]["moves_toward"]), (6, "+phi"))
        self.assertEqual(len(num["figures"]), 2)

    def test_plane_reports_rms_and_peak(self) -> None:
        from analysis.plot import plane
        r, z = np.meshgrid(np.linspace(1, 2, 5), np.linspace(-1, 1, 5))
        r, z = r.ravel(), z.ravel()
        import matplotlib.tri as mtri
        tri = mtri.Triangulation(r, z).triangles
        val = np.zeros(25, np.float32); val[12] = 7.0
        np.savez(self.dir / "p.npz", m_r=r, m_z=z, m_tri=tri, m_psin=np.hypot(r - 1.5, z).astype(np.float32), field=np.array("dpot"),
                 plane=np.array(0), steps=np.array([100]), time=np.array([1e-5]), rms_ne0=np.array([1.4]), rms_n0=np.array([0.2]),
                 ne0_100=val, n0_100=val * 0)
        num = plane.make([("n001xx", "n001xx", str(self.dir / "p.npz"))], str(self.dir / "plane"))
        self.assertEqual(num["per_run"]["n001xx"]["steps"]["100"]["max_at_RZ"], [1.5, 0.0])
        self.assertTrue(Path(num["figures"][0]).exists())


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
                self.assertIn("using local basic reduction", ar.ensure_basic(t, args))
                fetch.assert_not_called()
                t.status = "running"
                fetch.return_value = {"records_1d": 1, "files_3d": 2, "files_3d_new": 1, "series": "xgc.3d", "bytes": 5}
                self.assertIn("files_3d_new 1", ar.ensure_basic(t, args))

    def test_cached_numbers_are_reused_until_the_source_is_newer(self) -> None:
        src, js = self.dir / "a.npz", self.dir / "a.json"
        src.write_bytes(b"x")
        js.write_text(json.dumps({"digest": ["hello"]}))
        self.assertEqual(ar._cached(js, [src], False)["digest"], ["hello"])
        self.assertIsNone(ar._cached(js, [src], True))
        import os
        os.utime(src, (js.stat().st_mtime + 10, js.stat().st_mtime + 10))
        self.assertIsNone(ar._cached(js, [src], False))

    def test_clean_turns_nan_into_null(self) -> None:
        self.assertEqual(ar._clean({"a": [1.0, float("nan")], "b": float("inf"), "c": "x"}), {"a": [1.0, None], "b": None, "c": "x"})

    def test_bpdiff_needs_one_machine_and_prints_differences(self) -> None:
        ta = ar.Target("n001pe", "perlmutter", "/s/a", self.dir, "completed", "n001pe")
        tb = ar.Target("n002po", "polaris", "/s/b", self.dir, "completed", "n002po")
        with patch.object(ar, "resolve", side_effect=[ta, tb]):
            self.assertEqual(ar.main(["bpdiff", "n001pe", "n002po"]), 1)
        tb.machine = "perlmutter"
        receipt = {"files": {"xgc.units.bp": {"identical": 3, "n_differ": 1, "only_a": [], "only_b": ["x"], "shape": [],
                                              "differ": [{"name": "sml_dt", "max_abs": 1e-7, "rel": 0.5, "share": 1.0, "size": 1}]}}}
        out = io.StringIO()
        with patch.object(ar, "resolve", side_effect=[ta, tb]), patch.object(ar, "remote_reduce", return_value=receipt) as rr, redirect_stdout(out):
            self.assertEqual(ar.main(["bpdiff", "n001pe", "n002po", "--step", "20"]), 0)
        self.assertEqual(rr.call_args[0][3][:3], ["/s/b", "--step", "20"])
        self.assertIn("sml_dt", out.getvalue())
        self.assertIn("3 identical, 1 differ", out.getvalue())

    def test_movie_zoom_target_is_the_strongest_turbulence(self) -> None:
        from analysis.plot import torusmovie as tmv
        r, z = np.meshgrid(np.linspace(1.0, 2.0, 41), np.linspace(-0.02, 0.02, 3))
        r, z = r.ravel(), z.ravel()
        psin = ((r - 1.0) ** 2).astype(np.float32)                  # outboard side of an axis at R = 1
        amp = np.exp(-((psin - 0.5) / 0.05) ** 2)
        wave = np.sin(np.arange(6))[:, None] * amp[None, :]
        d = {"m_r": r, "m_z": z, "m_psin": psin, "m_region": np.ones(len(r), int), "axis": np.array([1.0, 0.0]),
             "steps": np.arange(6), "plane_a": wave, "plane_b": wave}
        self.assertAlmostEqual(tmv.strongest_psin(d), 0.5, delta=0.03)

    def test_movie_hud_has_three_panels_and_coloured_transparent_pixels(self) -> None:
        from analysis.plot import torusmovie as tmv
        _synthetic_basic(self.dir / "b.npz")
        hud = tmv.HudPanel(str(self.dir / "b.npz"), g_scale=100)
        self.assertEqual(len(hud.panels), 3)
        img = hud.image(300, px=(320, 512))
        self.assertEqual(img.shape, (512, 320, 4))
        clear = img[..., 3] == 0
        self.assertTrue(clear.any())
        self.assertLess(img[..., :3][clear].mean(), 250)             # bled from the lines, not matplotlib's white
        self.assertEqual(tmv._floor_1sig(18.6), 10.0)

    def test_movie_credits_and_growth_onset(self) -> None:
        cfile = self.dir / "c.yaml"
        cfile.write_text("- scale: 1.5\n  lines: [A, 'B #1']\n- lines: [C]\n")
        self.assertEqual(ar.read_credits(str(cfile)), [(["A", "B #1"], 1.5), (["C"], 1.0)])
        _synthetic_basic(self.dir / "n001xx_basic.npz")
        t = ar.Target("n001xx", "perlmutter", "/s/a", self.dir, "completed", "n001xx")
        with patch.object(ar.Target, "data_dir", new=property(lambda s: self.dir)):
            lo, hi = ar._growth_onset(t, ar.argparse.Namespace(offline=True), [])
        amp = 1e-3 * np.exp(2.0e5 * np.arange(10, 401, 10) * 1e-7)
        self.assertEqual((lo, hi), (int(np.arange(10, 401, 10)[np.argmax(amp >= 0.05 * amp.max())]), 400))

    def test_list_names_every_recipe(self) -> None:
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(ar.main(["list"]), 0)
        for name in ar.RECIPES:
            self.assertIn(name, out.getvalue())


if __name__ == "__main__":
    unittest.main()
