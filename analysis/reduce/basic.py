"""Bounded reduction of one XGC run for a first look (needs numpy + adios2 only).

usage: python basic.py <run_dir> <out.npz> [--force] [--stride N] [--bands 0.85,0.95]

Reads xgc.oneddiag.bp (all records, restart overlaps removed), xgc.volumes.bp,
xgc.mesh.bp, xgc.bfield.bp and the xgc.3d.*.bp series (xgc.2d.*.bp for XGCa)
and writes one small npz. File-access dominant; the only raw field kept is one
n != 0 potential snapshot on plane 0.

Incremental: when <out.npz> already exists, per-step results of 3D files that
have not changed since are reused and only new files are read (--force
recomputes everything).

Conventions fixed here so callers do not have to rediscover them:
  * total-f moments are the *_df_1d group; the plain *_1d group (markers only)
    is kept for density, temperature and the geometric <|grad psi|^2>.
  * od_dvdp is dV/dpsi of ONE wedge; flows through a whole surface need
    * u_sml_wedge_n (analysis/lib/basicdata.py does that).
  * omp_* are one node per flux surface, the one nearest the outboard midplane.
  * t3_band_power is |rfft over planes / nplanes|^2, volume-averaged over
    closed-surface nodes within +-0.02 of each band centre; n = k * wedge_n.
"""
import argparse
import os

import numpy as np

import xgcred as X

ap = argparse.ArgumentParser()
ap.add_argument("run_dir")
ap.add_argument("out")
ap.add_argument("--force", action="store_true")
ap.add_argument("--stride", type=int, default=1, help="use every N-th 3D file")
ap.add_argument("--bands", default="0.85,0.95")
a = ap.parse_args()
run_dir = a.run_dir.rstrip("/")
adios2 = X.adios2
res = {}

units = X.read_units(run_dir)
psix = units["eq_x_psi"]
for k, v in units.items():
    res["u_" + k] = np.array(v)
res["psix"] = np.array(psix)

# ---- 1D diagnostics ----------------------------------------------------------
DF = ["gc_density", "perp_temperature", "parallel_mean_en", "parallel_flow", "toroidal_flow",
      "poloidal_ExB_flow", "radial_en_flux", "radial_en_flux_ExB", "radial_en_flux_3db",
      "radial_flux", "radial_flux_ExB", "radial_flux_3db", "radial_mom_flux", "radial_mom_flux_ExB",
      "grad_psi_sqr"]
PLAIN = ["gc_density", "perp_temperature", "parallel_mean_en", "grad_psi_sqr"]
od = X.Oned(run_dir)
prefixes = od.prefixes()
res["species_prefixes"] = np.array(prefixes)
res["od_gstep"] = od.gstep
res["od_time"] = od.read("time")[:, 0]
res["od_psi"] = od.first("psi")
if od.has("psi00"):
    res["od_psi00"] = od.first("psi00") / psix
for p in prefixes:
    for c in DF:
        n = "%s%s_df_1d" % (p, c)
        if od.has(n):
            res["od_" + n] = od.read(n)
    for c in PLAIN:
        n = "%s%s_1d" % (p, c)
        if od.has(n):
            res["od_" + n] = od.read(n)
for n in ("pot00_1d", "iden00_1d", "eden00_1d"):
    if od.has(n):
        res["od_" + n] = od.read(n)
if od.has("psi_mks"):
    pmks = od.first("psi_mks")
    dpsi = np.zeros_like(pmks)
    dpsi[1:-1] = 0.5 * (pmks[2:] - pmks[:-2])
    dpsi[0], dpsi[-1] = dpsi[1], dpsi[-2]
    try:
        with adios2.FileReader(os.path.join(run_dir, "xgc.volumes.bp")) as f:
            vol1d = np.ravel(f.read("diag_1d_vol"))
        res["od_dvdp"] = vol1d / dpsi
    except Exception as exc:
        print("no xgc.volumes.bp diag_1d_vol:", exc)
