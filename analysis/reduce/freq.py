"""Frequency spectra of 3D fields on flux surfaces (numpy + adios2 only).

usage: python freq.py <run_dir> <out.npz> --window LO:HI [--fields dpot,apars]
                      [--surfaces 0.90,0.95,0.98,1.00,1.02] [--stride N]

Samples every --stride-th xgc.3d file with LO <= step <= HI on the chosen surfaces (closed ones
for psi_N <= 1; beyond the separatrix the nearest open surface on the low-field side).
Each surface is split at R_axis into its low-field (lfs) and high-field (hfs) half.
Per field f and surface k:
  p_<f>_<k>_<side>[freq]   one-sided power spectral density [unit^2/Hz]: linear detrend, Hann window,
                           |rfft|^2 averaged over planes and nodes; sum(p) df = variance
  pn_<f>_<k>[freq, n]      signed-frequency power per toroidal harmonic near the outboard midplane
                           (|Z - Z_axis| < 0.15 minor radii): ifft in phi and in t, so power at
                           n > 0, f > 0 is exp(-i(n phi + w t)) + c.c., a pattern moving toward -phi
  rms_<f>[k, time]         rms of the n != 0 part on the surface
The spectral resolution is 1 / (window duration) and the Nyquist frequency 1 / (2 * sample spacing):
both are printed; a window with a restart whose output steps shift is flagged (uniform = 0).
The whole 3D field is read per sample, so use --stride on runs with large files.
"""
import argparse
import os

import numpy as np

import xgcred as X

ap = argparse.ArgumentParser()
ap.add_argument("run_dir")
ap.add_argument("out")
ap.add_argument("--window", required=True)
ap.add_argument("--fields", default="dpot,apars")
ap.add_argument("--surfaces", default="0.90,0.95,0.98,1.00,1.02")
ap.add_argument("--stride", type=int, default=1)
a = ap.parse_args()
run_dir = a.run_dir.rstrip("/")
adios2 = X.adios2
units = X.read_units(run_dir)
psix, r0, z0 = units["eq_x_psi"], units["eq_axis_r"], units["eq_axis_z"]
wedge = int(units.get("sml_wedge_n", 1))
w0, w1 = (int(x) for x in a.window.split(":"))

with adios2.FileReader(os.path.join(run_dir, "xgc.mesh.bp")) as f:
    rz = f.read("rz")
    psi = f.read("psi")
    region = f.read("region")
    sidx, slen, psurf = f.read("surf_idx"), np.ravel(f.read("surf_len")), np.ravel(f.read("psi_surf"))
off = X.surface_offset(sidx, slen, psi, psurf)
surfs = [sidx[s, :slen[s]] - off for s in range(len(slen))]
pn_s = psurf / psix
closed = np.array([len(i) >= 8 and np.mean(region[i] == 1) > 0.99 for i in surfs])
open_lfs = np.array([len(i) >= 8 and np.mean(region[i] == 2) > 0.5 and rz[i, 0].mean() > r0 for i in surfs])
a_minor = max(float(rz[region == 1, 0].max() - r0), 1e-6)
chosen = []
for t in (float(x) for x in a.surfaces.split(",")):
    cand = np.where(closed if t <= 1.0 else open_lfs)[0]
    if len(cand):
        s = int(cand[np.argmin(np.abs(pn_s[cand] - t))])
        if s not in chosen:
            chosen.append(s)
if not chosen:
    raise SystemExit("no usable mesh surface for --surfaces " + a.surfaces)
sides, mids = [], []
for s in chosen:
    idx = surfs[s]
    lfs = idx[rz[idx, 0] >= r0]
    hfs = idx[rz[idx, 0] < r0]
    sides.append({"lfs": lfs[np.argsort(rz[lfs, 1])], "hfs": hfs[np.argsort(rz[hfs, 1])]})
    mids.append(lfs[np.abs(rz[lfs, 1] - z0) < 0.15 * a_minor])
nodes = np.unique(np.concatenate([np.concatenate([d["lfs"], d["hfs"]]) for d in sides]))
where = {int(n): i for i, n in enumerate(nodes)}
loc = lambda arr: np.array([where[int(n)] for n in arr], dtype=int)

