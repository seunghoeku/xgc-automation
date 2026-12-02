"""One 3D field at one step, with what a torus rendering needs (numpy + adios2 only).

usage: python torus.py <run_dir> <out.npz> [--step N] [--field dpot]
       python torus.py <run_dir> <out.png> --render [--step N] [--surfaces 0.985] [--cut 0.75] ...

With --render the picture is drawn here (torusrender.py, needs pyvista with an off-screen VTK) and
only the PNG is written; without it the arrays are stored for rendering elsewhere.

Stores the field on every plane minus its toroidal mean (the n != 0 part, float32), the toroidal
mean, the mesh (R, Z, triangles, psi_N, region), the flux-surface table (zero-based), the
straight-field-line angle theta and q of each surface (for field-aligned interpolation between
planes), wedge_n and the sign of B_phi. --step is snapped to the nearest existing xgc.3d file
(default: the last one).
"""
import argparse
import os

import numpy as np

import xgcred as X

ap = argparse.ArgumentParser()
ap.add_argument("run_dir")
ap.add_argument("out")
ap.add_argument("--step", type=int)
ap.add_argument("--field", default="dpot")
ap.add_argument("--render", action="store_true")
ap.add_argument("--rid", default="")
ap.add_argument("--label", default="")
ap.add_argument("--surfaces", default="0.985")
ap.add_argument("--cut", type=float, default=0.75)
ap.add_argument("--sub", type=int, default=8)
ap.add_argument("--clim", type=float)
ap.add_argument("--view", default="0,32")
ap.add_argument("--psi-max", type=float)
ap.add_argument("--size", default="2560,1440")
ap.add_argument("--style", default="dark")
ap.add_argument("--fade", type=float, default=0.15)
ap.add_argument("--zoom", type=float, default=1.0)
ap.add_argument("--colorbar", action="store_true")
ap.add_argument("--surface-opacity", type=float, default=0.9)
ap.add_argument("--title")
a = ap.parse_args()
run_dir = a.run_dir.rstrip("/")
adios2 = X.adios2
units = X.read_units(run_dir)
psix = units["eq_x_psi"]

files = X.step_files(run_dir, "xgc.3d")
if not files:
    raise SystemExit("no xgc.3d.*.bp files: a torus rendering needs an XGC1 run")
avail = np.array([s for s, _ in files])
i = len(files) - 1 if a.step is None else int(np.argmin(np.abs(avail - a.step)))
step, fn = files[i]

with adios2.FileReader(os.path.join(run_dir, "xgc.mesh.bp")) as f:
    mv = f.available_variables()
    rz = f.read("rz")
    psi = f.read("psi")
    region = f.read("region")
    tri = f.read("nd_connect_list")
    sidx, slen, psurf = f.read("surf_idx"), np.ravel(f.read("surf_len")), np.ravel(f.read("psi_surf"))
    theta = f.read("theta") if "theta" in mv else None
    qs = np.ravel(f.read("qsafety")) if "qsafety" in mv else None
off = X.surface_offset(sidx, slen, psi, psurf)
res = {"m_r": rz[:, 0].astype(np.float32), "m_z": rz[:, 1].astype(np.float32), "m_tri": tri.astype(np.int32),
       "m_psin": (psi / psix).astype(np.float32), "m_region": region.astype(np.int16),
       "surf_idx": (sidx - off).astype(np.int32), "surf_len": slen.astype(np.int32), "psin_surf": psurf / psix,
       "wedge": np.array(int(units.get("sml_wedge_n", 1))), "axis": np.array([units["eq_axis_r"], units["eq_axis_z"]]),
       "field": np.array(a.field)}
if theta is not None:
    res["theta"] = theta.astype(np.float32)
if qs is not None:
    res["qsafety"] = qs
try:
    with adios2.FileReader(os.path.join(run_dir, "xgc.bfield.bp")) as f:
        b = np.asarray(f.read("bfield"))
    if b.shape[0] != 3:
        b = b.T
    res["bphi_sign"] = np.array(np.sign(np.mean(b[2])))
except Exception as exc:
    print("no xgc.bfield.bp:", exc)
with adios2.FileReader(fn) as f:
    d = np.atleast_2d(np.asarray(f.read(a.field), dtype=np.float64))
    res["time"] = np.array(float(X.scalar(f, "time", np.nan)))
    res["gstep"] = np.array(int(X.scalar(f, "gstep", step)))
if d.shape[1] != rz.shape[0]:
    d = d.T
n0 = d.mean(axis=0)
res["n0"] = n0.astype(np.float32)
res["ne0"] = (d - n0).astype(np.float32)
res["step"] = np.array(step)
if a.render:
    import json

    import torusrender

    num = torusrender.render(res, a.rid or os.path.basename(run_dir), a.label or a.rid or os.path.basename(run_dir), a.out,
                             surfaces=tuple(float(x) for x in a.surfaces.split(",")), cut=a.cut, sub=a.sub, clim=a.clim,
                             view=tuple(float(x) for x in a.view.split(",")), psi_max=a.psi_max,
                             size=tuple(int(x) for x in a.size.split(",")), style=a.style, fade=a.fade, zoom=a.zoom, colorbar=a.colorbar, surface_opacity=a.surface_opacity, title=a.title)
    num.update(out=a.out, bytes=os.path.getsize(a.out), steps_available=[int(avail[0]), int(avail[-1])])
    print("XGC_ANALYZE_RESULT " + json.dumps(num))
    raise SystemExit(0)
X.finish(a.out, res, step=int(step), field=a.field, planes=int(d.shape[0]), nodes=int(d.shape[1]),
         wedge=int(res["wedge"]), steps_available=[int(avail[0]), int(avail[-1])])