n_od = len(od.gstep)
od.close()

# ---- mesh and field ----------------------------------------------------------
with adios2.FileReader(os.path.join(run_dir, "xgc.mesh.bp")) as f:
    mv = f.available_variables()
    rz = f.read("rz")
    psi = f.read("psi")
    region = f.read("region")
    tri = f.read("nd_connect_list")
    vol = f.read("node_vol")
    surf = None
    if all(k in mv for k in ("surf_idx", "surf_len", "psi_surf")):
        surf = (f.read("surf_idx"), np.ravel(f.read("surf_len")), np.ravel(f.read("psi_surf")))
psin = psi / psix
res["m_r"], res["m_z"], res["m_psin"], res["m_region"] = rz[:, 0], rz[:, 1], psin, region
res["m_tri"] = tri.astype(np.int32)
bpol = bmag = None
try:
    with adios2.FileReader(os.path.join(run_dir, "xgc.bfield.bp")) as f:
        b = np.asarray(f.read("bfield"))
    if b.shape[0] != 3:
        b = b.T
    bpol, bmag = np.sqrt(b[0] ** 2 + b[1] ** 2), np.sqrt((b ** 2).sum(0))
    res["u_bphi_sign"] = np.array(np.sign(np.mean(b[2])))
except Exception as exc:
    print("no xgc.bfield.bp bfield:", exc)

r0, z0 = units["eq_axis_r"], units["eq_axis_z"]
omp = []
if surf is not None:
    sidx, slen, psurf = surf
    off = X.surface_offset(sidx, slen, psi, psurf)
    for s in range(len(slen)):
        idx = sidx[s, :slen[s]] - off
        if len(idx) < 4 or np.mean(region[idx] == 3) >= 0.5:
            continue
        out = idx[rz[idx, 0] > r0]
        if len(out):
            omp.append(int(out[np.argmin(np.abs(rz[out, 1] - z0))]))
if not omp:  # no surface table: fall back to a thin strip around the midplane
    strip = np.where((rz[:, 0] > r0) & (np.abs(rz[:, 1] - z0) < 0.006) & (region != 100))[0]
    omp = list(strip)
omp = np.array(sorted(set(omp), key=lambda n: rz[n, 0]))
res["omp_nodes"], res["omp_r"], res["omp_z"], res["omp_psin"] = omp, rz[omp, 0], rz[omp, 1], psin[omp]
if bpol is not None:
    res["omp_bp"], res["omp_b"] = bpol[omp], bmag[omp]

# radial bins over closed (1) + SOL (2) nodes; private flux (3) and wall (100) excluded
edges = np.linspace(0.0, psin[region != 100].max(), 81)
cent = 0.5 * (edges[1:] + edges[:-1])
nbin = len(cent)
bidx = np.digitize(psin, edges) - 1
ok = ((region == 1) | (region == 2)) & (bidx >= 0) & (bidx < nbin)
cnt = np.bincount(bidx[ok], weights=vol[ok], minlength=nbin)[:nbin]
res["bin_psin"], res["bin_edges"] = cent, edges
band = ok & (psin > 0.9) & (psin < 1.0)
centers = np.array([float(x) for x in a.bands.split(",")])
bmasks = [(region == 1) & (np.abs(psin - c) < 0.02) for c in centers]
res["band_centers"] = centers

# ---- per-step series ---------------------------------------------------------
stem = "xgc.3d"
files = X.step_files(run_dir, stem)
if not files:
    stem = "xgc.2d"
    files = X.step_files(run_dir, stem)
if a.stride > 1 and files:
    files = files[::a.stride] + ([files[-1]] if (len(files) - 1) % a.stride else [])
res["series_stem"] = np.array(stem)

