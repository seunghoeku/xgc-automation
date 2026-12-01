"""Sign of the charge at the potential dip next to the wall: curvature of phi (along the surface and the 2-D Laplacian from a
local quadratic fit) vs the deposited gyrocenter charge n_i - n_e, for the first nodes of the outer-target SOL surfaces.
Gyrokinetic quasi-neutrality: n_e - n_i,gc = n_pol = (n m_i / (e B^2)) Lap_perp(phi)  (ions polarise into potential wells).
usage: python wall_dip_charge.py <run_dir> <step> [surf_ids=42,43,44,45,46]"""
import sys, numpy as np, adios2
from xgc_mesh_wall import wall_nodes0
d = sys.argv[1]; STEP = int(sys.argv[2]); SURFS = [int(s) for s in (sys.argv[3] if len(sys.argv) > 3 else "42,43,44,45,46").split(",")]
rd = lambda f, k: np.asarray(f.read(k)).reshape(-1)
with adios2.FileReader(f"{d}/xgc.mesh.bp") as f:
    rz = f.read("rz"); psi = f.read("psi"); wall = wall_nodes0(f); si = f.read("surf_idx"); sl = f.read("surf_len"); ps = f.read("psi_surf"); tri = np.asarray(f.read("nd_connect_list"))
tri = tri - tri.min()
with adios2.FileReader(f"{d}/xgc.equil.bp") as f: xpsi = float(rd(f, "eq_x_psi")[0]); xr = float(rd(f, "eq_x_r")[0]); xz = float(rd(f, "eq_x_z")[0])
with adios2.FileReader(f"{d}/xgc.bfield.bp") as f: B = np.asarray(f.read("bfield"))
with adios2.FileReader(f"{d}/xgc.2d.{STEP:05d}.bp") as f: phi = rd(f, "pot0") + rd(f, "dpot"); eden = rd(f, "eden"); iden = rd(f, "iden"); nep = rd(f, "ne00_predictor"); nefsa = rd(f, "ne00_deposited_fsa")
with adios2.FileReader(f"{d}/xgc.f2d.{STEP:05d}.bp") as f: e_den = rd(f, "e_den"); i_den = rd(f, "i_den"); Te = (rd(f, "e_T_para") + 2 * rd(f, "e_T_perp")) / 3
R, Z = rz[:, 0], rz[:, 1]; Bt = np.linalg.norm(B, axis=0); n = len(R)
nbr = [set() for _ in range(n)]
for a, b, c in tri:
    nbr[a].update((b, c)); nbr[b].update((a, c)); nbr[c].update((a, b))
def lap2d(i, rings=2):
    """phi_RR + phi_ZZ from a least-squares quadratic fit over the node's neighbourhood (rings of the triangulation)"""
    S = {i}
    for _ in range(rings): S = S | set().union(*(nbr[j] for j in S))
    S = np.array(sorted(S)); x = R[S] - R[i]; y = Z[S] - Z[i]
    A = np.c_[np.ones_like(x), x, y, 0.5 * x**2, x * y, 0.5 * y**2]; c = np.linalg.lstsq(A, phi[S], rcond=None)[0]
    return c[3] + c[5], c[3], c[5], len(S)
MI = 2 * 1.6726e-27; E = 1.602e-19
print(f"{d.rstrip('/').split('/')[-1]} gstep {STEP}: first nodes from the outer-target wall node")
print("  node j: s[cm] | phi[V] | d2phi/ds2 along surf [kV/m2] | Lap2D phi (fit) [kV/m2] | n_pol = n m_i Lap/(e B^2) [1e15 m-3] (n_pol/n_e %) | (iden-eden)/eden % | (ne00_pred-eden)/eden % | (i_den-e_den)/e_den % f2d | n_e [1e18]")
for k in SURFS:
    idx = si[k, :sl[k]] - 1
    if Z[idx[-1]] < xz and R[idx[-1]] > xr: idx = idx[::-1]
    ds = np.hypot(np.diff(R[idx]), np.diff(Z[idx])); s = np.concatenate([[0], np.cumsum(ds)])
    print(f"-- surf {k} psiN {ps[k]/xpsi:.4f}")
    for j in range(5):
        i = idx[j]
        d2s = (phi[idx[j+1]] - 2 * phi[i] + phi[idx[j-1]]) / (0.5 * (ds[j] + ds[j-1]))**2 if 0 < j < len(idx) - 1 else np.nan
        L, LRR, LZZ, ns = lap2d(i)
        npol = eden[i] * MI * L / (E * Bt[i]**2)
        print(f"   j={j} ({i:5d}){'W' if i in wall else ' '}: {s[j]*100:5.2f} | {phi[i]:6.1f} | {d2s/1e3:8.1f} | {L/1e3:8.1f} (RR {LRR/1e3:7.1f}, ZZ {LZZ/1e3:7.1f}, {ns} pts) | {npol/1e15:7.2f} ({100*npol/eden[i]:6.3f}) | {100*(iden[i]-eden[i])/eden[i]:7.2f} | {100*(nep[i]-eden[i])/eden[i]:7.2f} | {100*(i_den[i]-e_den[i])/e_den[i]:7.2f} | {eden[i]/1e18:5.2f}")
# whole outer-target neighbourhood: correlation between the Laplacian sign and the deposited charge sign
sel = [i for i in range(n) if Z[i] < -0.40 and R[i] > 0.97 and R[i] < 1.08 and i not in set(wall)]
Ls = np.array([lap2d(i)[0] for i in sel]); q = np.array([(iden[i] - eden[i]) / eden[i] for i in sel])
print(f"outer-target region ({len(sel)} interior nodes): corr(Lap2D phi, (n_i-n_e)/n_e) = {np.corrcoef(Ls, q)[0,1]:+.2f}; nodes with Lap>0: mean (n_i-n_e)/n_e = {100*q[Ls>0].mean():+.3f} %, Lap<0: {100*q[Ls<0].mean():+.3f} %")
