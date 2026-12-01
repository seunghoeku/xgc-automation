"""Toroidal angular momentum balance of a gyrokinetic XGC run: gyrocenter v_|| part vs ExB part.

The gyrokinetic system (gyrocenter push + polarization in the Poisson equation)
conserves

    P = int n m R v_|| b_phi dV  +  int n0 m R v_E,phi dV        (axisymmetric fields)

where the second term is the toroidal ExB momentum carried by the polarization
(n0 is the density used in the polarization operator).  With E = -(dphi00/dpsi)
grad(psi) and B_p = grad(psi) x grad(phi) one has R v_E,phi = (dphi00/dpsi)
|grad psi|^2 / B^2, so per flux surface

    P_gc(psi,t) = m n_gc(psi,t) <R v_|| B_phi/B>            (oneddiag: i_gc_density_1d * i_tor_angular_momentum_1d)
    P_E (psi,t) = m n0(psi)     (dpot00/dpsi)(psi,t) <|grad psi|^2/B^2>

Starting from a Maxwellian with no flow and no field, the volume integral of
P_gc + P_E must stay zero (up to the sign convention of psi), while each term
alone oscillates with the GAM transient.

usage:
    python tor_momentum_balance.py reduce <run_dir> <out.npz> [--mass-au 2] [--channel f|df] [--species i]
    python tor_momentum_balance.py plot   <out.npz> <out_dir>

`reduce` reads xgc.oneddiag.bp, xgc.mesh.bp, xgc.bfield.bp (optional; falls
back to B = B0 R0/R from units.m), xgc.volumes.bp (optional) and units.m, and
writes a small npz.  It is file-access dominant and safe on a login node.
`plot` needs only numpy and matplotlib.
"""
import argparse
import os
import re
import sys

import numpy as np

PROTON_MASS = 1.67262192e-27


def read_units_m(run_dir):
    """Parse units.m (Matlab-style `name = value ;` lines) into a dict of floats."""
    units = {}
    path = os.path.join(run_dir, "units.m")
    if not os.path.exists(path):
        return units
    with open(path) as fh:
        for line in fh:
            m = re.match(r"\s*([A-Za-z_0-9]+)\s*=\s*([-+0-9.EeDd]+)", line)
            if m:
                try:
                    units[m.group(1)] = float(m.group(2).replace("D", "E").replace("d", "e"))
                except ValueError:
                    pass
    return units


def node_gradpsi_sqr(r, z, cnct, psi):
    """|grad psi|^2 at mesh nodes from the linear triangle gradient, area-weighted to the nodes."""
    i0, i1, i2 = cnct[:, 0], cnct[:, 1], cnct[:, 2]
    x0, y0, x1, y1, x2, y2 = r[i0], z[i0], r[i1], z[i1], r[i2], z[i2]
    det = (x1 - x0)*(y2 - y0) - (x2 - x0)*(y1 - y0)
    area = 0.5*np.abs(det)
    ok = np.abs(det) > 1e-14
    det = np.where(ok, det, 1.0)
    p0, p1, p2 = psi[i0], psi[i1], psi[i2]
    gr = ((p1 - p0)*(y2 - y0) - (p2 - p0)*(y1 - y0))/det
    gz = ((p2 - p0)*(x1 - x0) - (p1 - p0)*(x2 - x0))/det
    g2 = np.where(ok, gr*gr + gz*gz, 0.0)
    num = np.zeros_like(psi)
    den = np.zeros_like(psi)
    for ii in (i0, i1, i2):
        np.add.at(num, ii, g2*area)
        np.add.at(den, ii, area)
    return num/np.maximum(den, 1e-300)


def read_all_steps(f, name, nt):
    """Read every step of a oneddiag variable as an array of shape (nt, n) (or (nt,) for scalars)."""
    a = np.asarray(f.read(name, step_selection=[0, nt]))
    return a.reshape(nt, -1) if a.size != nt else a.reshape(nt)