files = [(s, p) for s, p in X.step_files(run_dir, "xgc.3d") if w0 <= s <= w1][:: max(a.stride, 1)]
if len(files) < 8:
    raise SystemExit("only %d xgc.3d files in the window %s: too few for a spectrum" % (len(files), a.window))
with adios2.FileReader(files[0][1]) as f:
    fv = f.available_variables()
    nphi = int(np.atleast_2d(f.read("dpot")).shape[0])
fields = [v for v in a.fields.split(",") if v in fv]
data = np.zeros((len(fields), len(files), nphi, len(nodes)), dtype=np.float32)
steps, times, good = [], [], []
for it, (step, fn) in enumerate(files):
    try:
        with adios2.FileReader(fn) as f:
            for iv, v in enumerate(fields):
                data[iv, it] = np.atleast_2d(f.read(v))[:, nodes]
            times.append(float(X.scalar(f, "time", np.nan)))
    except Exception as exc:
        print("skip", fn, exc)
        continue
    steps.append(step)
    good.append(it)
data = data[:, good]
steps, times = np.array(steps), np.array(times)
nt = len(steps)
dts = np.diff(times)
dt = float(np.mean(dts))
uniform = bool(np.all(np.abs(dts - dt) < 0.02 * dt))
tt = np.arange(nt) - (nt - 1) / 2.0
win = np.hanning(nt)
freq = np.fft.rfftfreq(nt, dt)
freq_s = np.fft.fftshift(np.fft.fftfreq(nt, dt))


def detrend(x):
    """Remove the linear trend along axis 0."""
    slope = (x * tt.reshape((-1,) + (1,) * (x.ndim - 1))).sum(0) / (tt ** 2).sum()
    return x - x.mean(0) - slope * tt.reshape((-1,) + (1,) * (x.ndim - 1))


res = {"fields": np.array(fields), "steps": steps, "time": times, "freq": freq, "freq_signed": freq_s, "nphi": np.array(nphi),
       "wedge": np.array(wedge), "psin": pn_s[chosen], "surf": np.array(chosen), "uniform": np.array(int(uniform)),
       "dt": np.array(dt), "n": np.fft.fftfreq(nphi, 1.0 / nphi).astype(int) * wedge,
       "n_lfs": np.array([len(d["lfs"]) for d in sides]), "n_hfs": np.array([len(d["hfs"]) for d in sides]),
       "n_mid": np.array([len(m) for m in mids])}
norm = (win ** 2).sum() / dt
for iv, v in enumerate(fields):
    rms = np.zeros((len(chosen), nt))
    for k, d in enumerate(sides):
        allk = loc(np.concatenate([d["lfs"], d["hfs"]]))
        x = data[iv][:, :, allk].astype(np.float64)
        rms[k] = np.sqrt(np.mean((x - x.mean(axis=1, keepdims=True)) ** 2, axis=(1, 2)))
        for side in ("lfs", "hfs"):
            if len(d[side]) == 0:
                continue
            y = detrend(data[iv][:, :, loc(d[side])].astype(np.float64)) * win[:, None, None]
            p = (np.abs(np.fft.rfft(y, axis=0)) ** 2).mean(axis=(1, 2))
            p[1:] *= 2.0
            res["p_%s_%d_%s" % (v, k, side)] = (p / norm).astype(np.float64)
        if len(mids[k]) and nphi > 1:
            y = detrend(data[iv][:, :, loc(mids[k])].astype(np.float64)) * win[:, None, None]
            sp = np.fft.ifft(np.fft.ifft(y, axis=1), axis=0)
            res["pn_%s_%d" % (v, k)] = np.fft.fftshift(np.abs(sp) ** 2, axes=0).mean(axis=2).astype(np.float64)
    res["rms_" + v] = rms
X.finish(a.out, res, samples=int(nt), window=[int(steps[0]), int(steps[-1])], fields=fields, uniform=uniform,
         resolution_kHz=round(1e-3 / (nt * dt), 2), nyquist_kHz=round(0.5e-3 / dt, 1),
         surfaces=[round(float(x), 4) for x in pn_s[chosen]])
