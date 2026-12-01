"""Radial heat and particle flow through flux surfaces from xgc.f3d.*.bp, by channel.

usage: python flux.py <run_dir> <out.npz> [--psi 0.3:0.999] [--stride N] [--gmin G] [--force]

Use this, not the oneddiag *_df_1d fluxes, to split transport channels of a total-f run: f3d holds
the f0 (adiabatic / background) and df parts separately and both are summed here.

For every species present (e, i, i2, ...), quantity (en = energy, pt = particles), channel
(ExB, mag = magnetic drift, 3db = along the perturbed field) and part (n0 = axisymmetric,
turb = n != 0):
    P_<sp>_<en|pt>_<ch>_<part>[file, surf] = <X> * V'      [W or particles/s through the whole surface]
with the line-integral flux-surface average <X> = sum X dl/B_p / sum dl/B_p on each closed mesh
surface and V' = dV/dpsi = 2 pi sum dl/B_p (full torus). Also n_<sp>, T_<sp> (surface averages),
time [s], gstep, psin, Vp, and has_f0 (0 when the files carry no *_f0 part).
Incremental over files, like basic.py.
"""
import argparse
import os

import numpy as np

import xgcred as X

ap = argparse.ArgumentParser()
ap.add_argument("run_dir")
ap.add_argument("out")
ap.add_argument("--psi", default="0.3:0.999")
ap.add_argument("--stride", type=int, default=1)
ap.add_argument("--gmin", type=int, default=0)
ap.add_argument("--force", action="store_true")
a = ap.parse_args()
run_dir = a.run_dir.rstrip("/")
adios2 = X.adios2
units = X.read_units(run_dir)
psix = units["eq_x_psi"]
p0, p1 = (float(x) for x in a.psi.split(":"))

with adios2.FileReader(os.path.join(run_dir, "xgc.mesh.bp")) as f:
    mv = f.available_variables()
    rz = f.read("rz")
    psi = f.read("psi")
    region = f.read("region")
    sidx, slen, psurf = f.read("surf_idx"), np.ravel(f.read("surf_len")), np.ravel(f.read("psi_surf"))
with adios2.FileReader(os.path.join(run_dir, "xgc.bfield.bp")) as f:
    bf = np.asarray(f.read("bfield"))
if bf.shape[0] != 3:
    bf = bf.T
bp = np.hypot(bf[0], bf[1])
off = X.surface_offset(sidx, slen, psi, psurf)
S = []
for s in range(len(slen)):
    L = int(slen[s])
    pn = psurf[s] / psix
    if L < 16 or not (p0 <= pn <= p1):
        continue
    nd = sidx[s, :L].astype(int) - off
    if np.mean(region[nd] == 1) < 0.99:      # closed surfaces only (private-flux ones share psi_N < 1)
        continue
    x, z = rz[nd, 0], rz[nd, 1]
    dlf = np.hypot(np.roll(x, -1) - x, np.roll(z, -1) - z)
    w = 0.5 * (dlf + np.roll(dlf, 1)) / bp[nd]
    S.append((pn, nd, w / w.sum(), 2 * np.pi * w.sum()))
if not S:
    raise SystemExit("no closed mesh surface with psi_N in %s" % a.psi)
S.sort(key=lambda e: e[0])
psin = np.array([e[0] for e in S])
Vp = np.array([e[3] for e in S])


def fsa(arr):
    return np.array([np.sum(arr[nd] * w) for _, nd, w, _ in S])


files = [(s, p) for s, p in X.step_files(run_dir, "xgc.f3d") if s >= a.gmin]
if not files:
    raise SystemExit("no xgc.f3d.*.bp files (diag_f3d_period)")
if a.stride > 1:
    files = files[::a.stride] + ([files[-1]] if (len(files) - 1) % a.stride else [])

prev = None
if os.path.exists(a.out) and not a.force:
    try:
        pz = np.load(a.out)
        if np.array_equal(pz["psin"], psin):
            prev = {k: pz[k] for k in pz.files}
    except Exception as exc:
        print("ignoring unreadable previous reduction:", exc)
cache = {int(s): i for i, s in enumerate(prev["step"])} if prev else {}
has_f0 = True


def read_one(fn):
    global has_f0
    r = {}
    with adios2.FileReader(fn) as f:
        v = f.available_variables()
        prefixes = sorted({k[: -len("radial_en_flux_ExB_turb_df")] for k in v if k.endswith("radial_en_flux_ExB_turb_df")})
        for sp in prefixes:
            name = sp.rstrip("_")
            for q, tag in (("radial_en_flux", "en"), ("radial_flux", "pt")):
                for ch in ("ExB", "mag", "3db"):
                    for part in ("n0", "turb"):
                        base = "%s%s_%s_%s" % (sp, q, ch, part)
                        if base + "_df" not in v:
                            continue
                        arr = np.asarray(f.read(base + "_df"), dtype=float)
                        if base + "_f0" in v:
                            arr = arr + f.read(base + "_f0")
                        else:
                            has_f0 = False
                        r["P_%s_%s_%s_%s" % (name, tag, ch, part)] = fsa(arr) * Vp
            if sp + "den" in v:
                r["n_" + name] = fsa(np.atleast_2d(f.read(sp + "den")).mean(0))
            if sp + "T_perp" in v and sp + "T_para" in v:
                r["T_" + name] = fsa(((2 * np.atleast_2d(f.read(sp + "T_perp")) + np.atleast_2d(f.read(sp + "T_para"))) / 3).mean(0))
        return int(X.scalar(f, "gstep", -1)), float(X.scalar(f, "time", np.nan)), r


rows, meta, n_new = {}, {"step": [], "gstep": [], "time": [], "mtime": []}, 0
for step, fn in files:
    mt = X.bp_mtime(fn)
    i = cache.get(step)
    if i is not None and prev["mtime"][i] >= mt:
        g, t, r = int(prev["gstep"][i]), float(prev["time"][i]), {k: prev[k][i] for k in prev if k[:2] in ("P_", "n_", "T_")}
    else:
        try:  # a file being written when a job died is truncated: skip it
            g, t, r = read_one(fn)
        except Exception as exc:
            print("skip", fn, type(exc).__name__, exc)
            continue
        n_new += 1
    if rows and set(r) != set(rows):
        print("skip", fn, "variable set differs from the first file")
        continue
    for k, arr in r.items():
        rows.setdefault(k, []).append(arr)
    for k, val in (("step", step), ("gstep", g if g >= 0 else step), ("time", t), ("mtime", mt)):
        meta[k].append(val)

res = {k: np.array(v) for k, v in rows.items()}
res.update({k: np.array(v) for k, v in meta.items()})
res.update(psin=psin, Vp=Vp, psix=np.array(psix), has_f0=np.array(int(has_f0 if n_new else (prev or {}).get("has_f0", 1))))
species = sorted({k.split("_")[1] for k in rows if k.startswith("P_")})
X.finish(a.out, res, files_f3d=len(meta["step"]), files_f3d_new=n_new, surfaces=int(len(psin)), species=species,
         has_f0=bool(res["has_f0"]), gstep_last=int(meta["gstep"][-1]) if meta["gstep"] else None)
