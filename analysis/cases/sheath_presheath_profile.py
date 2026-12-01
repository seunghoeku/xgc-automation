"""Potential along field-aligned SOL surfaces approaching the outer target: presheath (resolved on the grid)
vs sheath (wall node -> grounded conductor, unresolved).  Conducting-sheath (mode 3) XGCa runs on the xgc-mesh grid.
usage: python sheath_presheath_profile.py <run_dir> <out_png> <step> [surf_ids comma list, default 42,43,44,45,46]"""
import sys, numpy as np, adios2
import matplotlib; matplotlib.use("Agg"); import matplotlib.pyplot as plt
plt.rcParams.update({"font.size": 10})
d, out = sys.argv[1:3]; STEP = int(sys.argv[3]); SURFS = [int(s) for s in (sys.argv[4] if len(sys.argv) > 4 else "42,43,44,45,46").split(",")]
rd = lambda f, k: np.asarray(f.read(k)).reshape(-1)
with adios2.FileReader(f"{d}/xgc.mesh.bp") as f:
    rz = f.read("rz"); psi = f.read("psi"); wall = np.asarray(f.read("grid_wall_nodes")).reshape(-1); si = f.read("surf_idx"); sl = f.read("surf_len"); ps = f.read("psi_surf"); tri = np.asarray(f.read("nd_connect_list"))
# grid_wall_nodes is written zero-based by the C++ I/O (devel202609+); older Fortran output was one-based. Decide from the triangulation boundary.
from collections import Counter
tri = tri - tri.min(); ecount = Counter()
for a, b, c in tri:
    for u, v in ((a, b), (b, c), (c, a)): ecount[(min(u, v), max(u, v))] += 1
bedges = [k for k, v in ecount.items() if v == 1]; bnodes = set(int(x) for x in np.array(bedges).ravel())
wall_base = 0 if set(wall.tolist()) == bnodes else 1 if set((wall - 1).tolist()) == bnodes else None
assert wall_base is not None, "grid_wall_nodes matches the mesh boundary with neither 0- nor 1-based indexing"
wall = wall - wall_base; print(f"grid_wall_nodes index base: {wall_base}")
with adios2.FileReader(f"{d}/xgc.equil.bp") as f: xpsi = float(rd(f, "eq_x_psi")[0]); xr = float(rd(f, "eq_x_r")[0]); xz = float(rd(f, "eq_x_z")[0]); ar = float(rd(f, "eq_axis_r")[0]); az = float(rd(f, "eq_axis_z")[0])
with adios2.FileReader(f"{d}/xgc.bfield.bp") as f: B = np.asarray(f.read("bfield"))
with adios2.FileReader(f"{d}/xgc.2d.{STEP:05d}.bp") as f: phi = rd(f, "pot0") + rd(f, "dpot"); shpot = rd(f, "shpot"); t2d = float(rd(f, "time")[0])
with adios2.FileReader(f"{d}/xgc.f2d.{STEP:05d}.bp") as f: Te = (rd(f, "e_T_para") + 2 * rd(f, "e_T_perp")) / 3; ne = rd(f, "e_den"); ni = rd(f, "i_den"); Ti = (rd(f, "i_T_para") + 2 * rd(f, "i_T_perp")) / 3
R, Z = rz[:, 0], rz[:, 1]; pn = psi / xpsi; Bt = np.linalg.norm(B, axis=0); Bp = np.hypot(B[0], B[1])
isw = np.zeros(len(R), bool); isw[wall] = True
ot_edges = [(a, b) for a, b in bedges if Z[a] < xz and Z[b] < xz and R[a] > xr and R[b] > xr]   # outer-target part
wall_pos = {int(n): i for i, n in enumerate(wall)}
def wall_point(psin):
    """intersection of the flux surface psin with the outer-target boundary, linear in psiN along the boundary edge"""
    best = None
    for a, b in ot_edges:
        pa, pb = pn[a], pn[b]
        if (pa - psin) * (pb - psin) <= 0 and pa != pb:
            w = (psin - pa) / (pb - pa); g = lambda v: v[a] + w * (v[b] - v[a])
            cand = dict(R=g(R), Z=g(Z), phi=g(phi), Te=g(Te), ne=g(ne), ni=g(ni), nodes=(int(a), int(b)), w=w, shpot=np.nan)
            if best is None or cand["Z"] < best["Z"]: best = cand                    # floor crossing (lowest Z) if several
    return best
