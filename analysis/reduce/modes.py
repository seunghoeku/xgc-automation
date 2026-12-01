"""Toroidal / poloidal mode structure from the xgc.3d.*.bp series (numpy + adios2 only).

usage: python modes.py <run_dir> <out.npz> [--window LO:HI] [--fields dpot,apars]
                       [--surfaces 0.75,0.85,0.90,0.95] [--stride N] [--force]

Per 3D file (kept incrementally, like basic.py):
  h_<field>[file, k]      volume-rms amplitude of toroidal harmonic k (n = k * wedge_n) over closed + SOL
                          nodes; harmonics between 0 and Nyquist are doubled, so this is a peak amplitude
  nt_s<i>[file, n_true]   dpot power per PHYSICAL toroidal mode number on target surface i (see below)
Over the window (default: last 30 % of the step range):
  prof_<field>[k, surf]   surface-rms amplitude of harmonic k on every mesh flux surface
  nm_s<i>[n_alias, m]     mean |c(n_alias, m)|^2 of dpot on target surface i
  shape_<field>[j, node]  Re of harmonic shape_k[j] on plane 0 at the last window step (three strongest n)

Physical mode numbers. A run with few planes still carries field-aligned modes above its plane
Nyquist number; a plane FFT folds them onto low n_alias. On a flux surface, with the
straight-field-line angle theta of xgc.mesh.bp, a field-aligned mode sits at m = q * n_true, so every
(n_alias, m) is assigned to the nearest sideband:
    p = round((m / q - n_alias) / (wedge_n * nphi)),   n_true = |n_alias + wedge_n * nphi * p|.
Report n_true, not the plane-FFT n, for any n-resolved statement.
"""
import argparse
import os

import numpy as np

import xgcred as X

ap = argparse.ArgumentParser()
ap.add_argument("run_dir")
ap.add_argument("out")
ap.add_argument("--window")
ap.add_argument("--fields", default="dpot,apars")
ap.add_argument("--surfaces", default="0.75,0.85,0.90,0.95")
ap.add_argument("--stride", type=int, default=1)
ap.add_argument("--force", action="store_true")
a = ap.parse_args()
run_dir = a.run_dir.rstrip("/")
adios2 = X.adios2
units = X.read_units(run_dir)
psix, wedge = units["eq_x_psi"], int(units.get("sml_wedge_n", 1))

with adios2.FileReader(os.path.join(run_dir, "xgc.mesh.bp")) as f:
    mv = f.available_variables()
    rz = f.read("rz")
    psi = f.read("psi")
    region = f.read("region")
    tri = f.read("nd_connect_list")
    vol = f.read("node_vol")
    sidx, slen, psurf = f.read("surf_idx"), np.ravel(f.read("surf_len")), np.ravel(f.read("psi_surf"))
    theta = f.read("theta") if "theta" in mv else None
    qs = np.ravel(f.read("qsafety")) if "qsafety" in mv else None
    mmax_surf = np.ravel(f.read("m_max_surf")) if "m_max_surf" in mv else None
psin = psi / psix
off = X.surface_offset(sidx, slen, psi, psurf)
surfs = [sidx[s, :slen[s]] - off for s in range(len(slen))]
psn_surf = psurf / psix
vmask = (region == 1) | (region == 2)
vw = vol[vmask] / vol[vmask].sum()

# ---- target surfaces for the (n, m) spectrum: closed, valid theta everywhere ----
targets, setup = [], []
if theta is not None and qs is not None:
    valid = [s for s in range(len(slen)) if slen[s] >= 8 and (theta[surfs[s]] > -9).all() and (region[surfs[s]] == 1).all()]
    if valid:
        valid = np.array(valid)
        for t in (float(x) for x in a.surfaces.split(",")):
            s = int(valid[np.argmin(np.abs(psn_surf[valid] - t))])
            if s not in targets:
                targets.append(s)
    for s in targets:
        idx = surfs[s]
        o = np.argsort(theta[idx])
        idx, th = idx[o], theta[idx][o]
        M = len(idx)
        setup.append((np.concatenate([idx, idx[:1]]), np.concatenate([th, [th[0] + 2 * np.pi]]),
                      th[0] + np.arange(M) * (2 * np.pi / M), M))

files = X.step_files(run_dir, "xgc.3d")
if not files:
    raise SystemExit("no xgc.3d.*.bp files: mode structure needs an XGC1 run")
if a.stride > 1:
    files = files[::a.stride] + ([files[-1]] if (len(files) - 1) % a.stride else [])
all_steps = np.array([s for s, _ in files])
if a.window:
    w0, w1 = (int(x) for x in a.window.split(":"))
else:
    w1 = int(all_steps[-1])
    w0 = int(round(w1 - 0.3 * (w1 - all_steps[0])))
inwin = (all_steps >= w0) & (all_steps <= w1)
if not inwin.any():
    raise SystemExit("no 3D file inside the window %d:%d (files cover %d..%d)" % (w0, w1, all_steps[0], all_steps[-1]))
win_steps = all_steps[inwin]
mt_all = np.array([X.bp_mtime(p) for _, p in files])

with adios2.FileReader(files[-1][1]) as f:
    fv = f.available_variables()
    nphi = int(np.atleast_2d(f.read("dpot")).shape[0])
fields = [v for v in a.fields.split(",") if v in fv]
nk = nphi // 2 + 1
nper = wedge * nphi
n_alias = np.fft.fftfreq(nphi, 1.0 / nphi).astype(int) * wedge

