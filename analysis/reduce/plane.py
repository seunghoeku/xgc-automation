"""One poloidal plane of a 3D field at a few steps, for 2D maps.

usage: python plane.py <run_dir> <out.npz> [--steps S1,S2,...] [--count 4] [--field dpot] [--plane 0]

Per chosen step (default: --count steps evenly spaced through the series, last one included; a
requested step is snapped to the nearest existing file):
  ne0_<step>   field on the plane minus its toroidal mean (the n != 0 part), float32
  n0_<step>    toroidal mean (for dpot: the axisymmetric part beyond the flux-surface average pot0)
plus rms of both over closed + SOL nodes, the mesh (R, Z, triangles, psi_N) and the X-point.
"""
import argparse
import os

import numpy as np

import xgcred as X

ap = argparse.ArgumentParser()
ap.add_argument("run_dir")
ap.add_argument("out")
ap.add_argument("--steps")
ap.add_argument("--count", type=int, default=4)
ap.add_argument("--field", default="dpot")
ap.add_argument("--plane", type=int, default=0)
a = ap.parse_args()
run_dir = a.run_dir.rstrip("/")
adios2 = X.adios2
units = X.read_units(run_dir)
psix = units["eq_x_psi"]

files = X.step_files(run_dir, "xgc.3d") or X.step_files(run_dir, "xgc.2d")
if not files:
    raise SystemExit("no xgc.3d.*.bp / xgc.2d.*.bp files")
avail = np.array([s for s, _ in files])
if a.steps:
    want = [int(x) for x in a.steps.split(",")]
else:
    want = [int(x) for x in np.linspace(avail[0], avail[-1], max(a.count, 1) + 1)[1:]]
picks = sorted({int(np.argmin(np.abs(avail - w))) for w in want})

with adios2.FileReader(os.path.join(run_dir, "xgc.mesh.bp")) as f:
    rz = f.read("rz")
    psin = f.read("psi") / psix
    region = f.read("region")
    tri = f.read("nd_connect_list")
    vol = f.read("node_vol")
vm = (region == 1) | (region == 2)
vw = vol[vm] / vol[vm].sum()
res = {"m_r": rz[:, 0], "m_z": rz[:, 1], "m_tri": tri.astype(np.int32), "m_psin": psin.astype(np.float32),
       "field": np.array(a.field), "plane": np.array(a.plane),
       "axis": np.array([units["eq_axis_r"], units["eq_axis_z"]])}
steps, times, rms_ne0, rms_n0 = [], [], [], []
for i in picks:
    step, fn = files[i]
    try:
        with adios2.FileReader(fn) as f:
            d = np.atleast_2d(np.asarray(f.read(a.field), dtype=np.float64))
            t = float(X.scalar(f, "time", np.nan))
    except Exception as exc:
        print("skip", fn, exc)
        continue
    if d.shape[1] != len(psin):
        d = d.T
    n0 = d.mean(axis=0)
    ne0 = d[min(a.plane, d.shape[0] - 1)] - n0
    res["ne0_%d" % step], res["n0_%d" % step] = ne0.astype(np.float32), n0.astype(np.float32)
    steps.append(step)
    times.append(t)
    rms_ne0.append(float(np.sqrt((ne0[vm] ** 2 * vw).sum())))
    rms_n0.append(float(np.sqrt((n0[vm] ** 2 * vw).sum())))
res.update(steps=np.array(steps), time=np.array(times), rms_ne0=np.array(rms_ne0), rms_n0=np.array(rms_n0))
X.finish(a.out, res, steps=steps, field=a.field, nodes=int(len(psin)))