prev = None
if os.path.exists(a.out) and not a.force:
    try:
        p = np.load(a.out)
        if ("t3_step" in p.files and len(p["bin_psin"]) == nbin and np.array_equal(p["omp_nodes"], omp)
                and np.array_equal(p["band_centers"], centers)):
            prev = {k: p[k] for k in p.files if k.startswith("t3_") or k.startswith("snap_")}
    except Exception as exc:
        print("ignoring unreadable previous reduction:", exc)
cache = {int(s): i for i, s in enumerate(prev["t3_step"])} if prev else {}
ROWS = ["t3_gstep", "t3_time", "t3_mtime", "t3_dphi_rms_bin", "t3_dpot_n0_bin", "t3_pot0_omp",
        "t3_nspec", "t3_band_power", "t3_shpot"]
rows = {k: [] for k in ROWS}
steps, n_new, snap = [], 0, None
for step, fn in files:
    mt = X.bp_mtime(fn)
    i = cache.get(step)
    if i is not None and prev["t3_mtime"][i] >= mt:
        for k in ROWS:
            if k in prev:
                rows[k].append(prev[k][i])
        steps.append(step)
        continue
    try:
        with adios2.FileReader(fn) as f:
            fv = f.available_variables()
            g = int(X.scalar(f, "gstep", step))
            t = float(X.scalar(f, "time", np.nan))
            dpot = np.atleast_2d(f.read("dpot"))            # (nplanes, nnode)
            pot0 = np.ravel(f.read("pot0"))
            sh = np.ravel(f.read("shpot")) if "shpot" in fv else None
    except Exception as exc:  # a file still being written by a running job
        print("skip", fn, exc)
        continue
    npl = dpot.shape[0]
    mean = dpot.mean(axis=0, keepdims=True)
    dn = dpot - mean                                         # toroidal n != 0 part
    rms2 = (dn ** 2).mean(axis=0)
    rows["t3_dphi_rms_bin"].append(np.sqrt(np.bincount(bidx[ok], weights=(rms2 * vol)[ok], minlength=nbin)[:nbin]
                                           / np.maximum(cnt, 1e-30)))
    rows["t3_dpot_n0_bin"].append(np.bincount(bidx[ok], weights=(mean[0] * vol)[ok], minlength=nbin)[:nbin]
                                  / np.maximum(cnt, 1e-30))
    rows["t3_pot0_omp"].append(pot0[omp])
    ft = np.fft.rfft(dpot, axis=0)
    rows["t3_nspec"].append(((np.abs(ft[:, band]) ** 2) * vol[band]).sum(axis=1) / vol[band].sum())
    rows["t3_band_power"].append([((np.abs(ft[:, m] / npl) ** 2) * vol[m]).sum(axis=1) / max(vol[m].sum(), 1e-30)
                                  for m in bmasks])
    if sh is not None:
        rows["t3_shpot"].append(sh)
    rows["t3_gstep"].append(g)
    rows["t3_time"].append(t)
    rows["t3_mtime"].append(mt)
    steps.append(step)
    n_new += 1
    snap = (dn[0].astype(np.float32), g)

if steps:
    res["t3_step"] = np.array(steps)
    for k in ROWS:
        if len(rows[k]) == len(steps):
            res[k] = np.array(rows[k])
    # keep the newest snapshot, whether it was just computed or comes from the cache
    if prev is not None and "snap_dphi_n_ne0" in prev and (snap is None or int(prev["snap_gstep"]) > snap[1]):
        snap = (prev["snap_dphi_n_ne0"], int(prev["snap_gstep"]))
    if snap is not None:
        res["snap_dphi_n_ne0"], res["snap_gstep"] = snap[0], np.array(snap[1])
res["n_files_3d"] = np.array(len(steps))

X.finish(a.out, res, records_1d=int(n_od), files_3d=len(steps), files_3d_new=n_new, series=stem,
         omp_nodes=int(len(omp)), species=list(prefixes),
         gstep_last=int(res["od_gstep"][-1]))
