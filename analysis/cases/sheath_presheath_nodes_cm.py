"""Centimetre-scale view of the sheath/presheath potential at the outer target: the mesh itself around the strike point and
the node-by-node profiles along the aligned SOL surfaces vs the poloidal distance from the wall node.
usage: python sheath_presheath_nodes_cm.py <run_dir> <out_png> <step> [s_max_cm=10] [surf_ids=42,43,44,45,46]"""
import sys, numpy as np, adios2
import matplotlib; matplotlib.use("Agg"); import matplotlib.pyplot as plt
from xgc_mesh_wall import wall_nodes0, boundary_nodes
plt.rcParams.update({"font.size": 10})
d, out = sys.argv[1:3]; STEP = int(sys.argv[3]); SMAX = float(sys.argv[4]) if len(sys.argv) > 4 else 10.0
SURFS = [int(s) for s in (sys.argv[5] if len(sys.argv) > 5 else "42,43,44,45,46").split(",")]
rd = lambda f, k: np.asarray(f.read(k)).reshape(-1)
with adios2.FileReader(f"{d}/xgc.mesh.bp") as f:
    rz = f.read("rz"); psi = f.read("psi"); wall = wall_nodes0(f); si = f.read("surf_idx"); sl = f.read("surf_len"); ps = f.read("psi_surf"); tri = np.asarray(f.read("nd_connect_list"))
tri = tri - tri.min()
with adios2.FileReader(f"{d}/xgc.equil.bp") as f: xpsi = float(rd(f, "eq_x_psi")[0]); xr = float(rd(f, "eq_x_r")[0]); xz = float(rd(f, "eq_x_z")[0]); ar = float(rd(f, "eq_axis_r")[0]); az = float(rd(f, "eq_axis_z")[0])
with adios2.FileReader(f"{d}/xgc.bfield.bp") as f: B = np.asarray(f.read("bfield"))
with adios2.FileReader(f"{d}/xgc.2d.{STEP:05d}.bp") as f: phi = rd(f, "pot0") + rd(f, "dpot"); t2d = float(rd(f, "time")[0])
with adios2.FileReader(f"{d}/xgc.f2d.{STEP:05d}.bp") as f: Te = (rd(f, "e_T_para") + 2 * rd(f, "e_T_perp")) / 3; ne = rd(f, "e_den"); Ti = (rd(f, "i_T_para") + 2 * rd(f, "i_T_perp")) / 3
R, Z = rz[:, 0], rz[:, 1]; pn = psi / xpsi; Bt = np.linalg.norm(B, axis=0); Bp = np.hypot(B[0], B[1])
isw = np.zeros(len(R), bool); isw[wall] = True
rows = []
for k in SURFS:
    idx = si[k, :sl[k]] - 1
    if Z[idx[-1]] < xz and R[idx[-1]] > xr: idx = idx[::-1]
    assert isw[idx[0]], f"surface {k}: first node {idx[0]} is not a wall node"
    ds = np.hypot(np.diff(R[idx]), np.diff(Z[idx])); s = np.concatenate([[0], np.cumsum(ds)]); ratio = Bt[idx] / np.maximum(Bp[idx], 1e-3)
    Lpar = np.concatenate([[0], np.cumsum(ds * 0.5 * (ratio[1:] + ratio[:-1]))])
    ob = np.where(R[idx] > ar)[0]; jm = ob[np.argmin(np.abs(Z[idx][ob] - az))]
    rho_s = np.sqrt(2 * 1.6726e-27 * Te[idx[0]] * 1.602e-19) / (1.602e-19 * Bt[idx[0]])        # deuterium sound gyroradius at the wall node
    rows.append(dict(k=k, psin=ps[k] / xpsi, idx=idx, s=s * 100, L=Lpar, jm=jm, rho_s=rho_s))
print(f"{d.rstrip('/').split('/')[-1]} gstep {STEP} (t = {t2d*1e3:.3f} ms): node-by-node values from the outer-target wall node (s = poloidal distance along the surface)")
for r in rows:
    idx, s, L = r["idx"], r["s"], r["L"]; m = s <= SMAX
    print(f"-- surf {r['k']} psiN {r['psin']:.4f}: wall node {idx[0]} at ({R[idx[0]]:.4f},{Z[idx[0]]:.4f}), B/Bp = {Bt[idx[0]]/Bp[idx[0]]:.1f}, rho_s = {r['rho_s']*1e3:.2f} mm, Te_wall {Te[idx[0]]:.1f} eV")
    print("   s [cm]     " + " ".join(f"{v:6.2f}" for v in s[m])); print("   L_par [m]  " + " ".join(f"{v:6.2f}" for v in L[m]))
    print("   phi [V]    " + " ".join(f"{v:6.1f}" for v in phi[idx][m])); print("   e phi/Te   " + " ".join(f"{v:6.2f}" for v in (phi[idx] / Te[idx])[m]))
    print("   ne/ne_mid  " + " ".join(f"{v:6.2f}" for v in (ne[idx] / ne[idx][r['jm']])[m])); print("   Te [eV]    " + " ".join(f"{v:6.1f}" for v in Te[idx][m]))
