"""Linear growth rate and real frequency of a single toroidal mode from XGC xgc.3d.*.bp.

Method
  c_n(t, node) = (1/nphi) sum_j f(j, node) exp(-i n phi_j)   over the planes of the wedge,
  using the file's own `phi` array, for f = dpot (and apars when present).
  Amplitude A(t) = sqrt(<|c_n|^2>) over mesh nodes with psi_N in [psi_lo, psi_hi]
  (psi_N = psi / eq_x_psi from xgc.mesh.bp and xgc.equil.bp).
  gamma = d ln A / dt, fitted by least squares over the last `--fit` fraction of the
  record (default 0.4), and also in sliding windows so a not-yet-exponential start or
  a saturating end is visible.  omega = -d arg(c_n)/dt at the node of peak amplitude
  (sign > 0: propagation toward +phi).  Time comes from the files' `time` variable [s].

Usage: python linear_growth_rate.py <run_dir> --n 20 [--psi 0.3 0.95] [--fit 0.4]
       [--var dpot] [--out result.json]
Runs on a login node: file access only.
"""
import argparse, glob, json, re
import numpy as np
from adios2 import FileReader


def read(path, *names):
    out = []
    with FileReader(path) as f:
        avail = f.available_variables()
        for nm in names:
            out.append(f.read(nm) if nm in avail else None)
    return out if len(out) > 1 else out[0]


def fit_slope(t, y):
    a = np.polyfit(t, y, 1)
    resid = y - np.polyval(a, t)
    return a[0], float(np.sqrt(np.mean(resid ** 2)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("run_dir")
    ap.add_argument("--n", type=int, required=True)
    ap.add_argument("--psi", type=float, nargs=2, default=(0.3, 0.95))
    ap.add_argument("--fit", type=float, default=0.4)
    ap.add_argument("--var", nargs="+", default=["dpot", "apars"])
    ap.add_argument("--out")
    a = ap.parse_args()

    d = a.run_dir.rstrip("/")
    files = sorted(glob.glob(f"{d}/xgc.3d.*.bp"), key=lambda p: int(re.findall(r"\.(\d+)\.bp$", p)[0]))
    psi = read(f"{d}/xgc.mesh.bp", "psi")
    xpsi = float(read(f"{d}/xgc.equil.bp", "eq_x_psi"))
    psin = psi / xpsi
    sel = (psin >= a.psi[0]) & (psin <= a.psi[1])

    t, steps, amp, peak_c = [], [], {v: [] for v in a.var}, {v: [] for v in a.var}
    for p in files:
        vals = read(p, "time", "phi", *a.var)
        tm, phi, fields = float(vals[0]), np.atleast_1d(vals[1]), vals[2:]
        t.append(tm)
        steps.append(int(re.findall(r"\.(\d+)\.bp$", p)[0]))
        ph = np.exp(-1j * a.n * phi)[:, None]
        for v, f in zip(a.var, fields):
            if f is None:
                amp[v].append(np.nan); peak_c[v].append(None); continue
            c = (f * ph).mean(axis=0)
            amp[v].append(float(np.sqrt(np.mean(np.abs(c[sel]) ** 2))))
            peak_c[v].append(c)
    t = np.array(t)

    res = {"run_dir": d, "n": a.n, "psi_range": list(a.psi), "nfiles": len(files),
           "step_first": steps[0], "step_last": steps[-1], "t_first_s": t[0], "t_last_s": t[-1], "vars": {}}
    for v in a.var:
        A = np.array(amp[v])
        if not np.isfinite(A).all() or (A <= 0).any():
            continue
        lnA = np.log(A)
        k0 = int(len(t) * (1 - a.fit))
        g, rms = fit_slope(t[k0:], lnA[k0:])
        # sliding-window growth rate (5 points)
        w = 5
        slide = [[steps[i + w // 2], fit_slope(t[i:i + w], lnA[i:i + w])[0]] for i in range(len(t) - w + 1)]
        # real frequency at the node of peak late amplitude
        cl = peak_c[v][-1]
        j = np.argmax(np.where(sel, np.abs(cl), 0))
        arg = np.unwrap(np.array([np.angle(c[j]) for c in peak_c[v][k0:]]))
        om, _ = fit_slope(t[k0:], arg)
        res["vars"][v] = {
            "gamma_per_s": g, "fit_rms_lnA": rms, "fit_steps": [steps[k0], steps[-1]],
            "omega_rad_per_s": -om, "f_kHz": -om / (2 * np.pi) / 1e3, "peak_psiN": float(psin[j]),
            "amp_first": float(A[0]), "amp_last": float(A[-1]),
            "amp": [[s, float(x)] for s, x in zip(steps, A)], "gamma_sliding": slide,
        }
        print(f"{v:6s} gamma = {g:.4e} /s  (fit rms lnA {rms:.3f}, steps {steps[k0]}-{steps[-1]})  "
              f"f = {-om / (2 * np.pi) / 1e3:+.2f} kHz at psi_N {psin[j]:.3f}  A {A[0]:.2e} -> {A[-1]:.2e}")
    if a.out:
        with open(a.out, "w") as fo:
            json.dump(res, fo, indent=1)


if __name__ == "__main__":
    main()