rows = []
for k in SURFS:
    idx = si[k, :sl[k]] - 1
    if Z[idx[-1]] < xz and R[idx[-1]] > xr: idx = idx[::-1]           # outer-target end first
    assert Z[idx[0]] < xz and R[idx[0]] > xr, f"surface {k} does not end at the outer target"
    ds = np.hypot(np.diff(R[idx]), np.diff(Z[idx])); ratio = Bt[idx] / np.maximum(Bp[idx], 1e-3)
    Lpar = np.concatenate([[0], np.cumsum(ds * 0.5 * (ratio[1:] + ratio[:-1]))])
    if isw[idx[0]] or idx[0] in {a for e in ot_edges for a in e}:      # surface end node sits on the mesh boundary (wall)
        wp = dict(R=R[idx[0]], Z=Z[idx[0]], phi=phi[idx[0]], Te=Te[idx[0]], ne=ne[idx[0]], ni=ni[idx[0]], nodes=(int(idx[0]),), w=0, shpot=shpot[wall_pos[int(idx[0])]] if int(idx[0]) in wall_pos else np.nan); L0 = 0.0
    else:
        wp = wall_point(ps[k] / xpsi); dist = np.hypot(R[idx[0]] - wp["R"], Z[idx[0]] - wp["Z"]); L0 = dist * ratio[0]
    L = Lpar + L0
    # upstream reference: outboard midplane crossing (R > axis, Z closest to axis Z)
    ob = np.where(R[idx] > ar)[0]; jm = ob[np.argmin(np.abs(Z[idx][ob] - az))]
    rows.append(dict(k=k, psin=ps[k] / xpsi, idx=idx, L=L, wp=wp, jm=jm))
print(f"{d.rstrip('/').split('/')[-1]} gstep {STEP} (t = {t2d*1e3:.3f} ms): outer-target field lines, potential referenced to the grounded conductor (0 V)")
print(" surf  psiN   | wall pt (R,Z)   | phi_wall V  Te_wall eV  e*phi_wall/Te (sheath, unresolved) | phi_mid V  Te_mid  (phi_mid-phi_wall)/Te_wall (presheath on grid) | max phi on leg V @L  | n_wall/n_mid | L_par mid m | L_par inner tgt m")
for r in rows:
    idx, L, wp, jm = r["idx"], r["L"], r["wp"], r["jm"]
    leg = L < L[jm]; jmax = np.argmax(np.where(leg, phi[idx], -np.inf))
    print(f"  {r['k']:2d}  {r['psin']:.4f} | ({wp['R']:.3f},{wp['Z']:.3f}) | {wp['phi']:8.1f}   {wp['Te']:6.1f}    {wp['phi']/wp['Te']:5.2f}            | {phi[idx][jm]:8.1f}  {Te[idx][jm]:6.1f}   {(phi[idx][jm]-wp['phi'])/wp['Te']:5.2f}                 | {phi[idx][jmax]:7.1f} @ {L[jmax]:5.2f} | {wp['ne']/ne[idx][jm]:5.2f}      | {L[jm]:6.2f}     | {L[-1]:6.2f}")
    print(f"        first nodes from the wall point: L_par [m] " + " ".join(f"{v:.2f}" for v in L[:6]) + " | phi [V] " + " ".join(f"{v:.0f}" for v in phi[idx][:6]) + f" | wall nodes used {wp['nodes']} w={wp['w']:.2f} shpot {wp['shpot']:.1f}")
