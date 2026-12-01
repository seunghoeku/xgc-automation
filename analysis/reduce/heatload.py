"""Wall heat load from xgc.heatdiag2.bp (diag_heat_mode 2: every wall segment), numpy + adios2 only.

usage: python heatload.py <run_dir> <out.npz> [--block 10]

Per record (restart overlaps removed): <sp>_P [W], <sp>_G [1/s] deposited on the whole wall
(all wedges), for every species present. Per block of --block records, time-weighted:
<sp>_Pseg, <sp>_Gseg, <sp>_Pparseg [per wall segment]. Geometry: r, z, psi, ds, strike_angle of
the segments, the X-point and axis, and the outer-midplane R(psi_N) map with B_pol at the
separatrix (xgc.bfieldm.bp) so that the plot needs no other file.
Deposition per record is the amount since the previous record, hence the division by dt.
"""
import argparse
import os

import numpy as np

import xgcred as X

ap = argparse.ArgumentParser()
ap.add_argument("run_dir")
ap.add_argument("out")
ap.add_argument("--block", type=int, default=10)
a = ap.parse_args()
run_dir = a.run_dir.rstrip("/")
adios2 = X.adios2
units = X.read_units(run_dir)
wedge = units.get("sml_wedge_n", 1.0)
blk = max(a.block, 1)
CHUNK = 200

res = {"wedge_n": np.array(wedge), "block": np.array(blk), "psix": np.array(units["eq_x_psi"]),
       "eq_axis_r": np.array(units["eq_axis_r"]), "eq_axis_z": np.array(units["eq_axis_z"])}
try:
    with adios2.FileReader(os.path.join(run_dir, "xgc.equil.bp")) as f:
        for k in ("eq_x_r", "eq_x_z", "eq_x2_r", "eq_x2_z", "eq_x2_psi"):
            v = X.scalar(f, k)
            if v is not None:
                res[k] = np.array(float(v))
except Exception as exc:
    print("no xgc.equil.bp:", exc)
try:
    with adios2.FileReader(os.path.join(run_dir, "xgc.bfieldm.bp")) as f:
        pn, rm, dpdr = np.ravel(f.read("psi_n")), np.ravel(f.read("rmajor")), np.ravel(f.read("dpdr"))
    o = rm > units["eq_axis_r"]
    s = np.argsort(pn[o])
    res["mid_psin"], res["mid_r"], res["mid_dpdr"] = pn[o][s], rm[o][s], dpdr[o][s]
except Exception as exc:
    print("no xgc.bfieldm.bp (midplane mapping unavailable):", exc)

with adios2.FileReader(os.path.join(run_dir, "xgc.heatdiag2.bp")) as f:
    v = f.available_variables()
    n = int(v["time"]["AvailableStepsCount"])
    t_all = np.ravel(f.read("time", step_selection=[0, n]))
    g_all = np.ravel(f.read("gstep", step_selection=[0, n])).astype(int)
    keep = X.keep_last_per_gstep(g_all)
    t, gs = t_all[keep], g_all[keep]
    dt = np.diff(t, prepend=np.nan)
    dt[0] = dt[1] if len(dt) > 1 else 1.0
    for k in ("r", "z", "psi", "ds", "strike_angle"):
        res[k] = np.ravel(f.read(k, step_selection=[n - 1, 1]))
    nseg = len(res["r"])
    sps = [p for p in ("e", "i", "i2", "i3") if p + "_number" in v]
    nb = len(keep) // blk
    pos = {int(i): j for j, i in enumerate(keep)}          # record index -> position among kept
    tot = {(p, q): np.zeros(len(keep)) for p in sps for q in "PG"}
    seg = {(p, q): np.zeros((nb, nseg)) for p in sps for q in ("Pseg", "Gseg", "Pparseg")}
    wsum = np.zeros(nb)
    for c0 in range(0, n, CHUNK):
        cn = min(CHUNK, n - c0)
        sel = [i for i in range(c0, c0 + cn) if i in pos]
        if not sel:
            continue
        loc = np.array(sel) - c0
        j = np.array([pos[i] for i in sel])
        b = j // blk
        inb = b < nb
        for p in sps:
            raw = {}
            for q in ("number", "para_energy", "perp_energy"):
                arr = np.asarray(f.read("%s_%s" % (p, q), step_selection=[c0, cn])).reshape(cn, -1)[loc]
                raw[q] = arr[:, -nseg:]                      # a leading null segment, when present, is dropped
            rate = wedge / dt[j][:, None]
            E = (raw["para_energy"] + raw["perp_energy"]) * rate
            N = raw["number"] * rate
            Ep = raw["para_energy"] * rate
            tot[(p, "P")][j], tot[(p, "G")][j] = E.sum(1), N.sum(1)
            w = dt[j][:, None]
            for name, A in (("Pseg", E), ("Gseg", N), ("Pparseg", Ep)):
                np.add.at(seg[(p, name)], b[inb], (A * w)[inb])
        np.add.at(wsum, b[inb], dt[j][inb])

res.update(time=t, gstep=gs, dt=dt, species=np.array(sps))
for p in sps:
    res[p + "_P"], res[p + "_G"] = tot[(p, "P")], tot[(p, "G")]
    for name in ("Pseg", "Gseg", "Pparseg"):
        res["%s_%s" % (p, name)] = (seg[(p, name)] / np.maximum(wsum, 1e-300)[:, None]).astype(np.float32)
if nb:
    res["block_gstep"] = gs[: nb * blk].reshape(nb, blk)[:, [0, -1]]
    res["block_time"] = t[: nb * blk].reshape(nb, blk).mean(1)
X.finish(a.out, res, records=int(len(keep)), blocks=int(nb), segments=int(nseg), species=sps,
         gstep_last=int(gs[-1]), wall_power_last_MW={p: round(float(res[p + "_P"][-20:].mean()) / 1e6, 4) for p in sps})
