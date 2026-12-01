"""Toroidal angular momentum balance from the node-resolved XGCa/XGC1 moment outputs (xgc.f2d/f3d + xgc.2d/3d).

Per mesh node k (volume V_k from xgc.mesh.bp):

    P_gc,k = m n_k u_par,k R_k B_phi,k/B_k          (total f: i_den, i_u_para from xgc.f2d.*.bp)
    P_E,k  = m n0_k R_k (E x B)_phi,k / B_k^2        (E = -grad pot0 from xgc.2d.*.bp, mesh gradient)

The gyrokinetic system conserves the volume integral of P_gc + P_E (up to the
sign convention of the field direction, so both P_gc + P_E and P_gc - P_E are
reported).  The f2d density moment i_tor_ang_mom_f0 + i_tor_ang_mom_df is read
as an independent check of P_gc.

usage:
    python tor_momentum_f2d.py reduce <run_dir> <out.npz> [--mass-au 2] [--species i] [--nbins 60] [--max-files N]
    python tor_momentum_balance.py plot <out.npz> <out_dir>      (same npz layout)
"""
import argparse
import glob
import os
import re
import sys

import numpy as np

PROTON_MASS = 1.67262192e-27


def read_units_m(run_dir):
    units = {}
    path = os.path.join(run_dir, "units.m")
    if os.path.exists(path):
        with open(path) as fh:
            for line in fh:
                mm = re.match(r"\s*([A-Za-z_0-9]+)\s*=\s*([-+0-9.EeDd]+)", line)
                if mm:
                    try:
                        units[mm.group(1)] = float(mm.group(2).replace("D", "E").replace("d", "e"))
                    except ValueError:
                        pass
    return units


def node_gradient(r, z, cnct, f):
    """(df/dR, df/dZ) at the nodes: linear triangle gradients, area-weighted to the vertices."""
    i0, i1, i2 = cnct[:, 0], cnct[:, 1], cnct[:, 2]
    x0, y0, x1, y1, x2, y2 = r[i0], z[i0], r[i1], z[i1], r[i2], z[i2]
    det = (x1 - x0)*(y2 - y0) - (x2 - x0)*(y1 - y0)
    area = 0.5*np.abs(det)
    ok = np.abs(det) > 1e-14
    det = np.where(ok, det, 1.0)
    p0, p1, p2 = f[i0], f[i1], f[i2]
    gr = np.where(ok, ((p1 - p0)*(y2 - y0) - (p2 - p0)*(y1 - y0))/det, 0.0)
    gz = np.where(ok, ((p2 - p0)*(x1 - x0) - (p1 - p0)*(x2 - x0))/det, 0.0)
    nr, nz, den = np.zeros_like(f), np.zeros_like(f), np.zeros_like(f)
    for ii in (i0, i1, i2):
        np.add.at(nr, ii, gr*area)
        np.add.at(nz, ii, gz*area)
        np.add.at(den, ii, area)
    den = np.maximum(den, 1e-300)
    return nr/den, nz/den


def step_of(path):
    return int(re.search(r"\.(\d+)\.bp$", path).group(1))


