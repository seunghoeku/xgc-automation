"""Wall heat load of one run from its ``heatload`` reduction (xgc.heatdiag2.bp).

q_surf = deposited power / wall area (2 pi R ds); q_par = q_surf / cos(strike_angle), shown only
where cos(strike_angle) > 5e-3 (faces nearly parallel to B give a meaningless q_par). The distance
from the separatrix is mapped to the outer midplane with R(psi_N) of xgc.bfieldm.bp. Eich fits
(q0, S, lambda_q, shift, background) are made per strike point over -10..40 mm; the Eich 2013
regression #14, lambda_q = 0.63 B_pol^-1.19 mm, is printed for scale.
"""
from __future__ import annotations

import math

import numpy as np

from analysis.lib import style

NAMES = {"e": "e", "i": "main ion", "i2": "impurity", "i3": "impurity 2"}
_erfc = np.vectorize(math.erfc)


def eich(x, q0, s, lq, x0, qb):
    return 0.5 * q0 * np.exp(np.minimum((0.5 * s / lq) ** 2 - (x - x0) / lq, 700.0)) * _erfc(0.5 * s / lq - (x - x0) / s) + qb


def fit_eich(x, y):
    """Levenberg-Marquardt fit of the Eich function; None when it does not converge to something sane."""
    m = np.isfinite(x) & np.isfinite(y)
    x, y = x[m], y[m]
    if len(x) < 8 or y.max() <= 0:
        return None
    lo = np.array([0.0, 0.05, 0.1, -10.0, 0.0]); hi = np.array([np.inf, 30.0, 50.0, 10.0, np.inf])
    p = np.array([y.max(), 1.0, 2.0, 0.0, 0.0]); lam = 1e-2
    cost = lambda q: float(((eich(x, *q) - y) ** 2).sum())
    c = cost(p)
    for _ in range(200):
        r = eich(x, *p) - y
        J = np.empty((len(x), 5))
        for k in range(5):
            h = 1e-6 * max(abs(p[k]), 1e-3)
            q = p.copy(); q[k] += h
            J[:, k] = (eich(x, *q) - eich(x, *p)) / h
        A = J.T @ J
        try:
            step = np.linalg.solve(A + lam * np.diag(np.diag(A) + 1e-12), -J.T @ r)
        except np.linalg.LinAlgError:
            return None
        q = np.clip(p + step, lo, hi)
        cq = cost(q)
        if np.isfinite(cq) and cq < c:
            done = (c - cq) < 1e-10 * c
            p, c, lam = q, cq, lam * 0.3
            if done:
                break
        else:
            lam *= 5.0
            if lam > 1e12:
                break
    return p if np.all(np.isfinite(p)) else None