# n_true of every (n_alias, m) cell of each target surface
remap = []
for (idx_ext, t_ext, t_uni, M), s in zip(setup, targets):
    m = np.arange(M // 2 + 1)
    p = np.round((m[None, :] / qs[s] - n_alias[:, None]) / nper)
    remap.append(np.abs(n_alias[:, None] + nper * p).astype(int))

prev = None
if os.path.exists(a.out) and not a.force:
    try:
        pz = np.load(a.out)
        if (int(pz["nphi"]) == nphi and list(pz["fields"]) == fields and np.array_equal(pz["target_surfs"], targets)):
            prev = {k: pz[k] for k in pz.files}
    except Exception as exc:
        print("ignoring unreadable previous reduction:", exc)
cache = {int(s): i for i, s in enumerate(prev["step"])} if prev else {}
win_reuse = bool(prev is not None and np.array_equal(prev["win_steps"], win_steps)
                 and all(int(s) in cache and prev["mtime"][cache[int(s)]] >= mt for s, mt in zip(win_steps, mt_all[inwin])))

ROWS = ["gstep", "time", "mtime"] + ["h_" + v for v in fields] + ["nt_s%d" % i for i in range(len(targets))]
rows = {k: [] for k in ROWS}
steps, n_new = [], 0
acc_prof = {v: np.zeros((nk, len(surfs))) for v in fields}
acc_nm = [np.zeros((nphi, st[3] // 2 + 1)) for st in setup]
shapes, nwin = {}, 0
for (step, fn), mt in zip(files, mt_all):
    i = cache.get(step)
    cached = i is not None and prev["mtime"][i] >= mt
    need_win = (w0 <= step <= w1) and not win_reuse
    if cached and not need_win:
        for k in ROWS:
            rows[k].append(prev[k][i])
        steps.append(step)
        continue
    try:
        with adios2.FileReader(fn) as f:
            g = int(X.scalar(f, "gstep", step))
            t = float(X.scalar(f, "time", np.nan))
            d = {v: np.atleast_2d(f.read(v)) for v in fields}
    except Exception as exc:  # the newest file may still be written
        print("skip", fn, exc)
        continue
    ak = {}
    for v in fields:
        c = np.fft.rfft(d[v], axis=0) / nphi
        c[1:(-1 if nphi % 2 == 0 else None)] *= 2.0
        ak[v] = c
        rows["h_" + v].append(np.sqrt((np.abs(c[:, vmask]) ** 2 * vw).sum(axis=1)))
    for j, (idx_ext, t_ext, t_uni, M) in enumerate(setup):
        u = np.array([np.interp(t_uni, t_ext, row) for row in d["dpot"][:, idx_ext]])
        pw = np.abs(np.fft.fft(np.fft.rfft(u, axis=1), axis=0) / (nphi * M)) ** 2
        rows["nt_s%d" % j].append(np.bincount(remap[j].ravel(), weights=pw.ravel(), minlength=int(remap[j].max()) + 1))
        if need_win:
            acc_nm[j] += pw
    if need_win:
        for v in fields:
            p2 = np.abs(ak[v]) ** 2
            acc_prof[v] += np.array([p2[:, idx].mean(axis=1) if len(idx) else np.zeros(nk) for idx in surfs]).T
        shapes, nwin = {v: ak[v] for v in fields}, nwin + 1
    rows["gstep"].append(g)
    rows["time"].append(t)
    rows["mtime"].append(mt)
    steps.append(step)
    n_new += 1

res = {"step": np.array(steps), "nphi": np.array(nphi), "wedge": np.array(wedge), "fields": np.array(fields),
       "n": np.arange(nk) * wedge, "n_alias": n_alias, "window": np.array([w0, w1]), "win_steps": win_steps,
       "target_surfs": np.array(targets, dtype=int), "target_psin": psn_surf[targets] if targets else np.array([]),
       "target_q": qs[targets] if targets else np.array([]), "psin_surf": psn_surf,
       "target_mmax": mmax_surf[targets] if (targets and mmax_surf is not None) else np.array([]),
       "surf_closed": np.array([len(i) >= 8 and np.mean(region[i] == 1) > 0.5 for i in surfs])}
for k in ROWS:
    res[k] = np.array(rows[k])
if win_reuse:
    for k in prev:
        if k.startswith(("prof_", "nm_s", "shape_", "m_")):
            res[k] = prev[k]
else:
    for v in fields:
        res["prof_" + v] = np.sqrt(acc_prof[v] / max(nwin, 1))
    for j in range(len(setup)):
        res["nm_s%d" % j] = (acc_nm[j] / max(nwin, 1)).astype(np.float32)
    if shapes:
        closed = res["surf_closed"]
        score = (res["prof_" + fields[0]][1:, closed] ** 2).mean(axis=1) if closed.any() else res["h_" + fields[0]][-1][1:]
        ks = 1 + np.argsort(score)[::-1][:3]
        res["shape_k"] = ks
        for v in fields:
            res["shape_" + v] = shapes[v][ks].real.astype(np.float32)
        res["m_r"], res["m_z"], res["m_tri"], res["m_psin"] = rz[:, 0], rz[:, 1], tri.astype(np.int32), psin.astype(np.float32)

X.finish(a.out, res, files_3d=len(steps), files_3d_new=n_new, window=[w0, w1], files_in_window=int(inwin.sum()),
         window_reused=win_reuse, fields=fields, nphi=nphi, wedge=wedge, target_psin=[round(float(x), 4) for x in res["target_psin"]])