def reduce(run_dir, out, mass_au, channel, species):
    import adios2

    suffix = "_df_1d" if channel == "df" else "_1d"
    # oneddiag species prefixes are "e_", "i_", "i2", "i3", ...
    species = species + ("_" if len(species) == 1 else "")
    units = read_units_m(run_dir)
    mass = mass_au*PROTON_MASS

    with adios2.FileReader(os.path.join(run_dir, "xgc.oneddiag.bp")) as f:
        avail = f.available_variables()
        nt = int(avail["time"]["AvailableStepsCount"])
        time = read_all_steps(f, "time", nt)
        gstep = read_all_steps(f, "gstep" if "gstep" in avail else "step", nt)
        psi_mks = read_all_steps(f, "psi_mks", nt)[0]
        psi_n = read_all_steps(f, "psi", nt)[0]
        psi00 = read_all_steps(f, "psi00", nt)[0]
        pot00 = read_all_steps(f, "pot00_1d", nt)
        n_gc = read_all_steps(f, species + "gc_density" + suffix, nt)
        lphi = read_all_steps(f, species + "tor_angular_momentum" + suffix, nt)
        upar = read_all_steps(f, species + "parallel_flow" + suffix, nt)
        gps2_1d = read_all_steps(f, species + "grad_psi_sqr" + suffix, nt)
        mom_flux = read_all_steps(f, species + "radial_mom_flux" + suffix, nt)

    # Restarts rewrite steps that were already in the file: keep the last record of each gstep.
    last = {}
    for k, gs in enumerate(gstep):
        last[int(gs)] = k
    order = np.array(sorted(last.values(), key=lambda k: int(gstep[k])))
    if order.size != nt:
        print(f"restart overlap: {nt} records -> {order.size} unique gsteps")
    time, gstep, pot00, n_gc, lphi, upar, gps2_1d, mom_flux = (a[order] for a in (time, gstep, pot00, n_gc, lphi, upar, gps2_1d, mom_flux))
    nt = order.size

    # Surfaces with no sample (e.g. the magnetic axis bin) are NaN in oneddiag; drop them from the integrals.
    bad = ~np.isfinite(lphi).all(axis=0) | ~np.isfinite(n_gc).all(axis=0)
    if bad.any():
        print(f"{bad.sum()} surfaces with NaN samples excluded from the volume integrals: psi_n =", np.round(psi_n[bad], 3))

    with adios2.FileReader(os.path.join(run_dir, "xgc.mesh.bp")) as f:
        rz = f.read("rz")
        cnct = f.read("nd_connect_list")
        psi_node = f.read("psi")
        node_vol = f.read("node_vol_nearest")
    r, z = rz[:, 0], rz[:, 1]

    bfield_path = os.path.join(run_dir, "xgc.bfield.bp")
    if os.path.isdir(bfield_path) and os.path.exists(os.path.join(bfield_path, "md.idx")):
        with adios2.FileReader(bfield_path) as f:
            b = f.read("bfield")
        b = b.reshape(3, -1) if b.shape[0] == 3 else b.T
        bmag = np.sqrt(np.sum(b*b, axis=0))
        b_source = "xgc.bfield.bp"
    else:
        bmag = units["eq_axis_b"]*units["eq_axis_r"]/r
        b_source = "B0*R0/R from units.m (no xgc.bfield.bp)"

    gps2_node = node_gradpsi_sqr(r, z, cnct, psi_node)

    # Bin nodes to the nearest oneddiag flux surface (as diag_1d does for mesh
    # quantities); exclude the private region below the X-point like diag_1d.
    keep = np.ones(r.size, dtype=bool)
    if "eq_x_z" in units:
        keep &= z > units["eq_x_z"]
    if "eq_x2_z" in units:
        keep &= z < units["eq_x2_z"]
    dps = np.diff(psi_mks)
    edges = np.concatenate(([psi_mks[0] - 0.5*dps[0]], psi_mks[:-1] + 0.5*dps, [psi_mks[-1] + 0.5*dps[-1]]))
    ip = np.searchsorted(edges, psi_node) - 1
    keep &= (ip >= 0) & (ip < psi_mks.size)
    ns = psi_mks.size
    vol = np.bincount(ip[keep], weights=node_vol[keep], minlength=ns)
    geo = np.bincount(ip[keep], weights=node_vol[keep]*gps2_node[keep]/bmag[keep]**2, minlength=ns)/np.maximum(vol, 1e-300)
    inv_b2 = np.bincount(ip[keep], weights=node_vol[keep]/bmag[keep]**2, minlength=ns)/np.maximum(vol, 1e-300)
    r_avg = np.bincount(ip[keep], weights=node_vol[keep]*r[keep], minlength=ns)/np.maximum(vol, 1e-300)

    vol_path = os.path.join(run_dir, "xgc.volumes.bp")
    diag_vol = None
    if os.path.isdir(vol_path) and os.path.exists(os.path.join(vol_path, "md.idx")):
        with adios2.FileReader(vol_path) as f:
            if "diag_1d_vol" in f.available_variables():
                diag_vol = f.read("diag_1d_vol")
    if diag_vol is not None and diag_vol.size == ns:
        vol_used = diag_vol
    else:
        vol_used = vol

    # dphi00/dpsi on the psi00 grid, interpolated to the oneddiag surfaces
    dpot = np.gradient(pot00, psi00, axis=1)
    dpot_s = np.array([np.interp(psi_mks, psi00, row) for row in dpot])

    n0 = n_gc[0]
    p_gc = mass*n_gc*lphi                      # kg m^-2 s^-1  (= m n <R v_|| b_phi>)
    p_e = mass*n0[None, :]*dpot_s*geo[None, :]  # kg m^-2 s^-1  (= m n0 dphi/dpsi <|grad psi|^2/B^2>)
    geo_chk = gps2_1d[0]*inv_b2                 # cross-check of <|grad psi|^2/B^2> from the particle average

    vol_int = np.where(bad, 0.0, vol_used)
    tot_gc = np.nansum(p_gc*vol_int[None, :], axis=1)
    tot_e = np.nansum(p_e*vol_int[None, :], axis=1)

    np.savez(out,
             run_dir=run_dir, species=species, channel=channel, mass=mass, b_source=b_source,
             time=time, gstep=gstep, psi_n=psi_n, psi_mks=psi_mks, vol=vol_used, vol_mesh=vol,
             geo=geo, geo_chk=geo_chk, inv_b2=inv_b2, r_avg=r_avg, n0=n0, n_gc=n_gc,
             lphi=lphi, upar=upar, dpot_dpsi=dpot_s, pot00=pot00, psi00=psi00,
             mom_flux=mom_flux, p_gc=p_gc, p_e=p_e, tot_gc=tot_gc, tot_e=tot_e)
    print(f"wrote {out}: {nt} steps, {ns} surfaces, B from {b_source}, "
          f"volumes from {'xgc.volumes.bp' if vol_used is diag_vol else 'mesh node_vol_nearest'}")
    print(f"tot_gc(end) = {tot_gc[-1]:.4e}, tot_e(end) = {tot_e[-1]:.4e}, "
          f"(gc+E)/max|.| = {(tot_gc[-1] + tot_e[-1])/max(abs(tot_gc[-1]), abs(tot_e[-1]), 1e-300):.3f}, "
          f"(gc-E)/max|.| = {(tot_gc[-1] - tot_e[-1])/max(abs(tot_gc[-1]), abs(tot_e[-1]), 1e-300):.3f}")