def make(rid: str, label: str, path: str, prefix: str, window=None) -> dict:
    plt = style.apply(10)
    from matplotlib.collections import LineCollection
    INK, INK2 = style.INK, style.INK2
    z = np.load(path)
    sp = [str(s) for s in z["species"]]
    g, t = z["gstep"], z["time"] * 1e3
    bg, bt = z["block_gstep"], z["block_time"] * 1e3
    if window is None:
        window = (int(round(g[-1] - 0.3 * (g[-1] - g[0]))), int(g[-1]))
    window = tuple(window)
    wb = (bg[:, 0] >= window[0]) & (bg[:, 1] <= window[1])
    if not wb.any():
        raise ValueError(f"{rid}: no {int(z['block'])}-record block inside the window {window}")
    r, Z, ds, sa = z["r"], z["z"], z["ds"], z["strike_angle"]
    psin = z["psi"] / float(z["psix"])
    A = 2 * np.pi * r * ds
    nseg = len(r); ii = np.arange(nseg)
    Pb = {p: z[f"{p}_Pseg"][wb].mean(0) for p in sp}
    P = sum(Pb.values())
    num: dict = {"run": rid, "window": list(window), "blocks_in_window": int(wb.sum()), "species": sp,
                 "wall_power_MW": {p: round(float(Pb[p].sum()) / 1e6, 4) for p in sp}}
    num["wall_power_MW"]["total"] = round(float(P.sum()) / 1e6, 4)
    have_mid = "mid_r" in z
    if have_mid:
        rsep = float(np.interp(1.0, z["mid_psin"], z["mid_r"]))
        bpsep = float(np.interp(1.0, z["mid_psin"], z["mid_dpdr"])) / rsep
        dmid = (np.interp(psin, z["mid_psin"], z["mid_r"]) - rsep) * 1e3
        num["Bpol_sep_outer_midplane_T"] = round(abs(bpsep), 4)
        num["eich14_lambda_q_mm"] = round(0.63 * abs(bpsep) ** -1.19, 3)
    else:
        dmid = (psin - 1.0) * 1e3   # no midplane map: use psi_N offset (x 1e3) instead of mm
    # strike points: where the wall crosses the separatrix
    cross = np.where(np.diff(np.sign(psin - 1.0)) != 0)[0]
    za = float(z["eq_axis_z"])
    halves = {"lower": [c for c in cross if Z[c] < za], "upper": [c for c in cross if Z[c] >= za]}
    strikes = []
    for half, cs in halves.items():
        cs = sorted(cs, key=lambda c: r[c])
        for j, c in enumerate(cs):
            side = "inner" if (len(cs) > 1 and j == 0) else ("outer" if (len(cs) > 1 and j == len(cs) - 1) else f"#{j}")
            leg = ii[(np.abs(ii - c) <= 400) & (dmid > -15) & (dmid < 60) & ((Z < za) == (Z[c] < za))]
            keep = [c]                                   # contiguous stretch of the wall around the crossing
            for step in (1, -1):
                k = c + step
                s = set(leg.tolist())
                while k in s:
                    keep.append(k); k += step
            leg = np.array(sorted(keep))
            if len(leg) >= 8:
                strikes.append((f"{half} {side}", int(c), leg))
    figures = []
    npan = 2 + min(len(strikes), 4)
    fig, axs = plt.subplots(2, (npan + 1) // 2, figsize=(6.2 * ((npan + 1) // 2), 9.4), layout="constrained", squeeze=False)
    axs = axs.ravel()
    k = max(1, min(5, len(t) // 10))
    sm = lambda y: np.convolve(y, np.ones(k) / k, mode="valid")
    for p, c in zip(sp, style.CAT):
        axs[0].plot(sm(t), sm(z[f"{p}_P"]) / 1e6, color=c, label=NAMES.get(p, p))
    axs[0].plot(sm(t), sm(sum(z[f"{p}_P"] for p in sp)) / 1e6, color=INK, lw=2, label="total")
    axs[0].axvspan(np.interp(window[0], g, t), np.interp(window[1], g, t), color=INK2, alpha=0.06, lw=0)
    axs[0].set_xlabel("time [ms]"); axs[0].set_ylabel("power to the wall [MW]"); axs[0].legend(fontsize=8)
    axs[0].set_title(f"wall power by species ({k}-record running mean)", color=INK)
    qs = P / A
    pts = np.c_[r, Z]
    lc = LineCollection(np.stack([pts[:-1], pts[1:]], 1), cmap="inferno", lw=4)
    lc.set_array(qs[:-1] / 1e6); lc.set_clim(0, float(np.percentile(qs, 99.5)) / 1e6 or 1.0)
    axs[1].add_collection(lc); axs[1].plot(r, Z, color=INK2, lw=0.3)
    for name, c, _ in strikes:
        axs[1].plot(r[c], Z[c], "+", color="#1baf7a", ms=11)
    axs[1].set_aspect("equal"); axs[1].autoscale(); axs[1].grid(False)
    fig.colorbar(lc, ax=axs[1], shrink=0.7, label=r"q$_{surf}$ [MW/m$^2$]")
    axs[1].set_xlabel("R [m]"); axs[1].set_ylabel("Z [m]"); axs[1].set_title(f"wall, mean {window[0]}-{window[1]}", color=INK)
    num["strikes"] = {}
    for ax, (name, c, leg) in zip(axs[2:], strikes[:4]):
        good = leg[np.cos(sa[leg]) > 5e-3]
        x = dmid[good]; o = np.argsort(x)
        qpar = P[good] / A[good] / np.cos(sa[good]) / 1e6
        ax.plot(x[o], qpar[o], ".", ms=3, color=INK, label="all species")
        for p, cc in zip(sp, style.CAT):
            ax.plot(x[o], (Pb[p][good] / A[good] / np.cos(sa[good]) / 1e6)[o], color=cc, lw=1.0, label=NAMES.get(p, p))
        fm = (x > -10) & (x < 40)
        f_ = fit_eich(x[fm], qpar[fm]) if have_mid else None
        if f_ is not None:
            xx = np.linspace(-10, 40, 400)
            ax.plot(xx, eich(xx, *f_), "--", color="#e34948", lw=1.2, label=rf"Eich: $\lambda_q$ {f_[2]:.2f} mm, S {f_[1]:.2f} mm")
        ax.axvline(0, color=INK2, lw=0.6); ax.set_xlim(-12, 45)
        ax.set_xlabel("distance from the separatrix at the outer midplane [mm]" if have_mid else r"($\psi_N$ - 1) x 1000")
        ax.set_ylabel(r"q$_\parallel$ [MW/m$^2$]"); ax.set_title(f"{name} strike (R {r[c]:.3f}, Z {Z[c]:.3f})", color=INK); ax.legend(fontsize=8)
        q = P[leg] / A[leg]
        num["strikes"][name] = {
            "R": round(float(r[c]), 4), "Z": round(float(Z[c]), 4), "power_MW": round(float(P[leg].sum()) / 1e6, 4),
            "peak_q_surf_MW_m2": round(float(q.max()) / 1e6, 4), "peak_at_mm": round(float(dmid[leg][np.argmax(q)]), 2),
            "peak_q_par_MW_m2": round(float(qpar.max()), 3) if len(qpar) else None,
            "eich": None if f_ is None else {"lambda_q_mm": round(float(f_[2]), 3), "S_mm": round(float(f_[1]), 3),
                                             "q0_MW_m2": round(float(f_[0]), 3), "shift_mm": round(float(f_[3]), 2)}}
    for ax in axs[2 + min(len(strikes), 4):]:
        ax.set_visible(False)
    fig.suptitle(f"{label}: wall heat load (heatdiag2), mean gstep {window[0]}-{window[1]}", color=INK)
    path_ = f"{prefix}.png"; fig.savefig(path_); plt.close(fig); figures.append(path_)
    num["figures"] = figures
    out = [f"{rid} heatload: window gstep {window[0]}-{window[1]} ({num['blocks_in_window']} blocks); wall power "
           + ", ".join(f"{k} {v} MW" for k, v in num["wall_power_MW"].items())]
    if have_mid:
        out.append(f"B_pol at the outer-midplane separatrix {num['Bpol_sep_outer_midplane_T']} T; Eich #14 lambda_q {num['eich14_lambda_q_mm']} mm")
    for name, s in num["strikes"].items():
        e = s["eich"]
        out.append(f"  {name} (R {s['R']}, Z {s['Z']}): {s['power_MW']} MW, peak q_surf {s['peak_q_surf_MW_m2']} MW/m2 at {s['peak_at_mm']} mm, "
                   f"peak q_par {s['peak_q_par_MW_m2']} MW/m2, " + (f"Eich lambda_q {e['lambda_q_mm']} mm, S {e['S_mm']} mm" if e else "no Eich fit"))
    if not num["strikes"]:
        out.append("  no strike point found (the wall does not cross psi_N = 1 in the segment list)")
    num["digest"] = out
    return num
