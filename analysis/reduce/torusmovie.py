"""Everything a torus movie needs from many xgc.3d steps, in one small npz (numpy + adios2 only).

usage: python torusmovie.py <run_dir> <out.npz> [--steps LO:HI] [--stride N] [--max-steps M]
                            [--surfaces 0.55,0.65,...] [--cut 0.75] [--field dpot]

Per 3D file with LO <= step <= HI (all files by default; every --stride-th, and the stride raised so that
at most --max-steps files are read): the n != 0 part of the field on the two cut
planes (plane 0 and the plane at the end of the shown fraction of the torus, full mesh) and on all
planes at the nodes of the chosen flux surfaces. Also the mesh, the surface table, theta and q
(as torus.py), so the renderer (analysis/plot/torusmovie.py) can interpolate along the field
between planes. Surfaces are chosen with torusrender.surface_setup, shipped alongside.
"""
import argparse
import os

import numpy as np

import xgcred as X
from torusrender import surface_setup

ap = argparse.ArgumentParser()
ap.add_argument("run_dir")
ap.add_argument("out")
ap.add_argument("--steps", default=None)
ap.add_argument("--stride", type=int, default=1)
ap.add_argument("--max-steps", type=int, default=0)
ap.add_argument("--surfaces", default="0.55,0.65,0.75,0.85,0.92")
ap.add_argument("--cut", type=float, default=0.75)
ap.add_argument("--field", default="dpot")
a = ap.parse_args()
run_dir = a.run_dir.rstrip("/")
adios2 = X.adios2
units = X.read_units(run_dir)
psix = units["eq_x_psi"]
lo, hi = (int(x) for x in a.steps.split(":")) if a.steps else (-1, 1 << 62)
files = [(s, p) for s, p in X.step_files(run_dir, "xgc.3d") if lo <= s <= hi]
stride = max(a.stride, 1)
if a.max_steps > 0:
    stride = max(stride, -(-len(files) // a.max_steps))
files = files[::stride]
if not files:
    raise SystemExit("no xgc.3d file in %s" % a.steps)

with adios2.FileReader(os.path.join(run_dir, "xgc.mesh.bp")) as f:
    rz = f.read("rz")
    psi = f.read("psi")
    region = f.read("region")
    tri = f.read("nd_connect_list")
    sidx, slen, psurf = f.read("surf_idx"), np.ravel(f.read("surf_len")), np.ravel(f.read("psi_surf"))
    theta = f.read("theta")
    qs = np.ravel(f.read("qsafety"))
off = X.surface_offset(sidx, slen, psi, psurf)
res = {"m_r": rz[:, 0].astype(np.float32), "m_z": rz[:, 1].astype(np.float32), "m_tri": tri.astype(np.int32),
       "m_psin": (psi / psix).astype(np.float32), "m_region": region.astype(np.int16),
       "surf_idx": (sidx - off).astype(np.int32), "surf_len": slen.astype(np.int32), "psin_surf": psurf / psix,
       "theta": theta.astype(np.float32), "qsafety": qs, "wedge": np.array(int(units.get("sml_wedge_n", 1))),
       "axis": np.array([units["eq_axis_r"], units["eq_axis_z"]]), "field": np.array(a.field)}
with adios2.FileReader(files[0][1]) as f:
    nphi = int(np.atleast_2d(f.read(a.field)).shape[0])
ntot = nphi * int(res["wedge"])
planes_shown = max(1, min(ntot - 1, int(round(a.cut * ntot))))
kb = planes_shown % nphi
targets = [float(x) for x in a.surfaces.split(",")]
surf_nodes = []
for i, t in enumerate(targets):
    idx, th, q, psn = surface_setup(res, t)
    res["s%d_idx" % i], res["s%d_psin" % i], res["s%d_q" % i] = idx.astype(np.int32), np.array(psn), np.array(q)
    surf_nodes.append(idx)
nn = rz.shape[0]
nt = len(files)
pa = np.zeros((nt, nn), np.float32)
pb = np.zeros((nt, nn), np.float32)
sv = [np.zeros((nt, nphi, len(idx)), np.float32) for idx in surf_nodes]
steps, times, good = [], [], []
for it, (step, fn) in enumerate(files):
    try:
        with adios2.FileReader(fn) as f:
            d = np.atleast_2d(np.asarray(f.read(a.field), dtype=np.float64))
            t = float(X.scalar(f, "time", np.nan))
    except Exception as exc:
        print("skip", fn, exc)
        continue
    if d.shape[1] != nn:
        d = d.T
    d -= d.mean(axis=0, keepdims=True)
    pa[it], pb[it] = d[0], d[kb]
    for i, idx in enumerate(surf_nodes):
        sv[i][it] = d[:, idx]
    steps.append(step)
    times.append(t)
    good.append(it)
good = np.array(good)
res.update(steps=np.array(steps), time=np.array(times), plane_a=pa[good], plane_b=pb[good], nphi=np.array(nphi),
           planes_shown=np.array(planes_shown), n_surfaces=np.array(len(targets)), cut=np.array(a.cut))
for i in range(len(targets)):
    res["s%d_vals" % i] = sv[i][good]
X.finish(a.out, res, steps=[int(steps[0]), int(steps[-1])], frames=int(len(steps)), stride=stride, nodes=int(nn), planes=nphi,
         surfaces=[round(float(res["s%d_psin" % i]), 3) for i in range(len(targets))])
