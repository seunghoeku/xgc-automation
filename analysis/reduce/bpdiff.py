"""Compare the ADIOS2 output of two runs variable by variable (adios2 + numpy).

usage: python bpdiff.py <dir_a> <dir_b> [--files F1,F2] [--step N] [--top 15]

Without --files: every xgc.*.bp present in both directories that is not a per-step output, compared
at its last step. --step N adds the per-step files xgc.<name>.<N>.bp of both runs. Prints one JSON:
per file the number of bit-identical numeric variables and, for the others, max|a-b|, the same
relative to max|a|, and the share of differing elements (largest relative difference first).
"""
import argparse
import json
import os
import re

import numpy as np

import xgcred as X

ap = argparse.ArgumentParser()
ap.add_argument("dir_a")
ap.add_argument("dir_b")
ap.add_argument("--files")
ap.add_argument("--step", type=int)
ap.add_argument("--top", type=int, default=15)
a = ap.parse_args()
FileReader = X.adios2.FileReader
STEP = re.compile(r"\.\d+\.bp$")


def last(reader, name, info):
    n = int(info.get("AvailableStepsCount", "1"))
    return reader.read(name, step_selection=[n - 1, 1]) if n > 1 else reader.read(name)


def compare(pa, pb):
    out = {"identical": 0, "differ": [], "only_a": [], "only_b": [], "shape": []}
    with FileReader(pa) as ra, FileReader(pb) as rb:
        va, vb = ra.available_variables(), rb.available_variables()
        for name in sorted(set(va) | set(vb)):
            if name not in vb:
                out["only_a"].append(name)
                continue
            if name not in va:
                out["only_b"].append(name)
                continue
            if va[name].get("Type") == "string":
                continue
            x, y = np.asarray(last(ra, name, va[name])), np.asarray(last(rb, name, vb[name]))
            if x.shape != y.shape:
                out["shape"].append([name, list(x.shape), list(y.shape)])
                continue
            if x.size == 0 or not np.issubdtype(x.dtype, np.number):
                continue
            d = np.abs(x.astype(np.float64) - y.astype(np.float64))
            dmax = float(np.nanmax(d)) if np.isfinite(d).any() else float("nan")
            if dmax == 0.0:
                out["identical"] += 1
                continue
            scale = float(np.nanmax(np.abs(x.astype(np.float64))))
            out["differ"].append({"name": name, "max_abs": dmax, "rel": dmax / scale if scale > 0 else None,
                                  "share": round(float(np.count_nonzero(d)) / d.size, 6), "size": int(d.size)})
    out["n_differ"] = len(out["differ"])
    out["differ"] = sorted(out["differ"], key=lambda e: -(e["rel"] or 0.0))[: a.top]
    return out


if a.files:
    names = a.files.split(",")
else:
    names = sorted(f for f in os.listdir(a.dir_a) if f.startswith("xgc.") and f.endswith(".bp") and not STEP.search(f)
                   and os.path.exists(os.path.join(a.dir_b, f)))
if a.step is not None:
    for f in sorted(os.listdir(a.dir_a)):
        m = re.match(r"(xgc\.\w+)\.(\d+)\.bp$", f)
        if m and int(m.group(2)) == a.step and os.path.exists(os.path.join(a.dir_b, f)) and f not in names:
            names.append(f)
res = {"dir_a": a.dir_a, "dir_b": a.dir_b, "files": {}}
for f in names:
    try:
        res["files"][f] = compare(os.path.join(a.dir_a, f), os.path.join(a.dir_b, f))
    except Exception as exc:
        res["files"][f] = {"error": str(exc)[:300]}
print("XGC_ANALYZE_RESULT " + json.dumps(res).replace("NaN", "null"))