def reduce(run_dir, out, mass_au, species, nbins, max_files, psi_cut, shell_width):
    import adios2

    sp = species + ("_" if len(species) == 1 else "")
    mass = mass_au*PROTON_MASS
    units = read_units_m(run_dir)

    with adios2.FileReader(os.path.join(run_dir, "xgc.mesh.bp")) as f:
        rz = f.read("rz")
        cnct = f.read("nd_connect_list")
        psi_node = f.read("psi")
        node_vol = f.read("node_vol")
    r, z = rz[:, 0], rz[:, 1]
    with adios2.FileReader(os.path.join(run_dir, "xgc.bfield.bp")) as f:
        b = f.read("bfield")
    b = b.reshape(3, -1) if b.shape[0] == 3 else b.T
    br, bz, bphi = b[0], b[1], b[2]
    bmag = np.sqrt(br*br + bz*bz + bphi*bphi)

    psi_x = units.get("psi_x", psi_node.max())
    psi_n = psi_node/psi_x
    keep = np.ones(r.size, dtype=bool)
    if "eq_x_z" in units:
        keep &= z > units["eq_x_z"]
    if "eq_x2_z" in units:
        keep &= z < units["eq_x2_z"]

    # radial bins for the profiles
    edges = np.linspace(0.0, max(1.0, float(psi_n[keep].max())), nbins + 1)
    ib = np.clip(np.searchsorted(edges, psi_n) - 1, 0, nbins - 1)
    psi_c = 0.5*(edges[1:] + edges[:-1])
    vol_bin = np.bincount(ib[keep], weights=node_vol[keep], minlength=nbins)

    f2d = sorted(glob.glob(os.path.join(run_dir, "xgc.f2d.*.bp")) or glob.glob(os.path.join(run_dir, "xgc.f3d.*.bp")),
                 key=step_of)
    if max_files:
        f2d = f2d[:max_files]
    nt = len(f2d)
    time = np.zeros(nt)
    gstep = np.zeros(nt, dtype=int)
    p_gc = np.zeros((nt, nbins))
    p_gc_chk = np.zeros((nt, nbins))
    p_e = np.zeros((nt, nbins))
    tot_gc = np.zeros(nt)
    tot_gc_chk = np.zeros(nt)
    tot_e = np.zeros(nt)
    n_prof = np.zeros((nt, nbins))
    u_prof = np.zeros((nt, nbins))
    n0 = None
    ngeo = r*bphi/bmag  # R b_phi

    # Inner region psi_n < psi_cut and the shell around psi_cut used for the surface flux:
    # Gamma(psi_cut) = V'<Pi . grad psi> = sum_{shell} (Pi . grad psi)_k V_k / dpsi_shell  (dpsi in T m^2)
    inner = keep & (psi_n < psi_cut)
    shell = keep & (np.abs(psi_n - psi_cut) < 0.5*shell_width)
    dpsi_shell = shell_width*psi_x
    flux_names = ("rad_mom_flux_ExB", "rad_mom_flux_mag", "rad_mom_flux_3db")
    p_gc_in = np.zeros(nt)
    p_e_in = np.zeros(nt)
    n_in = np.zeros(nt)
    flux_in = np.zeros((nt, len(flux_names)))      # momentum flux through psi_cut by drift type
    pflux_in = np.zeros(nt)                        # particle flux through psi_cut (ExB + mag + 3db), per second

    for k, path in enumerate(f2d):
        with adios2.FileReader(path) as f:
            v = f.available_variables()
            time[k] = float(np.asarray(f.read("time")).ravel()[0])
            gstep[k] = int(np.asarray(f.read("gstep")).ravel()[0])
            den = np.asarray(f.read(sp + "den")).ravel()
            upar = np.asarray(f.read(sp + "u_para")).ravel()
            lmom = None
            if sp + "tor_ang_mom_f0" in v:
                lmom = np.asarray(f.read(sp + "tor_ang_mom_f0")).ravel() + np.asarray(f.read(sp + "tor_ang_mom_df")).ravel()
            for j, name in enumerate(flux_names):
                if sp + name + "_f0" in v:
                    pi = np.asarray(f.read(sp + name + "_f0")).ravel() + np.asarray(f.read(sp + name + "_df")).ravel()
                    flux_in[k, j] = np.sum((pi*node_vol)[shell])/dpsi_shell
            for name in ("radial_flux_ExB", "radial_flux_mag", "radial_flux_3db"):
                if sp + name + "_f0" in v:
                    # particle-averaged drift -> multiply by density for the flux density
                    gam = (np.asarray(f.read(sp + name + "_f0")).ravel() + np.asarray(f.read(sp + name + "_df")).ravel())*den
                    pflux_in[k] += np.sum((gam*node_vol)[shell])/dpsi_shell
        if n0 is None:
            n0 = den.copy()
        p2d = os.path.join(run_dir, f"xgc.2d.{gstep[k]:05d}.bp")
        if not os.path.isdir(p2d):
            p2d = os.path.join(run_dir, f"xgc.3d.{gstep[k]:05d}.bp")
        with adios2.FileReader(p2d) as f:
            pot0 = np.asarray(f.read("pot0")).ravel()
        er, ez = node_gradient(r, z, cnct, pot0)
        er, ez = -er, -ez
        # (E x B)_phi in right-handed (R, phi, Z): E_Z B_R - E_R B_Z
        vexb_phi = (ez*br - er*bz)/bmag**2

        pg = mass*den*upar*ngeo        # kg m^-1 s^-1 per node (angular momentum density)
        pe = mass*n0*r*vexb_phi
        tot_gc[k] = np.sum((pg*node_vol)[keep])
        tot_e[k] = np.sum((pe*node_vol)[keep])
        p_gc_in[k] = np.sum((pg*node_vol)[inner])
        p_e_in[k] = np.sum((pe*node_vol)[inner])
        n_in[k] = np.sum((den*node_vol)[inner])
        p_gc[k] = np.bincount(ib[keep], weights=(pg*node_vol)[keep], minlength=nbins)/np.maximum(vol_bin, 1e-300)
        p_e[k] = np.bincount(ib[keep], weights=(pe*node_vol)[keep], minlength=nbins)/np.maximum(vol_bin, 1e-300)
        n_prof[k] = np.bincount(ib[keep], weights=(den*node_vol)[keep], minlength=nbins)/np.maximum(vol_bin, 1e-300)
        u_prof[k] = np.bincount(ib[keep], weights=(upar*node_vol)[keep], minlength=nbins)/np.maximum(vol_bin, 1e-300)
        if lmom is not None:
            tot_gc_chk[k] = np.sum((lmom*node_vol)[keep])
            p_gc_chk[k] = np.bincount(ib[keep], weights=(lmom*node_vol)[keep], minlength=nbins)/np.maximum(vol_bin, 1e-300)

    np.savez(out, run_dir=run_dir, species=species, mass=mass, source="f2d+2d node moments",
             time=time, gstep=gstep, psi_n=psi_c, vol=vol_bin, n0_prof=n_prof[0], n_prof=n_prof, u_prof=u_prof,
             p_gc=p_gc, p_e=p_e, p_gc_chk=p_gc_chk, tot_gc=tot_gc, tot_e=tot_e, tot_gc_chk=tot_gc_chk,
             geo=np.zeros(nbins), geo_chk=np.zeros(nbins),
             psi_cut=psi_cut, shell_width=shell_width, p_gc_in=p_gc_in, p_e_in=p_e_in, n_in=n_in,
             flux_names=np.array(flux_names), flux_in=flux_in, pflux_in=pflux_in)
    print(f"wrote {out}: {nt} f2d steps, {nbins} bins, nodes kept {keep.sum()}/{keep.size}, "
          f"inner nodes {inner.sum()}, shell nodes {shell.sum()} at psi_n={psi_cut}+-{shell_width/2}")
    for k in sorted(set([0, 1, 2, nt//4, nt//2, nt - 1])):
        print(f"  g={gstep[k]:6d} t={time[k]*1e3:8.4f} ms  gc={tot_gc[k]: .4e} (f2d mom {tot_gc_chk[k]: .4e})  E={tot_e[k]: .4e}  "
              f"gc+E={tot_gc[k] + tot_e[k]: .4e}  gc-E={tot_gc[k] - tot_e[k]: .4e}")


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    rr = sub.add_parser("reduce")
    rr.add_argument("run_dir")
    rr.add_argument("out")
    rr.add_argument("--mass-au", type=float, default=2.0)
    rr.add_argument("--species", default="i")
    rr.add_argument("--nbins", type=int, default=60)
    rr.add_argument("--max-files", type=int, default=0)
    rr.add_argument("--psi-cut", type=float, default=0.8, help="inner-region boundary psi_N for the surface-flux balance")
    rr.add_argument("--shell-width", type=float, default=0.04, help="psi_N width of the shell used to evaluate the flux at psi_cut")
    a = ap.parse_args(argv)
    reduce(a.run_dir, a.out, a.mass_au, a.species, a.nbins, a.max_files, a.psi_cut, a.shell_width)


if __name__ == "__main__":
    main(sys.argv[1:])
