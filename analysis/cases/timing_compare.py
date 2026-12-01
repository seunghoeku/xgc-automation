"""Compare GPTL timers of two XGC runs (e.g. Midpoint vs MIS_KW3 time stepping).

Reads the latest `timing/timing_<step>.txt_stats` of each run directory (GPTL global statistics),
takes the per-timer max wall time over ranks (`wallmax`), divides by the number of main-loop steps
covered by that file, and prints seconds per step for each run and their ratio. Stage timers
(`ipcN:PUSHE`, `ipcN:PUSHI`) are also summed over stages.

Usage: python timing_compare.py <run_dir_a> <run_dir_b> [--labels A B] [--out result.json]
Runs on a login node (file access only), or locally on copied timing files.
"""
import argparse, glob, json, os, re

TIMERS = ["MAIN_LOOP", "SOLVE_FOR_FIELDS", "GET_POT_GRAD", "COMBINE_STAGE_FIELDS", "IPC_LOOP",
          "SHIFT", "F_SOURCE", "PUSH_AS", "DIAGNOSIS", "CHARGEI", "CHARGEE", "POISSON"]
STAGE_TIMERS = ["PUSHE", "PUSHI"]


def latest_stats(run_dir):
    # Step-numbered files only (timing_all covers the whole run including setup)
    files = [p for p in glob.glob(os.path.join(run_dir, "timing", "timing_*.txt_stats"))
             if re.search(r"timing_\d+\.txt_stats$", p)]
    if not files:
        raise SystemExit(f"no timing stats in {run_dir}/timing")
    return max(files, key=lambda p: int(re.findall(r"timing_(\d+)\.txt_stats", p)[0]))


def parse_stats(path):
    """Return {timer: (count, wallmax)} from a GPTL global statistics file."""
    out = {}
    pat = re.compile(r'^\s*"([^"]+)"\s+\S\s+(\d+)\s+(\d+)\s+(\S+)\s+(\S+)\s+(\S+)')
    with open(path) as f:
        for line in f:
            m = pat.match(line)
            if m:
                name = m.group(1)
                if name in out:
                    continue  # keep the first (top-level) occurrence
                out[name] = (float(m.group(4)), float(m.group(6)))
    return out


def per_step(run_dir):
    path = latest_stats(run_dir)
    stats = parse_stats(path)
    nproc_main = stats.get("MAIN_LOOP", (0, 0))[0]
    procs = int(re.search(r"\(\s*(\d+) MPI TASKS\)", open(path).read()).group(1))
    nsteps = nproc_main/procs if procs else 0
    res = {"stats_file": path, "steps": nsteps, "per_step_s": {}}
    if nsteps <= 0:
        return res
    for t in TIMERS:
        if t in stats:
            res["per_step_s"][t] = stats[t][1]/nsteps
    for t in STAGE_TIMERS:
        total = 0.0
        for k in range(1, 5):
            key = f"ipc{k}:{t}"
            if key in stats:
                res["per_step_s"][key] = stats[key][1]/nsteps
                total += stats[key][1]/nsteps
        if total > 0:
            res["per_step_s"][f"all_stages:{t}"] = total
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("run_a")
    ap.add_argument("run_b")
    ap.add_argument("--labels", nargs=2, default=["A", "B"])
    ap.add_argument("--out")
    a = ap.parse_args()
    ra, rb = per_step(a.run_a), per_step(a.run_b)
    keys = list(dict.fromkeys(list(ra["per_step_s"]) + list(rb["per_step_s"])))
    print(f"steps: {a.labels[0]}={ra['steps']:.0f}  {a.labels[1]}={rb['steps']:.0f}")
    print(f"{'timer':<24}{a.labels[0]+' s/step':>16}{a.labels[1]+' s/step':>16}{'ratio B/A':>12}")
    table = {}
    for k in keys:
        va, vb = ra["per_step_s"].get(k), rb["per_step_s"].get(k)
        ratio = (vb/va) if (va and vb) else None
        table[k] = {"a": va, "b": vb, "ratio": ratio}
        fa = f"{va:16.4f}" if va is not None else f"{'-':>16}"
        fb = f"{vb:16.4f}" if vb is not None else f"{'-':>16}"
        fr = f"{ratio:12.3f}" if ratio is not None else f"{'-':>12}"
        print(f"{k:<24}{fa}{fb}{fr}")
    if a.out:
        json.dump({"labels": a.labels, "a": ra, "b": rb, "table": table}, open(a.out, "w"), indent=1)


if __name__ == "__main__":
    main()
