"""Time-step convergence of a linear mode from linear_growth_rate.py results.

Each input is a JSON file written by `linear_growth_rate.py --out` for one run, labelled
`<scheme>:<dt>:<path>`. For every scheme the runs are sorted by dt. The mode amplitude history
(amp[step]) is converted to time with the run's own output interval, ln A is interpolated onto the
output times of the coarsest run (restricted to the common time range), and the error of each run is the
RMS of ln A - ln A_ref over those times, where the reference is the finest-dt run of the same scheme. The
observed order between consecutive dt values h1 > h2 is log(e1/e2)/log(h1/h2) for the ln A error and for
|gamma(h) - gamma_ref|. The gamma of each run is the linear_growth_rate.py fit (late part of the record).

Usage: python dt_convergence.py Midpoint:0.005:a.json Midpoint:0.0025:b.json ... [--var dpot] [--out f.json]
"""
import argparse, json, math
from collections import defaultdict
import numpy as np


def load(path, var):
    d = json.load(open(path))
    v = d["vars"][var]
    steps = np.array([s for s, _ in v["amp"]], dtype=float)
    amp = np.array([x for _, x in v["amp"]], dtype=float)
    dt_s = (d["t_last_s"] - d["t_first_s"])/(d["step_last"] - d["step_first"])
    t = d["t_first_s"] + (steps - d["step_first"])*dt_s
    return {"t": t, "lnA": np.log(amp), "gamma": v["gamma_per_s"], "f_kHz": v["f_kHz"]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("runs", nargs="+")
    ap.add_argument("--var", default="dpot")
    ap.add_argument("--out")
    a = ap.parse_args()

    by_scheme = defaultdict(list)
    for spec in a.runs:
        scheme, dt, path = spec.split(":", 2)
        r = load(path, a.var)
        r.update({"dt": float(dt), "path": path})
        by_scheme[scheme].append(r)

    result = {}
    for scheme, runs in by_scheme.items():
        runs.sort(key=lambda r: -r["dt"])
        ref = runs[-1]
        coarse = runs[0]
        t0 = max(r["t"][0] for r in runs)
        t1 = min(r["t"][-1] for r in runs)
        tc = coarse["t"][(coarse["t"] >= t0) & (coarse["t"] <= t1)]
        ref_lnA = np.interp(tc, ref["t"], ref["lnA"])
        rows = []
        for r in runs:
            lnA = np.interp(tc, r["t"], r["lnA"])
            rows.append({"dt": r["dt"], "gamma": r["gamma"], "f_kHz": r["f_kHz"],
                         "err_lnA_rms": float(np.sqrt(np.mean((lnA - ref_lnA)**2))),
                         "err_gamma": abs(r["gamma"] - ref["gamma"])})
        for i in range(len(rows) - 2):  # the reference itself has zero error
            h1, h2 = rows[i]["dt"], rows[i + 1]["dt"]
            for key in ("err_lnA_rms", "err_gamma"):
                e1, e2 = rows[i][key], rows[i + 1][key]
                rows[i]["order_" + key] = (math.log(e1/e2)/math.log(h1/h2)) if (e1 > 0 and e2 > 0) else None
        result[scheme] = {"reference_dt": ref["dt"], "n_common_times": int(len(tc)), "rows": rows}

        print(f"\n{scheme} (reference dt={ref['dt']}, {len(tc)} common output times)")
        print(f"{'dt':>10} {'gamma (1/s)':>14} {'f (kHz)':>9} {'err lnA':>11} {'order':>7} {'|dgamma|':>11} {'order':>7}")
        for r in rows:
            o1 = r.get("order_err_lnA_rms")
            o2 = r.get("order_err_gamma")
            print(f"{r['dt']:>10.5g} {r['gamma']:>14.5e} {r['f_kHz']:>9.2f} {r['err_lnA_rms']:>11.3e} "
                  f"{(f'{o1:.2f}' if o1 is not None else '-'):>7} {r['err_gamma']:>11.3e} {(f'{o2:.2f}' if o2 is not None else '-'):>7}")
    if a.out:
        json.dump(result, open(a.out, "w"), indent=1)


if __name__ == "__main__":
    main()
