"""Where is this run? Step reached, speed, output series, checkpoints.

usage: python state.py <run_dir>

Prints one JSON document; reads only xgc.units.bp, the gstep/time records of
xgc.oneddiag.bp, the ``input`` namelist and directory listings. No field data
is opened, so this is safe on a login node at any run size.
Seconds per step come from the modification times of the newest per-step
output files, so they include everything between two outputs (I/O, restarts).
"""
import json
import os
import re
import sys
import time

import numpy as np

import xgcred as X

run_dir = sys.argv[1].rstrip("/")
now = time.time()
res = {"run_dir": run_dir, "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))}

# ---- input namelist: the few keys that say how far the run is meant to go ----
want = ("sml_mstep", "sml_dt", "sml_restart", "sml_nphi_total", "sml_wedge_n", "sml_monte_num",
        "diag_1d_period", "diag_3d_period", "diag_f3d_period", "diag_f0_period", "sml_restart_write_period")
inp = {}
try:
    for line in open(os.path.join(run_dir, "input"), errors="ignore"):
        m = re.match(r"\s*(\w+)\s*=\s*([^!\n]+)", line)
        if m and m.group(1).lower() in want:
            inp[m.group(1).lower()] = m.group(2).strip().rstrip(",")
except OSError:
    pass
res["input"] = inp

# ---- oneddiag: records, step and time reached --------------------------------
od_path = os.path.join(run_dir, "xgc.oneddiag.bp")
if X.adios2 is not None and os.path.exists(od_path):
    try:
        res["units"] = X.read_units(run_dir)
    except Exception as exc:
        res["units_error"] = str(exc)
    try:
        with X.adios2.FileReader(od_path) as f:
            n = int(f.available_variables()["gstep"]["AvailableStepsCount"])
            g = np.ravel(f.read("gstep", step_selection=[0, n])).astype(int)
            t = np.ravel(f.read("time", step_selection=[0, n]))
        keep = X.keep_last_per_gstep(g)
        res["oneddiag"] = {
            "records": int(n), "records_after_dedup": int(len(keep)),
            "restart_overlaps": int(n - len(keep)),
            "gstep_first": int(g[keep[0]]), "gstep_last": int(g[keep[-1]]),
            "time_last_ms": float(t[keep[-1]] * 1e3),
            "age_minutes": round((now - X.bp_mtime(od_path)) / 60, 1),
        }
    except Exception as exc:
        res["oneddiag_error"] = str(exc)

# ---- per-step series ---------------------------------------------------------
series = {}
for stem in ("xgc.3d", "xgc.2d", "xgc.f3d", "xgc.f2d", "xgc.f0", "xgc.fsourcediag"):
    fs = X.step_files(run_dir, stem)
    if not fs:
        continue
    s = {"count": len(fs), "step_first": fs[0][0], "step_last": fs[-1][0],
         "age_minutes": round((now - X.bp_mtime(fs[-1][1])) / 60, 1),
         "last_size_MB": round(X.bp_size(fs[-1][1]) / 1e6, 1)}
    tail = fs[-6:]
    if len(tail) >= 2 and tail[-1][0] > tail[0][0]:
        dt = X.bp_mtime(tail[-1][1]) - X.bp_mtime(tail[0][1])
        if dt > 0:
            s["sec_per_step_recent"] = round(dt / (tail[-1][0] - tail[0][0]), 2)
    series[stem] = s
res["series"] = series

# ---- checkpoints -------------------------------------------------------------
ck = []
rdir = os.path.join(run_dir, "restart_dir")
if os.path.isdir(rdir):
    for step, p in X.step_files(rdir, "xgc.restart"):
        ck.append({"step": step, "GB": round(X.bp_size(p) / 1e9, 1)})
res["checkpoints"] = ck
res["checkpoints_total_GB"] = round(sum(c["GB"] for c in ck), 1)

# ---- newest scheduler logs (names only) --------------------------------------
logs = []
for n in os.listdir(run_dir):
    if re.match(r"(slurm-\d+\.out|.*\.o\d+|.*\.OU|.*\.out)$", n) and os.path.isfile(os.path.join(run_dir, n)):
        logs.append((os.path.getmtime(os.path.join(run_dir, n)), n))
res["logs_newest"] = [n for _, n in sorted(logs)[-3:]]

print("XGC_ANALYZE_RESULT " + json.dumps(res))