def plot(npz, out_dir):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    d = np.load(npz, allow_pickle=True)
    os.makedirs(out_dir, exist_ok=True)
    t_ms = d["time"]*1e3
    psi_n = d["psi_n"]
    p_gc, p_e = d["p_gc"], d["p_e"]
    tot_gc, tot_e = d["tot_gc"], d["tot_e"]
    label = os.path.basename(str(d["run_dir"]).rstrip("/"))

    # 1. volume integrals vs time, both relative signs
    fig, ax = plt.subplots(2, 1, figsize=(7, 7), sharex=True)
    ax[0].plot(t_ms, tot_gc, label=r"$\int n m R v_\parallel b_\phi$")
    ax[0].plot(t_ms, tot_e, label=r"$\int n_0 m \phi' |\nabla\psi|^2/B^2$")
    ax[0].plot(t_ms, tot_gc + tot_e, "--", label="gc + E")
    ax[0].plot(t_ms, tot_gc - tot_e, ":", label="gc - E")
    ax[0].set_ylabel("toroidal angular momentum [kg m^2/s per sector]")
    ax[0].legend(fontsize=8)
    ax[0].set_title(label)
    scale = np.maximum(np.max(np.abs(tot_gc)), 1e-300)
    ax[1].plot(t_ms, (tot_gc + tot_e)/scale, "--", label="(gc + E)/max|gc|")
    ax[1].plot(t_ms, (tot_gc - tot_e)/scale, ":", label="(gc - E)/max|gc|")
    ax[1].set_xlabel("time [ms]")
    ax[1].set_ylabel("residual")
    ax[1].legend(fontsize=8)
    fig.savefig(os.path.join(out_dir, "tor_momentum_totals.png"), dpi=120, bbox_inches="tight")

    # 2. profiles at selected times
    nt = t_ms.size
    picks = sorted(set([0, nt//8, nt//4, nt//2, nt - 1]))
    fig, ax = plt.subplots(1, 2, figsize=(11, 4))
    for k in picks:
        ax[0].plot(psi_n, p_gc[k], label=f"t={t_ms[k]:.3f} ms")
        ax[1].plot(psi_n, p_e[k], label=f"t={t_ms[k]:.3f} ms")
    ax[0].set_title(r"$m n_{gc} \langle R v_\parallel b_\phi\rangle$")
    ax[1].set_title(r"$m n_0 \phi'(\psi) \langle|\nabla\psi|^2/B^2\rangle$")
    for a in ax:
        a.set_xlabel(r"$\psi_N$")
        a.legend(fontsize=7)
    fig.savefig(os.path.join(out_dir, "tor_momentum_profiles.png"), dpi=120, bbox_inches="tight")

    # 3. time traces at a few radii: phase relation between the two terms
    targets = [0.3, 0.6, 0.85, 0.95]
    fig, ax = plt.subplots(len(targets), 1, figsize=(7, 2.3*len(targets)), sharex=True)
    for a, pt in zip(ax, targets):
        j = int(np.argmin(np.abs(psi_n - pt)))
        a.plot(t_ms, p_gc[:, j], label="gc")
        a.plot(t_ms, p_e[:, j], label="E")
        a.plot(t_ms, p_gc[:, j] + p_e[:, j], "--", label="gc + E")
        a.plot(t_ms, p_gc[:, j] - p_e[:, j], ":", label="gc - E")
        a.set_ylabel(f"psiN={psi_n[j]:.2f}")
        a.legend(fontsize=7, ncol=4)
    ax[-1].set_xlabel("time [ms]")
    fig.savefig(os.path.join(out_dir, "tor_momentum_traces.png"), dpi=120, bbox_inches="tight")

    # 4. geometric factor cross-check
    fig, ax = plt.subplots(figsize=(6, 4))
    ax.plot(psi_n, d["geo"], label=r"mesh $\langle|\nabla\psi|^2/B^2\rangle$")
    ax.plot(psi_n, d["geo_chk"], "--", label=r"oneddiag $\langle|\nabla\psi|^2\rangle\langle 1/B^2\rangle$")
    ax.set_xlabel(r"$\psi_N$")
    ax.legend(fontsize=8)
    fig.savefig(os.path.join(out_dir, "tor_momentum_geo_check.png"), dpi=120, bbox_inches="tight")
    print("wrote", sorted(os.listdir(out_dir)))


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("reduce")
    r.add_argument("run_dir")
    r.add_argument("out")
    r.add_argument("--mass-au", type=float, default=2.0)
    r.add_argument("--channel", choices=("f", "df"), default="f")
    r.add_argument("--species", default="i")
    p = sub.add_parser("plot")
    p.add_argument("npz")
    p.add_argument("out_dir")
    a = ap.parse_args(argv)
    if a.cmd == "reduce":
        reduce(a.run_dir, a.out, a.mass_au, a.channel, a.species)
    else:
        plot(a.npz, a.out_dir)


if __name__ == "__main__":
    main(sys.argv[1:])
