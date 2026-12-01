"""Nonlinear dt convergence of A_par and phi from xgc.3d output (MIS_KW3 vs Midpoint, ECBC EM restart).

Same metric as the dAdt NN dt study (dAdt_prediction/scripts/dt_convergence.py), but computed from
xgc.3d.<gstep>.bp so that runs without the dadt_prediction diagnostic can be compared:
for every output, rms over planes and nodes with 0.2 < psi_N < 0.7 of the n != 0 part (toroidal mean removed)
of A_par = apars + aparh and of dpot. Every run restarts from n661po gstep 5000, so t = (gstep - 5000)*dt.
The reference is a half-dt Midpoint run (d0014po); each run's rms is divided by the reference rms interpolated
to the same time and averaged over t in [t_min, t_max] (transit times). The chaotic turbulence makes single-time
ratios scatter by about 2 %, so only the window average is meaningful.

Runs on a Polaris login node (file access only):
    python mis_nonlinear_dt.py --root /grand/TokamakProfile/shku --ref d0014po_dadt_dt_conv_0p5e_4:0.5 \
        Midpoint:1:n661po_ecbc_total_f_dadt_data MIS_KW3:2.25:d0181po_mis_ecbc_kw3_2p25x ... [--out f.json]
Each run is <label>:<dt/1e-4>:<directory>[,<continuation directory>...].
"""
import argparse, glob, json, os, re
import numpy as np
from adios2 import FileReader

DT0 = 1.0e-4
GSTEP0 = 5000


def psin_mask(run_dir, lo, hi):
    """Nodes with lo < psi_N < hi; psi_N = psi/psix from xgc.mesh.bp and xgc.units.bp."""
    with FileReader(os.path.join(run_dir, "xgc.mesh.bp")) as f:
        psi = np.asarray(f.read("psi"), dtype=float)
    with FileReader(os.path.join(run_dir, "xgc.units.bp")) as f:
        avail = f.available_variables()
        key = "psix" if "psix" in avail else "eq_x_psi"
        psix = float(np.asarray(f.read(key)).ravel()[0])
    pn = psi/psix
    return (pn > lo) & (pn < hi)


def series(run_dir, dt_mult, mask, gmax=None):
    files = glob.glob(os.path.join(run_dir, "xgc.3d.*.bp"))
    steps = sorted(int(re.findall(r"\.(\d+)\.bp$", p)[0]) for p in files)
    steps = [s for s in steps if s > GSTEP0 and (gmax is None or s <= gmax)]
    t, a_rms, p_rms = [], [], []
    for s in steps:
        with FileReader(os.path.join(run_dir, f"xgc.3d.{s:05d}.bp")) as f:
            A = np.asarray(f.read("apars"), dtype=float) + np.asarray(f.read("aparh"), dtype=float)
            P = np.asarray(f.read("dpot"), dtype=float)
        A = (A - A.mean(axis=0))[:, mask]
        P = (P - P.mean(axis=0))[:, mask]
        if not (np.all(np.isfinite(A)) and np.all(np.isfinite(P))):
            break
        t.append((s - GSTEP0)*dt_mult*DT0)
        a_rms.append(float(np.sqrt(np.mean(A*A))))
        p_rms.append(float(np.sqrt(np.mean(P*P))))
    return {"gstep": [s for s in steps[:len(t)]], "t": t, "A_rms": a_rms, "pot_rms": p_rms}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("runs", nargs="+")
    ap.add_argument("--root", default="/grand/TokamakProfile/shku")
    ap.add_argument("--ref", default="d0014po_dadt_dt_conv_0p5e_4:0.5")
    ap.add_argument("--psin", nargs=2, type=float, default=[0.2, 0.7])
    ap.add_argument("--t-min", type=float, default=0.005)
    ap.add_argument("--t-max", type=float, default=0.045)
    ap.add_argument("--out")
    a = ap.parse_args()

    ref_dir, ref_mult = a.ref.rsplit(":", 1)
    ref_dir = os.path.join(a.root, ref_dir)
    mask = psin_mask(ref_dir, *a.psin)
    ref = series(ref_dir, float(ref_mult), mask)
    rt = np.array(ref["t"])
    out = {"reference": {"dir": ref_dir, "dt_mult": float(ref_mult), **ref}, "runs": []}
    print(f"reference {os.path.basename(ref_dir)}: {len(rt)} outputs to t={rt[-1]:.4f}; "
          f"window {a.t_min}-{a.t_max} transit, psi_N {a.psin}, {int(mask.sum())} nodes")
    print(f"{'label':>9} {'dt/dt0':>7} {'run':>34} {'n':>4} {'t_end':>7} {'A/A_ref':>8} {'std':>6} {'phi/phi_ref':>11} {'std':>6}")
    for spec in a.runs:
        label, mult, d = spec.split(":", 2)
        # A continuation (restarted from another run's checkpoint) is given as dir1,dir2: later dirs win per gstep
        gmax = GSTEP0 + int(round(1.2*a.t_max/(float(mult)*DT0))) + 10
        merged = {}
        for part in d.split(","):
            p = series(os.path.join(a.root, part), float(mult), mask, gmax=gmax)
            for i, g in enumerate(p["gstep"]):
                merged[g] = (p["t"][i], p["A_rms"][i], p["pot_rms"][i])
        gs = sorted(merged)
        s = {"gstep": gs, "t": [merged[g][0] for g in gs], "A_rms": [merged[g][1] for g in gs],
             "pot_rms": [merged[g][2] for g in gs]}
        t = np.array(s["t"])
        sel = (t >= a.t_min) & (t <= min(a.t_max, rt[-1]))
        row = {"label": label, "dt_mult": float(mult), "dir": d, **s}
        if sel.any():
            ra = np.array(s["A_rms"])[sel]/np.interp(t[sel], rt, ref["A_rms"])
            rp = np.array(s["pot_rms"])[sel]/np.interp(t[sel], rt, ref["pot_rms"])
            row.update({"n_window": int(sel.sum()), "A_ratio": float(ra.mean()), "A_ratio_std": float(ra.std()),
                        "pot_ratio": float(rp.mean()), "pot_ratio_std": float(rp.std())})
            print(f"{label:>9} {float(mult):7.3f} {d[:34]:>34} {int(sel.sum()):4d} {t[-1]:7.4f} {ra.mean():8.4f} {ra.std():6.3f} {rp.mean():11.4f} {rp.std():6.3f}")
        else:
            print(f"{label:>9} {float(mult):7.3f} {d[:34]:>34}    0 {(t[-1] if len(t) else 0):7.4f}  (no outputs in the window)")
        out["runs"].append(row)
    if a.out:
        json.dump(out, open(a.out, "w"), indent=1)


if __name__ == "__main__":
    main()
