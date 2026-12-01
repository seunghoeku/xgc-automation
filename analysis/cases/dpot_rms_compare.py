"""Compare the RMS and max of dpot (and apars when present) over time between XGC runs.

For each run directory, reads every xgc.3d.<step>.bp, computes RMS and max |f| over all planes and mesh
nodes for each requested variable, and prints a table aligned on the simulation time (`time` variable).
Runs whose output times differ (e.g. different sml_dt) are matched to the first run's times within 1e-3
of its output interval. Intended for statistical agreement checks between time-stepping schemes.

Usage: python dpot_rms_compare.py <run_dir_ref> <run_dir> [<run_dir> ...] [--var dpot apars] [--out f.json]
Runs on a login node (file access only).
"""
import argparse, glob, json, re
import numpy as np
from adios2 import FileReader


def series(run_dir, names):
    files = sorted(glob.glob(f"{run_dir.rstrip('/')}/xgc.3d.*.bp"), key=lambda p: int(re.findall(r"\.(\d+)\.bp$", p)[0]))
    out = {"time": [], "step": []}
    for n in names:
        out[n + "_rms"] = []
        out[n + "_max"] = []
    for p in files:
        with FileReader(p) as f:
            avail = f.available_variables()
            out["time"].append(float(f.read("time")))
            out["step"].append(int(re.findall(r"\.(\d+)\.bp$", p)[0]))
            for n in names:
                if n in avail:
                    v = np.asarray(f.read(n), dtype=float)
                    out[n + "_rms"].append(float(np.sqrt(np.mean(v*v))))
                    out[n + "_max"].append(float(np.max(np.abs(v))))
                else:
                    out[n + "_rms"].append(float("nan"))
                    out[n + "_max"].append(float("nan"))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("runs", nargs="+")
    ap.add_argument("--var", nargs="+", default=["dpot", "apars"])
    ap.add_argument("--every", type=int, default=1, help="print every n-th reference time")
    ap.add_argument("--out")
    a = ap.parse_args()
    data = [series(r, a.var) for r in a.runs]
    ref = data[0]
    tref = np.array(ref["time"])
    dt_out = np.min(np.diff(tref)) if len(tref) > 1 else 1.0
    header = f"{'step_ref':>8} {'time':>12}"
    for i in range(len(a.runs)):
        for n in a.var:
            header += f" {n+'_rms['+str(i)+']':>16}"
    print(header)
    for j in range(0, len(tref), a.every):
        line = f"{ref['step'][j]:8d} {tref[j]:12.5e}"
        for d in data:
            t = np.array(d["time"])
            k = int(np.argmin(np.abs(t - tref[j]))) if len(t) else -1
            ok = k >= 0 and abs(t[k] - tref[j]) < 1e-3*dt_out
            for n in a.var:
                line += f" {d[n+'_rms'][k]:16.6e}" if ok else f" {'-':>16}"
        print(line)
    if a.out:
        json.dump({"runs": a.runs, "series": data}, open(a.out, "w"), indent=1)


if __name__ == "__main__":
    main()