cols = plt.cm.viridis(np.linspace(0, .9, len(rows)))
fig, axs = plt.subplots(2, 2, figsize=(15, 10))
ax = axs[0, 0]
for r, c in zip(rows, cols):
    ax.plot(r["L"], phi[r["idx"]], "-", color=c, lw=1.2, label=rf"$\psi_N$ = {r['psin']:.4f}"); ax.plot(r["L"][r["jm"]], phi[r["idx"]][r["jm"]], "^", color=c, ms=7)
    ax.plot(0, r["wp"]["phi"], "s", color=c, ms=7)
ax.plot([], [], "s", color="k", label="wall point (sheath entrance on the grid)"); ax.plot([], [], "^", color="k", label="outboard midplane"); ax.axhline(0, color="k", lw=.8); ax.set_xlabel(r"$L_\parallel$ from the outer target [m]"); ax.set_ylabel(r"$\phi$ [V]"); ax.set_title("potential along the field line from the outer target (separatrix: to the X-point)"); ax.legend(fontsize=8); ax.grid(alpha=.3)
ax = axs[0, 1]; LZ = 2.5
for r, c in zip(rows, cols):
    m = r["L"] <= LZ; ax.plot(r["L"][m], phi[r["idx"]][m], "o-", color=c, ms=4, lw=1.2, label=rf"$\psi_N$ = {r['psin']:.4f}")
    ax.plot(0, r["wp"]["phi"], "s", color=c, ms=8); ax.plot([0, 0], [0, r["wp"]["phi"]], ":", color=c, lw=1.5)
ax.axhline(0, color="k", lw=.8, label="conductor (0 V)"); ax.set_xlim(-0.05, LZ); ax.set_xlabel(r"$L_\parallel$ from the outer target [m]"); ax.set_ylabel(r"$\phi$ [V]"); ax.set_title("zoom: last 2.5 m of $L_\\parallel$; dotted = unresolved sheath drop (wall node -> conductor)"); ax.legend(fontsize=8); ax.grid(alpha=.3)
ax = axs[1, 0]
for r, c in zip(rows, cols):
    m = r["L"] <= LZ; ax.plot(r["L"][m], phi[r["idx"]][m] / Te[r["idx"]][m], "o-", color=c, ms=4, lw=1.2, label=rf"$\psi_N$ = {r['psin']:.4f}")
    ax.plot(0, r["wp"]["phi"] / r["wp"]["Te"], "s", color=c, ms=8); ax.plot([0, 0], [0, r["wp"]["phi"] / r["wp"]["Te"]], ":", color=c, lw=1.5)
ax.axhline(0, color="k", lw=.8); ax.set_xlim(-0.05, LZ); ax.set_xlabel(r"$L_\parallel$ from the outer target [m]"); ax.set_ylabel(r"$e\phi/T_e$ (local $T_e$)"); ax.set_title(r"zoom: $e\phi/T_e$ (local $T_e$); square = sheath drop $e\phi_{wall}/T_e$ handed to the sheath model"); ax.legend(fontsize=8); ax.grid(alpha=.3)
ax = axs[1, 1]
for r, c in zip(rows, cols):
    m = r["L"] <= LZ; nm = ne[r["idx"]][r["jm"]]; ax.plot(r["L"][m], ne[r["idx"]][m] / nm, "o-", color=c, ms=4, lw=1.2, label=rf"$\psi_N$ = {r['psin']:.4f}"); ax.plot(0, r["wp"]["ne"] / nm, "s", color=c, ms=8)
ax.set_xlim(-0.05, LZ); ax.set_xlabel(r"$L_\parallel$ from the outer target [m]"); ax.set_ylabel(r"$n_e / n_e$(outboard midplane)"); ax.set_title("zoom: electron density along the leg (Bohm presheath: n_wall/n_upstream ~ 0.5)"); ax.legend(fontsize=8); ax.grid(alpha=.3)
fig.suptitle(f"{d.rstrip('/').split('/')[-1]}, gstep {STEP} (t = {t2d*1e3:.3f} ms): sheath vs presheath potential on outer-target field lines (conducting wall at 0 V)"); fig.tight_layout(); fig.savefig(out, dpi=130); print("wrote", out)
