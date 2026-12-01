"""``xgc-analyze``: run a named analysis recipe on a catalogued simulation.

One command replaces the per-run reduce/plot scripts:

    xgc-analyze list
    xgc-analyze state   n720pe
    xgc-analyze basic   n720pe [--window 1300:1800]
    xgc-analyze compare n720pe n716pe --window 1300:1800

A recipe resolves the simulation id to its machine and remote directory from
the catalog, runs the reducer there (``analysis/reduce/``; numpy + adios2
only), pulls the small npz into the data directory, draws the figures locally
(``analysis/plot/``) and writes the numbers as JSON into the catalog. What it
prints is a short text digest: read that, open figures only when needed.

Raw ``.bp`` output never leaves the machine. Reducers are file-access
dominant and run on the login node under the six-hour rule
(``docs/data-analysis.md``); the index of recipes is ``analysis/README.md``.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from tools import catalog_sync
from tools import data_analyzer as da
from tools import machines as m
from tools import paths
from tools import provenance as prov
from tools import simulation_catalog as sc
from tools import ssh

REDUCE_DIR = paths.PROJECT_ROOT / "analysis" / "reduce"
REMOTE_SUBDIR = "analysis/xgc_analyze"
MAX_PULL_BYTES = 400_000_000
DEFAULT_TIMEOUT = 1800.0
SETTLED = {"completed", "failed", "cancelled", "archived", "interrupted"}

RECIPES: dict[str, dict[str, str]] = {
    "state": {
        "what": "step reached, s/step, output series, checkpoints (no field data read)",
        "reads": "units, oneddiag gstep/time, input, directory listings",
    },
    "basic": {
        "what": "profiles, pot00/Er, n!=0 amplitude and n-spectrum, heat/particle flows, dphi snapshot",
        "reads": "oneddiag, volumes, mesh, bfield, xgc.3d.* (xgc.2d.* for XGCa)",
    },
    "compare": {
        "what": "two or more runs side by side over one gstep window (uses each run's basic reduction)",
        "reads": "basic npz of each run",
    },
}


class AnalysisError(RuntimeError):
    pass


@dataclass
class Target:
    rid: str
    machine: str | None
    remote_dir: str | None
    summaries: Path          # catalog side: numbers JSON
    status: str | None
    label: str

    @property
    def data_dir(self) -> Path:
        """Data-directory twin of ``summaries`` (npz, PNG)."""
        return paths.product_target(self.summaries / "x.npz").parent

    def npz(self, recipe: str) -> Path:
        return self.data_dir / f"{self.rid}_{recipe}.npz"


def resolve(rid: str, machine: str | None = None, remote_dir: str | None = None) -> Target:
    """Catalog record -> where the run lives and where its products go.

    Products of one simulation always go under its FIRST scheduler run, so the
    location does not move when a restart job is attached later.
    """
    rec = sc.find_record(rid)
    runs = (rec or {}).get("runs") or []
    summaries = None
    for run in runs:
        found = prov.find_record(paths.RUNS_DIR, str(run.get("run_id", "")))
        if found:
            summaries = found[0] / "summaries"
            break
    if summaries is None:
        summaries = paths.RUNS_DIR / "notebook" / rid / "summaries"
    if rec is not None:
        machine = machine or (runs[-1].get("machine") if runs else None) or ((rec.get("machines") or [None])[-1])
        remote_dir = (remote_dir or (rec.get("remote_dirs") or {}).get(machine)
                      or next((r.get("remote_run_dir") for r in reversed(runs) if r.get("machine") == machine), None))
    return Target(rid=rid, machine=machine, remote_dir=remote_dir, summaries=summaries,
                  status=(rec or {}).get("status"), label=rid)


# ---- remote side ---------------------------------------------------------------
def remote_reduce(t: Target, script: str, out_name: str | None, extra: list[str], timeout: float) -> dict[str, Any]:
    """Copy one reducer next to the run and execute it; return its JSON receipt."""
    if not t.machine or not t.remote_dir:
        raise AnalysisError(f"{t.rid}: no machine / remote directory in the catalog; pass --machine and --remote-dir")
    policy = da.analysis_execution_policy(da.FILE_ACCESS_DOMINANT, timeout)
    if not policy["login_node_allowed"]:
        raise AnalysisError(policy["reason"])
    cfg = m.get_machine(t.machine)
    host = ssh.host_for(cfg)
    analysis = cfg.get("analysis") or {}
    python = analysis.get("python", "python3")
    wdir = f"{t.remote_dir.rstrip('/')}/{REMOTE_SUBDIR}"
    ssh.mkdir_p(host, wdir)
    for name in ("xgcred.py", script):
        ssh.write_file(host, f"{wdir}/{name}", (REDUCE_DIR / name).read_text(encoding="utf-8"))
    argv = [python, f"{wdir}/{script}", t.remote_dir]
    if out_name:
        argv.append(f"{wdir}/{out_name}")
    result = ssh.run(host, argv + extra, timeout=timeout, env_script=analysis.get("env_script"))
    receipt = None
    for line in result.stdout.splitlines():
        if line.startswith("XGC_ANALYZE_RESULT "):
            receipt = json.loads(line.split(" ", 1)[1])
    if not result.ok or receipt is None:
        detail = (result.stderr or result.stdout).strip()[-1500:]
        raise AnalysisError(f"{t.rid}: remote {script} failed on {t.machine} (rc={result.returncode}): {detail}")
    receipt["remote_work_dir"] = wdir
    return receipt


def fetch_npz(t: Target, recipe: str, extra: list[str], timeout: float) -> dict[str, Any]:
    receipt = remote_reduce(t, f"{recipe}.py", f"{t.rid}_{recipe}.npz", extra, timeout)
    if receipt["bytes"] > MAX_PULL_BYTES:
        raise AnalysisError(f"{t.rid}: reduction is {receipt['bytes']} bytes, above the {MAX_PULL_BYTES} pull ceiling")
    local = t.npz(recipe)
    local.parent.mkdir(parents=True, exist_ok=True)
    cfg = m.get_machine(t.machine)
    ssh.pull(ssh.host_for(cfg), receipt["out"], str(local))
    return receipt


def ensure_basic(t: Target, args: argparse.Namespace) -> str:
    """Make sure the local basic npz exists and is current; say what was done."""
    local = t.npz("basic")
    if args.offline or (local.exists() and t.status in SETTLED and not args.refresh):
        if not local.exists():
            raise AnalysisError(f"{t.rid}: no local reduction at {local} (drop --offline)")
        return f"{t.rid}: using local reduction (run {t.status or 'state unknown'}; --refresh to re-reduce)"
    extra = ["--force"] if args.force else []
    if args.stride > 1:
        extra += ["--stride", str(args.stride)]
    r = fetch_npz(t, "basic", extra, args.timeout)
    return (f"{t.rid}: reduced on {t.machine}: {r['records_1d']} 1D records, {r['files_3d']} {r['series']} files "
            f"({r['files_3d_new']} new), {r['bytes'] / 1e6:.1f} MB")


# ---- catalog side --------------------------------------------------------------
def _commit() -> str | None:
    try:
        out = subprocess.run(["git", "-C", str(paths.PROJECT_ROOT), "rev-parse", "--short", "HEAD"],
                             capture_output=True, text=True, timeout=10)
        return out.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


@catalog_sync.synced(lambda result, **k: f"analysis {k.get('name', '')}")
def save_numbers(path: Path, name: str, document: dict[str, Any]) -> dict[str, Any]:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, indent=1) + "\n", encoding="utf-8")
    return {"written": True, "path": str(path)}


def _document(recipe: str, numbers: dict[str, Any], sources: list[Path]) -> dict[str, Any]:
    return {"recipe": recipe, "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "command": "xgc-analyze " + " ".join(sys.argv[1:]), "automation_commit": _commit(),
            "sources": [str(s) for s in sources], **numbers}


def _age(minutes: float) -> str:
    if minutes < 120:
        return f"{minutes:.0f} min"
    return f"{minutes / 60:.1f} h" if minutes < 2880 else f"{minutes / 1440:.1f} d"


def _window(text: str | None) -> tuple[int, int] | None:
    if not text:
        return None
    lo, hi = text.split(":")
    return int(lo), int(hi)


def _cached(json_path: Path, sources: list[Path], replot: bool) -> dict[str, Any] | None:
    if replot or not json_path.exists():
        return None
    if any(s.stat().st_mtime > json_path.stat().st_mtime for s in sources):
        return None
    try:
        return json.loads(json_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _report(doc: dict[str, Any], json_path: Path, notes: list[str], cached: bool) -> None:
    for n in notes:
        print(n)
    print("\n".join(doc.get("digest", [])))
    figs = doc.get("figures", [])
    if figs:
        print(f"figures ({len(figs)}): {Path(figs[0]).parent}/")
        print("  " + "  ".join(Path(f).name for f in figs))
    print(f"numbers{' (cached; --replot to redo)' if cached else ''}: {json_path}")


# ---- recipes -------------------------------------------------------------------
def run_state(args: argparse.Namespace) -> int:
    for rid in args.ids:
        t = resolve(rid, args.machine, args.remote_dir)
        s = remote_reduce(t, "state.py", None, [], min(args.timeout, 600.0))
        if args.json:
            print(json.dumps(s, indent=1))
            continue
        inp, od = s.get("input", {}), s.get("oneddiag", {})
        print(f"{rid} on {t.machine} (catalog status {t.status}): {s['run_dir']}")
        if od:
            mstep = inp.get("sml_mstep")
            print(f"  gstep {od['gstep_first']}..{od['gstep_last']}" + (f" of sml_mstep {mstep}" if mstep else "")
                  + f", t = {od['time_last_ms']:.4g} ms, {od['records_after_dedup']} 1D records"
                  + (f" ({od['restart_overlaps']} restart overlaps dropped)" if od["restart_overlaps"] else "")
                  + f", last write {_age(od['age_minutes'])} ago")
        for stem, v in s.get("series", {}).items():
            print(f"  {stem}: {v['count']} files, step {v['step_first']}..{v['step_last']}, {v['last_size_MB']} MB each, "
                  f"last {_age(v['age_minutes'])} ago" + (f", {v['sec_per_step_recent']} s/step recent" if "sec_per_step_recent" in v else ""))
        ck = s.get("checkpoints", [])
        if ck:
            print(f"  checkpoints: {', '.join(str(c['step']) for c in ck)} ({s['checkpoints_total_GB']} GB total)")
        if inp:
            print("  input: " + ", ".join(f"{k}={v}" for k, v in inp.items()))
        if s.get("logs_newest"):
            print("  newest logs: " + ", ".join(s["logs_newest"]))
    return 0


def run_basic(args: argparse.Namespace) -> int:
    from analysis.lib.basicdata import Basic
    from analysis.plot import basic as plot_basic

    for rid in args.ids:
        t = resolve(rid, args.machine, args.remote_dir)
        notes = [ensure_basic(t, args)]
        b = Basic(t.npz("basic"), rid=rid)
        window = _window(args.window)
        tag = f"{rid}_basic_g{int(b.gstep[-1])}" + (f"_w{window[0]}-{window[1]}" if window else "")
        json_path = t.summaries / f"{tag}.json"
        doc = _cached(json_path, [t.npz("basic")], args.replot)
        cached = doc is not None
        if doc is None:
            numbers = plot_basic.make(b, str(t.data_dir / tag), window)
            doc = _document("basic", numbers, [t.npz("basic")])
            save_numbers(json_path, tag, doc)
        _report(doc, json_path, notes, cached)
    return 0


def run_compare(args: argparse.Namespace) -> int:
    from analysis.lib.basicdata import Basic, default_window
    from analysis.plot import compare as plot_compare

    if len(args.ids) < 2:
        raise AnalysisError("compare needs at least two simulation ids")
    targets = [resolve(rid) for rid in args.ids]
    notes = [ensure_basic(t, args) for t in targets]
    labels = dict(x.split("=", 1) for x in (args.label or []))
    runs = [Basic(t.npz("basic"), rid=t.rid, label=f"{t.rid}: {labels[t.rid]}" if t.rid in labels else t.rid) for t in targets]
    window = _window(args.window) or default_window(runs)
    tag = "cmp_" + "_".join(args.ids) + f"_w{window[0]}-{window[1]}" + (f"_p{args.pstep}" if args.pstep else "")
    first = targets[0]
    json_path = first.summaries / f"{tag}.json"
    sources = [t.npz("basic") for t in targets]
    doc = _cached(json_path, sources, args.replot)
    cached = doc is not None
    if doc is None:
        numbers = plot_compare.make(runs, str(first.data_dir / tag), window, args.pstep)
        doc = _document("compare", numbers, sources)
        save_numbers(json_path, tag, doc)
    _report(doc, json_path, notes, cached)
    return 0


def run_list(_: argparse.Namespace) -> int:
    for name, r in RECIPES.items():
        print(f"{name:8s} {r['what']}\n{'':8s} reads: {r['reads']}")
    print("index and options: analysis/README.md")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="xgc-analyze", description="Run a named analysis recipe on catalogued XGC simulations.")
    sub = ap.add_subparsers(dest="recipe", required=True)
    sub.add_parser("list", help="recipes and what they read").set_defaults(fn=run_list)

    def common(p: argparse.ArgumentParser, many: bool = True) -> None:
        p.add_argument("ids", nargs="+", metavar="SIMULATION_ID")
        p.add_argument("--machine", help="override the catalog's machine")
        p.add_argument("--remote-dir", help="override the catalog's remote directory (one id only)")
        p.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT, help="remote time limit in seconds")
        p.add_argument("--no-sync", action="store_true", help="do not commit/push the catalog")

    p = sub.add_parser("state", help=RECIPES["state"]["what"])
    common(p)
    p.add_argument("--json", action="store_true", help="print the full JSON instead of the digest")
    p.set_defaults(fn=run_state)

    def reduction(p: argparse.ArgumentParser) -> None:
        p.add_argument("--window", metavar="LO:HI", help="gstep window for averages (default: last 30%% of the run)")
        p.add_argument("--refresh", action="store_true", help="re-reduce a settled run too (new files only)")
        p.add_argument("--force", action="store_true", help="re-reduce from scratch, ignoring the remote cache")
        p.add_argument("--offline", action="store_true", help="use the local reduction, no ssh")
        p.add_argument("--stride", type=int, default=1, help="read every N-th 3D file")
        p.add_argument("--replot", action="store_true", help="redo figures and numbers even if they exist")

    p = sub.add_parser("basic", help=RECIPES["basic"]["what"])
    common(p)
    reduction(p)
    p.set_defaults(fn=run_basic)

    p = sub.add_parser("compare", help=RECIPES["compare"]["what"])
    common(p)
    reduction(p)
    p.add_argument("--pstep", type=int, help="gstep of the profile panels (default: window end)")
    p.add_argument("--label", action="append", metavar="ID=TEXT", help="legend text for one run; repeatable")
    p.set_defaults(fn=run_compare)

    args = ap.parse_args(argv)
    if getattr(args, "no_sync", False):
        catalog_sync.disable_for_process()
    if getattr(args, "remote_dir", None) and len(args.ids) != 1:
        ap.error("--remote-dir takes exactly one simulation id")
    try:
        return args.fn(args)
    except (AnalysisError, ssh.SSHError, da.DataAnalysisError, KeyError) as exc:
        print(f"xgc-analyze: {exc}", file=sys.stderr)
        return 1
    except ModuleNotFoundError as exc:
        print(f"xgc-analyze: {exc}; figures need numpy and matplotlib (uv sync --extra analysis)", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