cols = plt.cm.viridis(np.linspace(0, .9, len(rows)))
fig, axs = plt.subplots(2, 2, figsize=(15, 11))
# (a) the mesh around the outer strike point
ax = axs[0, 0]; win = (R > 0.965) & (R < 1.085) & (Z > -0.478) & (Z < -0.395)
tw = tri[win[tri].all(1)]
for a, b, c in tw: ax.plot([R[a], R[b], R[c], R[a]], [Z[a], Z[b], Z[c], Z[a]], "-", color="0.8", lw=.5, zorder=1)
bset = boundary_nodes(tri); bl = [(a, b) for a, b, c in tri for (a, b) in ((a, b), (b, c), (c, a)) if a in bset and b in bset and win[a] and win[b]]
for a, b in bl: ax.plot([R[a], R[b]], [Z[a], Z[b]], "-", color="k", lw=2, zorder=2)
ax.plot(R[win & ~isw], Z[win & ~isw], ".", color="0.45", ms=3, zorder=3, label="mesh nodes"); ax.plot(R[win & isw], Z[win & isw], "s", color="k", ms=5, zorder=4, label="wall nodes (sheath applied here)")
for r, c in zip(rows, cols):
    idx = r["idx"]; mm = win[idx]; ax.plot(R[idx][mm], Z[idx][mm], "o-", color=c, ms=5, lw=1.2, zorder=5, label=rf"$\psi_N$ = {r['psin']:.4f}")
ax.plot(xr, xz, "x", color="r", ms=8, label="X-point"); ax.set_aspect("equal"); ax.set_xlim(0.965, 1.085); ax.set_ylim(-0.478, -0.395)
ax.plot([1.07, 1.08], [-0.47, -0.47], "-", color="r", lw=3); ax.text(1.075, -0.4675, "1 cm", ha="center", color="r", fontsize=9)
ax.set_xlabel("R [m]"); ax.set_ylabel("Z [m]"); ax.set_title("mesh at the outer strike point (black = wall boundary)"); ax.legend(fontsize=7, loc="upper left")
def prof(ax, y, ylabel, title, zero=True):
    for r, c in zip(rows, cols):
        idx, s = r["idx"], r["s"]; m = s <= SMAX
        ax.plot(s[m], y(idx)[m], "o-", color=c, ms=6, lw=1.2, label=rf"$\psi_N$ = {r['psin']:.4f}"); ax.plot(0, y(idx)[0], "s", color=c, ms=10, mec="k")
        if zero: ax.plot([0, 0], [0, y(idx)[0]], ":", color=c, lw=1.5)
    if zero: ax.axhline(0, color="k", lw=.8)
    ax.axvspan(0, rows[0]["rho_s"] * 100 * 3, color="orange", alpha=.15, label=r"3 $\rho_s$ (magnetic presheath scale)")
    ax.set_xlim(-0.2, SMAX); ax.set_xlabel("poloidal distance from the wall node along the surface [cm]"); ax.set_ylabel(ylabel); ax.set_title(title); ax.grid(alpha=.3); ax.legend(fontsize=8)
prof(axs[0, 1], lambda i: phi[i], r"$\phi$ [V]", "potential node by node (square = wall node, dotted = unresolved sheath drop to 0 V)")
prof(axs[1, 0], lambda i: phi[i] / Te[i], r"$e\phi/T_e$ (local $T_e$)", r"$e\phi/T_e$ node by node")
prof(axs[1, 1], lambda i: ne[i] / ne[i][0] * 0 + ne[i] / ne[rows[0]["idx"][rows[0]["jm"]]] if False else ne[i] / ne[i].max(), r"$n_e / \max(n_e$ on the surface$)$", "electron density node by node (normalised to the surface maximum)", zero=False)
fig.suptitle(f"{d.rstrip('/').split('/')[-1]}, gstep {STEP} (t = {t2d*1e3:.3f} ms): sheath entrance and presheath at the outer target, centimetre scale"); fig.tight_layout(); fig.savefig(out, dpi=130); print("wrote", out)
