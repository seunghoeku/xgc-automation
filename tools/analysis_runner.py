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
INCREMENTAL = {"basic", "modes", "flux"}   # reducers that take --force / --stride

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
    "er": {
        "what": "outboard-midplane Er(psi, t) map, zonal part, band traces, ExB shearing rate; one or more runs",
        "reads": "basic npz of each run",
    },
    "modes": {
        "what": "per-n amplitude history and growth, n profile vs psi, (n, m) spectrum, PHYSICAL n after sideband remap, mode shapes",
        "reads": "xgc.3d.* (dpot, apars), mesh",
    },
    "flux": {
        "what": "heat/particle flow by channel (ExB n!=0, ExB n=0, mag drift, 3db) incl. the f0 part; one or more runs",
        "reads": "xgc.f3d.*, mesh, bfield",
    },
    "plane": {
        "what": "poloidal-plane maps of the n != 0 field at a few steps; one or more runs",
        "reads": "xgc.3d.* at the chosen steps",
    },
    "heatload": {
        "what": "wall power by species, wall map, q_par at each strike point with Eich fit (lambda_q, S)",
        "reads": "xgc.heatdiag2.bp, equil, bfieldm",
    },
    "freq": {
        "what": "frequency spectra on flux surfaces (LFS/HFS), n-f map at the outboard midplane, propagation direction",
        "reads": "xgc.3d.* in the window (whole field per sample: use --stride)",
    },
    "torus": {
        "what": "cut-away 3D torus rendering of the n != 0 field at one step (field-aligned interpolation between planes)",
        "reads": "one xgc.3d file, mesh (theta, qsafety); needs pyvista locally (--extra analysis3d)",
    },
    "movie": {
        "what": "torus movie for slides: camera walk, turbulence growing, zoom to the outboard midplane, 1D HUD (heat/particle flow, ExB shear), credit card",
        "reads": "xgc.3d.* in the step range (n != 0 field on the cut planes and a few flux surfaces), basic reduction; renders locally (--extra analysis3d)",
    },
    "bpdiff": {
        "what": "two runs variable by variable: which ADIOS2 variables differ and by how much (no figures)",
        "reads": "non-step xgc.*.bp of both runs (last step); --step N adds the per-step files",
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

    def npz(self, recipe: str, tag: str = "") -> Path:
        return self.data_dir / f"{self.rid}_{recipe}{tag}.npz"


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
def remote_reduce(t: Target, script: str, out_name: str | None, extra: list[str], timeout: float,
                  ship: tuple[str, ...] = (), python_key: str = "python") -> dict[str, Any]:
    """Copy one reducer next to the run and execute it; return its JSON receipt.

    ``ship`` names further files of analysis/reduce/ the script imports;
    ``python_key`` selects the interpreter from the machine's ``analysis``
    block (``render_python`` for scripts that draw with pyvista).
    """
    if not t.machine or not t.remote_dir:
        raise AnalysisError(f"{t.rid}: no machine / remote directory in the catalog; pass --machine and --remote-dir")
    policy = da.analysis_execution_policy(da.FILE_ACCESS_DOMINANT, timeout)
    if not policy["login_node_allowed"]:
        raise AnalysisError(policy["reason"])
    cfg = m.get_machine(t.machine)
    host = ssh.host_for(cfg)
    analysis = cfg.get("analysis") or {}
    python = analysis.get(python_key) or analysis.get("python", "python3")
    wdir = f"{t.remote_dir.rstrip('/')}/{REMOTE_SUBDIR}"
    ssh.mkdir_p(host, wdir)
    for name in ("xgcred.py", script, *ship):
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


# reducers that import further files of analysis/reduce/
SHIP: dict[str, tuple[str, ...]] = {"torus": ("torusrender.py",), "torusmovie": ("torusrender.py",)}


def fetch_npz(t: Target, recipe: str, extra: list[str], timeout: float, tag: str = "") -> dict[str, Any]:
    receipt = remote_reduce(t, f"{recipe}.py", t.npz(recipe, tag).name, extra, timeout, ship=SHIP.get(recipe, ()))
    if receipt["bytes"] > MAX_PULL_BYTES:
        raise AnalysisError(f"{t.rid}: reduction is {receipt['bytes']} bytes, above the {MAX_PULL_BYTES} pull ceiling")
    local = t.npz(recipe, tag)
    local.parent.mkdir(parents=True, exist_ok=True)
    cfg = m.get_machine(t.machine)
    ssh.pull(ssh.host_for(cfg), receipt["out"], str(local))
    return receipt


def ensure(t: Target, recipe: str, args: argparse.Namespace, extra: list[str] | None = None, tag: str = "") -> str:
    """Make sure the local npz of ``recipe`` exists and is current; say what was done.

    A settled run (completed, failed, ...) with a local npz is not re-reduced
    unless --refresh; a running one is refreshed on every call, and the
    reducers then read only the files that are new.
    """
    local = t.npz(recipe, tag)
    if args.offline or (local.exists() and t.status in SETTLED and not args.refresh):
        if not local.exists():
            raise AnalysisError(f"{t.rid}: no local reduction at {local} (drop --offline)")
        return f"{t.rid}: using local {recipe} reduction (run {t.status or 'state unknown'}; --refresh to re-reduce)"
    extra = list(extra or [])
    if args.force and recipe in INCREMENTAL:
        extra.append("--force")
    if getattr(args, "stride", 1) > 1 and recipe in INCREMENTAL:
        extra += ["--stride", str(args.stride)]
    r = fetch_npz(t, recipe, extra, args.timeout, tag)
    shown = ", ".join(f"{k} {r[k]}" for k in ("records_1d", "files_3d", "files_3d_new", "files_f3d", "files_f3d_new",
                                              "window", "surfaces", "steps", "records", "blocks", "samples",
                                              "resolution_kHz", "nyquist_kHz") if k in r)
    return f"{t.rid}: {recipe} reduced on {t.machine}: {shown}, {r['bytes'] / 1e6:.1f} MB"


def ensure_basic(t: Target, args: argparse.Namespace) -> str:
    return ensure(t, "basic", args)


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


def _clean(obj: Any) -> Any:
    """NaN / inf are not JSON: store them as null."""
    if isinstance(obj, dict):
        return {k: _clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_clean(v) for v in obj]
    if isinstance(obj, float) and obj != obj or obj in (float("inf"), float("-inf")):
        return None
    return obj


def _document(recipe: str, numbers: dict[str, Any], sources: list[Path]) -> dict[str, Any]:
    numbers = _clean(numbers)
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


def _finish(recipe: str, tag: str, first: Target, sources: list[Path], make, args: argparse.Namespace, notes: list[str]) -> int:
    """Draw (unless the same numbers already exist), store the numbers, print the digest."""
    json_path = first.summaries / f"{tag}.json"
    doc = _cached(json_path, sources, args.replot)
    cached = doc is not None
    if doc is None:
        first.data_dir.mkdir(parents=True, exist_ok=True)
        doc = _document(recipe, make(str(first.data_dir / tag)), sources)
        save_numbers(json_path, tag, doc)
    _report(doc, json_path, notes, cached)
    return 0


def _labels(args: argparse.Namespace) -> dict[str, str]:
    return dict(x.split("=", 1) for x in (getattr(args, "label", None) or []))


def _label(rid: str, labels: dict[str, str]) -> str:
    return f"{rid}: {labels[rid]}" if rid in labels else rid


def _wtag(window: tuple[int, int] | None) -> str:
    return f"_w{window[0]}-{window[1]}" if window else ""


def _targets(args: argparse.Namespace) -> list[Target]:
    return [resolve(rid, args.machine, args.remote_dir) for rid in args.ids]


def run_basic(args: argparse.Namespace) -> int:
    from analysis.lib.basicdata import Basic
    from analysis.plot import basic as plot

    for t in _targets(args):
        notes = [ensure(t, "basic", args)]
        b = Basic(t.npz("basic"), rid=t.rid, label=_label(t.rid, _labels(args)))
        window = _window(args.window)
        tag = f"{t.rid}_basic_g{int(b.gstep[-1])}{_wtag(window)}"
        _finish("basic", tag, t, [t.npz("basic")], lambda prefix: plot.make(b, prefix, window), args, notes)
    return 0


def _basics(args: argparse.Namespace, minimum: int = 1):
    from analysis.lib.basicdata import Basic, default_window

    targets = _targets(args)
    if len(targets) < minimum:
        raise AnalysisError(f"{args.recipe} needs at least {minimum} simulation ids")
    notes = [ensure(t, "basic", args) for t in targets]
    labels = _labels(args)
    runs = [Basic(t.npz("basic"), rid=t.rid, label=_label(t.rid, labels)) for t in targets]
    return targets, notes, runs, _window(args.window) or default_window(runs)


def run_compare(args: argparse.Namespace) -> int:
    from analysis.plot import compare as plot

    targets, notes, runs, window = _basics(args, 2)
    tag = "cmp_" + "_".join(args.ids) + _wtag(window) + (f"_p{args.pstep}" if args.pstep else "")
    return _finish("compare", tag, targets[0], [t.npz("basic") for t in targets],
                   lambda prefix: plot.make(runs, prefix, window, args.pstep), args, notes)


def run_er(args: argparse.Namespace) -> int:
    from analysis.plot import er as plot

    targets, notes, runs, window = _basics(args)
    tag = "er_" + "_".join(args.ids) + _wtag(window)
    return _finish("er", tag, targets[0], [t.npz("basic") for t in targets],
                   lambda prefix: plot.make(runs, prefix, window), args, notes)


def run_flux(args: argparse.Namespace) -> int:
    from analysis.plot import flux as plot

    targets = _targets(args)
    extra = ["--psi", args.psi] + (["--gmin", str(args.gmin)] if args.gmin else [])
    rtag = ("" if args.psi == "0.3:0.999" else f"_psi{args.psi.replace(':', '-')}") + (f"_s{args.stride}" if args.stride > 1 else "") + (f"_g{args.gmin}" if args.gmin else "")
    notes = [ensure(t, "flux", args, extra, rtag) for t in targets]
    labels = _labels(args)
    window = _window(args.window)
    runs = [(t.rid, _label(t.rid, labels), str(t.npz("flux", rtag))) for t in targets]
    tag = "flux_" + "_".join(args.ids) + rtag + (_wtag(window) or "_wlast30")
    if not window:   # the default window moves with the run, so never reuse numbers for it
        args.replot = True
    return _finish("flux", tag, targets[0], [t.npz("flux", rtag) for t in targets],
                   lambda prefix: plot.make(runs, prefix, window), args, notes)


def run_modes(args: argparse.Namespace) -> int:
    from analysis.plot import modes as plot

    window = _window(args.window)
    labels = _labels(args)
    for t in _targets(args):
        extra = ["--fields", args.fields, "--surfaces", args.surfaces] + (["--window", args.window] if window else [])
        rtag = (_wtag(window) or "_wlast30") + (f"_s{args.stride}" if args.stride > 1 else "")
        notes = [ensure(t, "modes", args, extra, rtag)]
        tag = f"{t.rid}_modes{rtag}"
        if not window:
            args.replot = True
        _finish("modes", tag, t, [t.npz("modes", rtag)],
                lambda prefix: plot.make(t.rid, _label(t.rid, labels), str(t.npz("modes", rtag)), prefix), args, notes)
    return 0


def run_plane(args: argparse.Namespace) -> int:
    from analysis.plot import plane as plot

    targets = _targets(args)
    extra = ["--field", args.field, "--plane", str(args.plane), "--count", str(args.count)] + (["--steps", args.steps] if args.steps else [])
    rtag = f"_{args.field}" + (f"_s{args.steps.replace(',', '-')}" if args.steps else f"_c{args.count}") + (f"_pl{args.plane}" if args.plane else "")
    if not args.steps:   # "evenly spaced through the series" changes while a run advances
        for t in targets:
            if t.status not in SETTLED:
                args.refresh = True
    notes = [ensure(t, "plane", args, extra, rtag) for t in targets]
    labels = _labels(args)
    zoom = tuple(float(x) for x in args.zoom.split(",")) if args.zoom else None
    runs = [(t.rid, _label(t.rid, labels), str(t.npz("plane", rtag))) for t in targets]
    tag = "plane_" + "_".join(args.ids) + rtag + (f"_z{args.zoom.replace(',', '_')}" if zoom else "")
    return _finish("plane", tag, targets[0], [t.npz("plane", rtag) for t in targets],
                   lambda prefix: plot.make(runs, prefix, zoom), args, notes)


def run_heatload(args: argparse.Namespace) -> int:
    from analysis.plot import heatload as plot

    window = _window(args.window)
    labels = _labels(args)
    for t in _targets(args):
        rtag = f"_b{args.block}" if args.block != 10 else ""
        notes = [ensure(t, "heatload", args, ["--block", str(args.block)], rtag)]
        tag = f"{t.rid}_heatload{rtag}" + (_wtag(window) or "_wlast30")
        if not window:
            args.replot = True
        _finish("heatload", tag, t, [t.npz("heatload", rtag)],
                lambda prefix: plot.make(t.rid, _label(t.rid, labels), str(t.npz("heatload", rtag)), prefix, window), args, notes)
    return 0


def run_freq(args: argparse.Namespace) -> int:
    from analysis.plot import freq as plot

    if not args.window:
        raise AnalysisError("freq needs --window LO:HI (the resolution is 1 / window duration)")
    window = _window(args.window)
    labels = _labels(args)
    for t in _targets(args):
        extra = ["--window", args.window, "--fields", args.fields, "--surfaces", args.surfaces] + (["--stride", str(args.stride)] if args.stride > 1 else [])
        rtag = _wtag(window) + (f"_s{args.stride}" if args.stride > 1 else "")
        notes = [ensure(t, "freq", args, extra, rtag)]
        ftag = f"_f{args.fmax:g}" if args.fmax else ""   # figures differ, so they get their own name
        _finish("freq", f"{t.rid}_freq{rtag}{ftag}", t, [t.npz("freq", rtag)],
                lambda prefix: plot.make(t.rid, _label(t.rid, labels), str(t.npz("freq", rtag)), prefix, args.fmax), args, notes)
    return 0


def _busiest_step(t: Target, args: argparse.Namespace, notes: list[str]) -> int:
    """gstep at which the n != 0 potential is largest in psi_N 0.9-1.0, from the basic reduction."""
    import numpy as np

    from analysis.lib.basicdata import Basic

    if t.npz("basic").exists():      # any existing reduction is enough to pick a step: do not re-read the series
        notes.append(f"{t.rid}: step picked from the local basic reduction")
    else:
        notes.append(ensure(t, "basic", args))
    b = Basic(t.npz("basic"), rid=t.rid)
    if not b.has3d:
        raise AnalysisError(f"{t.rid}: the basic reduction has no 3D series to pick a step from; pass --step")
    bp = b.d["bin_psin"]
    sel = (bp >= 0.9) & (bp <= 1.0)
    amp = np.sqrt((b.d["t3_dphi_rms_bin"][:, sel] ** 2).mean(axis=1))
    step = int(b.d["t3_gstep"][int(np.argmax(amp))])
    notes.append(f"{t.rid}: step {step} chosen (largest n != 0 potential in psi_N 0.9-1.0, {amp.max():.3g} V rms)")
    return step


def run_torus(args: argparse.Namespace) -> int:
    """Render on the machine when it has ``analysis.render_python`` (pyvista + off-screen VTK), else locally."""
    labels = _labels(args)
    for t in _targets(args):
        notes: list[str] = []
        step = args.step if args.step is not None else _busiest_step(t, args, notes)
        rtag = f"_{args.field}_g{step}"
        tag = f"{t.rid}_torus{rtag}" + (f"_{args.name}" if args.name else "")
        label = _label(t.rid, labels)
        opts = dict(surfaces=tuple(float(x) for x in args.surfaces.split(",")), cut=args.cut, sub=args.sub, clim=args.clim,
                    view=tuple(float(x) for x in args.view.split(",")), psi_max=args.psi_max, style=args.style,
                    fade=args.fade, zoom=args.zoom, colorbar=args.colorbar,
                    surface_opacity=args.surface_opacity, size=tuple(int(x) for x in args.size.split(",")), title=args.title)
        remote = bool(t.machine and ((m.get_machine(t.machine).get("analysis") or {}).get("render_python"))) and not args.local
        if remote:
            extra = ["--render", "--step", str(step), "--field", args.field, "--rid", t.rid, "--label", label,
                     "--surfaces", args.surfaces, "--cut", str(args.cut), "--sub", str(args.sub), f"--view={args.view}"]
            extra += (["--clim", str(args.clim)] if args.clim else []) + (["--psi-max", str(args.psi_max)] if args.psi_max else [])
            extra += ["--style", args.style, "--fade", str(args.fade), "--zoom", str(args.zoom)]
            extra += ["--colorbar"] if args.colorbar else []
            extra += ["--surface-opacity", str(args.surface_opacity)]
            extra += ["--size", args.size]
            extra += ["--title", args.title] if args.title is not None else []
            num = remote_reduce(t, "torus.py", f"{tag}.png", extra, args.timeout, ship=("torusrender.py",), python_key="render_python")
            local = t.data_dir / f"{tag}.png"
            local.parent.mkdir(parents=True, exist_ok=True)
            ssh.pull(ssh.host_for(m.get_machine(t.machine)), num["out"], str(local))
            notes.append(f"{t.rid}: rendered on {t.machine}, {num['bytes'] / 1e6:.1f} MB PNG pulled")
            num["figures"] = [str(local)]
            doc = _document("torus", {k: v for k, v in num.items() if k not in ("out", "bytes", "remote_work_dir")}, [])
            json_path = t.summaries / f"{tag}.json"
            save_numbers(json_path, tag, doc)
            _report(doc, json_path, notes, False)
            continue
        try:
            import pyvista  # noqa: F401
        except ModuleNotFoundError as exc:
            raise AnalysisError("local torus rendering needs pyvista: uv run --extra analysis3d xgc-analyze torus ... "
                                "(or set analysis.render_python for the machine to render there)") from exc
        from analysis.plot import torus as plot

        notes.append(ensure(t, "torus", args, ["--step", str(step), "--field", args.field], rtag))
        args.replot = True     # a rendering is cheap and its options (view, cut, colours) are not in the name
        _finish("torus", tag, t, [t.npz("torus", rtag)],
                lambda prefix: plot.make(t.rid, label, str(t.npz("torus", rtag)), prefix, **opts), args, notes)
    return 0


def _growth_onset(t: Target, args: argparse.Namespace, notes: list[str], frac: float = 0.05) -> tuple[int, int]:
    """(first 3D step where the n != 0 potential reaches ``frac`` of its maximum, last 3D step), from basic."""
    import numpy as np

    if not t.npz("basic").exists() or (t.status not in SETTLED and not args.offline):
        notes.append(ensure(t, "basic", args))
    d = np.load(t.npz("basic"))
    if "t3_gstep" not in d or not len(d["t3_gstep"]):
        raise AnalysisError(f"{t.rid}: the basic reduction has no 3D series; pass --steps LO:HI")
    g = d["t3_gstep"]
    a = np.sqrt((d["t3_dphi_rms_bin"] ** 2).mean(axis=1))
    lo = int(g[int(np.argmax(a >= frac * a.max()))])
    notes.append(f"{t.rid}: movie from gstep {lo} (n != 0 potential at {100 * frac:.0f} % of its maximum) to {int(g.max())}")
    return lo, int(g.max())


def read_credits(path: str) -> list[tuple[list[str], float]]:
    """Credit card text: YAML list of {lines: [...], scale: 1.0}, one entry per block (scale 1 = body size)."""
    import yaml

    blocks = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or []
    return [([str(x) for x in b["lines"]], float(b.get("scale", 1.0))) for b in blocks]


def run_movie(args: argparse.Namespace) -> int:
    """Reduce the step range on the machine, low-pass the SOL in time, render locally."""
    try:
        import pyvista  # noqa: F401
    except ModuleNotFoundError as exc:
        raise AnalysisError("the movie renders locally with pyvista: uv run --extra analysis3d xgc-analyze movie ...") from exc
    import numpy as np

    from analysis.plot import torusmovie as tmv

    labels = _labels(args)
    for t in _targets(args):
        notes: list[str] = []
        if args.steps:
            lo, hi = _window(args.steps)
        else:
            lo, hi = _growth_onset(t, args, notes)
        rtag = f"_g{lo}-{hi}" + (f"_s{args.stride}" if args.stride > 1 else "")
        extra = ["--steps", f"{lo}:{hi}", "--surfaces", args.surfaces, "--cut", str(args.cut), "--field", args.field,
                 "--stride", str(args.stride), "--max-steps", str(args.max_steps)]
        notes.append(ensure(t, "torusmovie", args, extra, rtag))
        src = t.npz("torusmovie", rtag)
        if args.lowpass > 0:
            filt = src.with_name(f"{src.stem}_tlp{args.lowpass:g}.npz")
            if not filt.exists() or filt.stat().st_mtime < src.stat().st_mtime:
                info = tmv.time_lowpass(str(src), str(filt), fc_khz=args.lowpass)
                c = info["plane_a"]["step_to_step_corr"]
                notes.append(f"{t.rid}: SOL time low-pass {args.lowpass:g} kHz on {info['nodes_filtered']} nodes, "
                             f"step-to-step correlation {c[0]} -> {c[1]}")
            src = filt
        hud = None
        if not args.no_hud:
            if not t.npz("basic").exists():
                notes.append(ensure(t, "basic", args))
            hud = dict(basic=str(t.npz("basic")), g_scale=(lo + hi) // 2)
        symbol = {"dpot": "δΦ", "apars": "δA∥"}.get(args.field, args.field)
        title = args.title if args.title is not None else "{label}   " + symbol + "   t = {time_ms:.3f} ms"
        tkeys = {"label": labels.get(t.rid, t.rid), "rid": t.rid}
        card = read_credits(args.credits) if args.credits else None
        opts = dict(fps=args.fps, frames_per_step=args.frames_per_step, size=tuple(int(x) for x in args.size.split(",")),
                    zoom2_psin=args.zoom_psin, hud=hud, hud_from=args.hud_from, card=card, card_seconds=args.card_seconds,
                    title_keys=tkeys)
        tag = f"{t.rid}_movie{rtag}" + (f"_{args.name}" if args.name else "")

        def make(prefix: str) -> dict[str, Any]:
            if args.preview:
                figs, last = [], {}
                for sec in (float(x) for x in args.preview.split(",")):
                    out = f"{prefix}_t{sec:g}s.png"
                    last = tmv.make(str(src), out, title, snapshot_at=sec, **opts)
                    figs.append(out)
                return {"figures": figs, "digest": [f"{t.rid}: {len(figs)} preview frame(s) at {args.preview} s "
                                                    f"(last: gstep {last['gstep']}, t = {last['time_ms']:.3f} ms)"]}
            r = tmv.make(str(src), f"{prefix}.mp4", title, **opts)
            figs = [r["poster"]] + ([f"{prefix}_card.png"] if card else [])
            dig = [f"{t.rid}: {r['movie']}",
                   f"  {r['seconds']} s, {r['frames']} frames at {r['fps']} fps, {r['size'][0]}x{r['size'][1]}; "
                   f"gstep {r['steps'][0]}-{r['steps'][1]} (t = {r['time_ms'][0]:.3f}-{r['time_ms'][1]:.3f} ms)",
                   f"  colour range +-{r['color_limit']:.3g} (98th percentile at gstep {r['reference_step']}); "
                   f"zoom to psi_N {r['zoom2_psin']}" + (f"; HUD from {r['hud_from_s']} s" if hud else "")]
            return {**{k: v for k, v in r.items() if k not in ("poster",)}, "figures": figs, "digest": dig}

        args.replot = True     # rendering options are not in the name
        _finish("movie", tag, t, [src], make, args, notes)
    return 0


def run_bpdiff(args: argparse.Namespace) -> int:
    if len(args.ids) != 2:
        raise AnalysisError("bpdiff takes exactly two simulation ids")
    a, b = (resolve(rid, args.machine) for rid in args.ids)
    if a.machine != b.machine:
        raise AnalysisError(f"bpdiff needs both runs on one machine ({a.rid}: {a.machine}, {b.rid}: {b.machine})")
    extra = [b.remote_dir] + (["--files", args.files] if args.files else []) + (["--step", str(args.step)] if args.step is not None else [])
    r = remote_reduce(a, "bpdiff.py", None, extra + ["--top", str(args.top)], min(args.timeout, 1800.0))
    if args.json:
        print(json.dumps(r, indent=1))
        return 0
    print(f"bpdiff {a.rid} (a) vs {b.rid} (b) on {a.machine}; last step of each file; rel = max|a-b| / max|a|")
    for name, v in r["files"].items():
        if "error" in v:
            print(f"{name}: error {v['error']}")
            continue
        extras = "".join(f", {k} {len(v[k])}" for k in ("only_a", "only_b", "shape") if v[k])
        print(f"{name}: {v['identical']} identical, {v['n_differ']} differ{extras}")
        for e in v["differ"]:
            rel = "-" if e["rel"] is None else f"{e['rel']:.2e}"
            print(f"    {e['name']:38s} rel {rel:>9s}  max|d| {e['max_abs']:.3e}  {100 * e['share']:.1f}% of {e['size']}")
        if v["n_differ"] > len(v["differ"]):
            print(f"    ... {v['n_differ'] - len(v['differ'])} more (--top N, or --json)")
        for k in ("only_a", "only_b"):
            if v[k]:
                print(f"    {k}: {', '.join(v[k][:8])}" + (" ..." if len(v[k]) > 8 else ""))
        for nm, sa, sb in v["shape"][:5]:
            print(f"    shape {nm}: {sa} vs {sb}")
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
        p.add_argument("--label", action="append", metavar="ID=TEXT", help="legend text for one run; repeatable")

    p = sub.add_parser("basic", help=RECIPES["basic"]["what"])
    common(p)
    reduction(p)
    p.set_defaults(fn=run_basic)

    p = sub.add_parser("compare", help=RECIPES["compare"]["what"])
    common(p)
    reduction(p)
    p.add_argument("--pstep", type=int, help="gstep of the profile panels (default: window end)")
    p.set_defaults(fn=run_compare)

    p = sub.add_parser("er", help=RECIPES["er"]["what"])
    common(p)
    reduction(p)
    p.set_defaults(fn=run_er)

    p = sub.add_parser("flux", help=RECIPES["flux"]["what"])
    common(p)
    reduction(p)
    p.add_argument("--psi", default="0.3:0.999", metavar="LO:HI", help="psi_N range of the closed surfaces")
    p.add_argument("--gmin", type=int, default=0, help="skip f3d files before this gstep")
    p.set_defaults(fn=run_flux)

    p = sub.add_parser("modes", help=RECIPES["modes"]["what"])
    common(p)
    reduction(p)
    p.add_argument("--fields", default="dpot,apars", help="3D fields (missing ones are skipped)")
    p.add_argument("--surfaces", default="0.75,0.85,0.90,0.95", help="psi_N of the (n, m) spectrum surfaces")
    p.set_defaults(fn=run_modes)

    p = sub.add_parser("plane", help=RECIPES["plane"]["what"])
    common(p)
    reduction(p)
    p.add_argument("--steps", metavar="S1,S2,...", help="steps to show (nearest existing file)")
    p.add_argument("--count", type=int, default=4, help="without --steps: this many evenly spaced steps")
    p.add_argument("--field", default="dpot")
    p.add_argument("--plane", type=int, default=0)
    p.add_argument("--zoom", metavar="R0,R1,Z0,Z1", help="plot window in metres")
    p.set_defaults(fn=run_plane)

    p = sub.add_parser("heatload", help=RECIPES["heatload"]["what"])
    common(p)
    reduction(p)
    p.add_argument("--block", type=int, default=10, help="records per time block of the per-segment data")
    p.set_defaults(fn=run_heatload)

    p = sub.add_parser("freq", help=RECIPES["freq"]["what"])
    common(p)
    reduction(p)
    p.add_argument("--fields", default="dpot,apars", help="3D fields (missing ones are skipped)")
    p.add_argument("--surfaces", default="0.90,0.95,0.98,1.00,1.02", help="psi_N of the surfaces")
    p.add_argument("--fmax", type=float, default=None, metavar="KHZ", help="plot frequencies up to KHZ only (figures; numbers keep the full range)")
    p.set_defaults(fn=run_freq)

    p = sub.add_parser("torus", help=RECIPES["torus"]["what"])
    common(p)
    reduction(p)
    p.add_argument("--step", type=int, help="gstep to render (default: where the n != 0 potential is largest in psi_N 0.9-1.0)")
    p.add_argument("--field", default="dpot")
    p.add_argument("--surfaces", default="0.985", help="psi_N of the flux surfaces swept around the torus")
    p.add_argument("--cut", type=float, default=0.75, help="fraction of the torus shown")
    p.add_argument("--sub", type=int, default=8, help="interpolated positions between two stored planes")
    p.add_argument("--clim", type=float, help="colour range +-CLIM (default: 99.5 percentile)")
    p.add_argument("--view", default="0,32", metavar="AZ,EL", help="camera azimuth from the open side and elevation, degrees")
    p.add_argument("--psi-max", type=float, help="drop mesh triangles beyond this psi_N from the cross-sections")
    p.add_argument("--name", help="suffix of the output name, to keep several renderings")
    p.add_argument("--style", choices=("dark", "light"), default="dark",
                   help="dark: black background, weak values transparent, translucent planes; light: opaque on white")
    p.add_argument("--fade", type=float, default=0.15, help="dark style: |v|/clim below which surfaces are fully transparent")
    p.add_argument("--zoom", type=float, default=1.0, help="camera zoom (>1 closer)")
    p.add_argument("--colorbar", action="store_true", help="draw the colour bar (off by default)")
    p.add_argument("--size", default="2560,1440", metavar="W,H", help="image size in pixels (default 16:9 for slides)")
    p.add_argument("--title", help="text at the top left; a template with {label} {rid} {gstep} {time_ms}, "
                                   "e.g. 'TCV #69271   δΦ   {rid}   t = {time_ms:.3f} ms'; '' for none")
    p.add_argument("--surface-opacity", type=float, default=0.9,
                   help="dark style: opacity of the strongest values on the swept surfaces (lower = more see-through)")
    p.add_argument("--local", action="store_true", help="pull the field and render here even if the machine can render")
    p.set_defaults(fn=run_torus)

    p = sub.add_parser("movie", help=RECIPES["movie"]["what"])
    common(p)
    reduction(p)
    p.add_argument("--steps", metavar="LO:HI", help="gstep range (default: from where the n != 0 potential reaches "
                                                      "5%% of its maximum, i.e. the visible growth, to the last 3D file)")
    p.add_argument("--max-steps", type=int, default=160, help="raise the stride so that at most this many 3D files are "
                                                               "read (160 = about 27 s of playback at 4 frames/step, 24 fps)")
    p.add_argument("--field", default="dpot")
    p.add_argument("--surfaces", default="0.55,0.65,0.75,0.85,0.92", help="psi_N of the swept flux surfaces")
    p.add_argument("--cut", type=float, default=0.75, help="fraction of the torus shown")
    p.add_argument("--lowpass", type=float, default=150.0, metavar="KHZ",
                   help="time low-pass of the cut planes outside the separatrix (SOL noise flicker); 0 = off")
    p.add_argument("--title", help="top-left text, template with {label} {rid} {gstep} {time_ms}; '' for none "
                                   "(default '{label}   δΦ   t = {time_ms:.3f} ms'; --label ID='TCV #69271' sets {label})")
    p.add_argument("--credits", metavar="YAML", help="closing credit card: list of {lines: [...], scale: S} "
                                                     "(example analysis/cases/n716pe_movie_credits.yaml)")
    p.add_argument("--card-seconds", type=float, default=5.0)
    p.add_argument("--no-hud", action="store_true", help="no 1D board (heat flow, electron particle flow, ExB shear)")
    p.add_argument("--hud-from", type=float, metavar="S", help="HUD fade-in time (default 1.5 s before the first zoom ends)")
    p.add_argument("--zoom-psin", type=float, help="psi_N of the final close-up on the outboard midplane "
                                                   "(default: centroid of the strongest turbulence)")
    p.add_argument("--fps", type=int, default=24)
    p.add_argument("--frames-per-step", type=int, default=4, help="frames per 3D output (higher = slower growth)")
    p.add_argument("--size", default="1920,1080", metavar="W,H")
    p.add_argument("--preview", metavar="S1,S2", help="render single frames at these movie times (seconds) instead of the movie")
    p.add_argument("--name", help="suffix of the output name, to keep several versions")
    p.set_defaults(fn=run_movie)

    p = sub.add_parser("bpdiff", help=RECIPES["bpdiff"]["what"])
    common(p)
    p.add_argument("--files", metavar="F1,F2", help="only these files")
    p.add_argument("--step", type=int, help="also compare the per-step files of this step")
    p.add_argument("--top", type=int, default=15, help="differing variables listed per file")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=run_bpdiff)

    args = ap.parse_args(argv)
    if getattr(args, "no_sync", False):
        catalog_sync.disable_for_process()
    if getattr(args, "remote_dir", None) and len(args.ids) != 1:
        ap.error("--remote-dir takes exactly one simulation id")
    try:
        return args.fn(args)
    except (AnalysisError, ssh.SSHError, da.DataAnalysisError, KeyError, ValueError) as exc:
        print(f"xgc-analyze: {exc}", file=sys.stderr)
        return 1
    except ModuleNotFoundError as exc:
        print(f"xgc-analyze: {exc}; figures need numpy and matplotlib (uv sync --extra analysis)", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
