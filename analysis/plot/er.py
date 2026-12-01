"""Radial electric field at the outboard midplane from ``basic`` reductions, one or more runs.

Per run figure: E_r(psi_N, t) = -d pot0 / dR along the outboard midplane (pot0 is the n = 0
flux-surface-averaged potential of xgc.3d), its zonal part (E_r minus a +-1 cm radial running mean)
and band traces. Combined figure: window-mean E_r from pot00 (oneddiag), the ion diamagnetic term,
and the ExB shearing rate (R B_p)^2 / B |d^2 <phi> / d psi^2|.
"""
from __future__ import annotations

import numpy as np

from analysis.lib import style
from analysis.lib.basicdata import Basic, default_window, smooth, table

BANDS = ((0.85, 0.92), (0.92, 0.98), (0.98, 1.0), (1.0, 1.03))
POINTS = (0.85, 0.9, 0.95, 0.97, 0.99, 1.0, 1.02)


def er_map(b: Basic):
    """(gstep, psi_N, R, Er [V/m], zonal Er [V/m]) on the outboard-midplane chord."""
    d = b.d
    R, pn = d["omp_r"], d["omp_psin"]
    o = np.argsort(R)
    R, pn, pot = R[o], pn[o], d["t3_pot0_omp"][:, o]
    keep = np.concatenate(([True], np.diff(R) > 1e-6))
    R, pn, pot = R[keep], pn[keep], pot[:, keep]
    er = -np.gradient(pot, R, axis=1)
    half = max(1, int(round(0.01 / np.median(np.diff(R)))))
    k = np.ones(2 * half + 1) / (2 * half + 1)
    zf = er - np.array([np.convolve(e, k, mode="same") for e in er])
    zf[:, :half] = np.nan; zf[:, -half:] = np.nan
    return d["t3_gstep"], pn, R, er, zf


def shear(b: Basic, window):
    d = b.d
    psi00 = d["od_psi00"]; psim = psi00 * b.psix
    ph = smooth(d["od_pot00_1d"][b.wmask(window)].mean(0))
    d2 = np.gradient(smooth(np.gradient(ph, psim)), psim)
    rbp = np.interp(psi00, d["omp_psin"], d["omp_r"] * d["omp_bp"])
    return psi00, rbp ** 2 / np.interp(psi00, d["omp_psin"], d["omp_b"]) * np.abs(d2)


def make(runs: list[Basic], prefix: str, window=None) -> dict:
    plt = style.apply(10)
    INK, INK2 = style.INK, style.INK2
    for r in runs:
        if "omp_bp" not in r.d or not r.has3d:
            raise ValueError(f"{r.rid}: the er recipe needs a basic reduction with xgc.3d and xgc.bfield data")
    window = tuple(window) if window else default_window(runs)
    col = {r.rid: style.RUNS[i % len(style.RUNS)] for i, r in enumerate(runs)}
    num: dict = {"runs": [r.rid for r in runs], "window": list(window), "per_run": {}}
    figures = []

    def save(fig, name):
        p = f"{prefix}_{name}.png"; fig.savefig(p); plt.close(fig); figures.append(p)

    for r in runs:
        g3, pn, R, er, zf = er_map(r)
        tms = r.ms(g3)
        view = (pn >= 0.8) & (pn <= min(1.06, pn.max()))
        fig, axs = plt.subplots(1, 3, figsize=(17, 5), layout="constrained")
        for ax, val, ttl in ((axs[0], er, r"$E_r$ = $-\partial\Phi_0/\partial R$ [kV/m]"), (axs[1], zf, r"zonal part ($E_r$ minus $\pm$1 cm mean) [kV/m]")):
            v = float(np.nanpercentile(np.abs(val[:, view]), 99)) / 1e3 or 1.0
            im = ax.pcolormesh(pn, tms, val / 1e3, cmap=style.DIV_CMAP, vmin=-v, vmax=v, shading="auto")
            fig.colorbar(im, ax=ax); ax.set_title(ttl, color=INK); ax.axvline(1, color=INK2, lw=0.6)
            ax.set_xlim(0.8, min(1.06, pn.max())); ax.set_xlabel(r"$\psi_N$"); ax.set_ylabel("time [ms]"); ax.grid(False)
        n = num["per_run"][r.rid] = {"label": r.label, "bands": {}}
        w3 = r.wmask(window, g3)
        for (lo, hi), c in zip(BANDS, style.CAT):
            s = (pn >= lo) & (pn < hi)
            if s.sum() < 2:
                continue
            with np.errstate(all="ignore"), __import__("warnings").catch_warnings():
                __import__("warnings").simplefilter("ignore")   # a band at the chord end has no zonal part
                zrms, mean = np.sqrt(np.nanmean(zf[:, s] ** 2, 1)) / 1e3, np.nanmean(er[:, s], 1) / 1e3
            axs[2].plot(tms, mean, color=c, label=rf"mean $E_r$ {lo}-{hi}"); axs[2].plot(tms, zrms, color=c, ls="--", lw=1.0)
            n["bands"][f"{lo}-{hi}"] = {"Er_mean_first": round(float(mean[0]), 3), "Er_mean_last": round(float(mean[-1]), 3),
                                        "Er_mean_window": round(float(np.nanmean(mean[w3])), 3) if w3.any() else None,
                                        "zonal_rms_window": round(float(np.nanmean(zrms[w3])), 3) if (w3.any() and np.isfinite(zrms[w3]).any()) else None}
        axs[2].axvspan(*r.ms(np.array(window)), color=INK2, alpha=0.06, lw=0); axs[2].axhline(0, color=INK2, lw=0.8)
        axs[2].set_xlabel("time [ms]"); axs[2].set_ylabel("kV/m")
        if axs[2].get_legend_handles_labels()[0]:
            axs[2].legend(fontsize=8)
        axs[2].set_title(r"band-mean $E_r$ (solid), zonal rms (dashed)", color=INK)
        fig.suptitle(f"{r.label}: outboard-midplane radial electric field (n = 0)", color=INK)
        save(fig, f"map_{r.rid}")

    fig, axs = plt.subplots(1, 3, figsize=(17, 4.6), layout="constrained")
    for r in runs:
        n = num["per_run"][r.rid]
        psi00, er, method = r.er(window)
        axs[0].plot(psi00, er / 1e3, color=col[r.rid], label=r.label)
        ion = next((s for s in r.species if s != "e"), None)
        dia = r.er_dia(window, ion) if ion else None
        if dia is not None:
            axs[0].plot(dia[0], dia[1] / 1e3, color=col[r.rid], ls=":", lw=1.3)
            n["Er_dia_kV_m"] = {f"psi{p}": round(float(np.interp(p, dia[0], dia[1])) / 1e3, 3) for p in POINTS if p <= dia[0].max()}
        ps, we = shear(r, window)
        axs[1].plot(ps, we / 1e3, color=col[r.rid], label=r.label)
        k0, k1 = r.index(r.gstep[0]), r.index(window[1])
        for k, ls in ((k0, ":"), (k1, "-")):
            e1 = r.er((r.gstep[k], r.gstep[k]))
            axs[2].plot(e1[0], e1[1] / 1e3, color=col[r.rid], ls=ls, label=f"{r.label}: step {r.gstep[k]}")
        n["Er_kV_m"] = {f"psi{p}": round(float(np.interp(p, psi00, er)) / 1e3, 3) for p in POINTS if p <= psi00.max()}
        n["shear_1e3_per_s"] = {f"psi{p}": round(float(np.interp(p, ps, we)) / 1e3, 2) for p in POINTS if p <= ps.max()}
        m = (psi00 > 0.9) & (psi00 < 1.0)
        n["Er_well_min_0.9-1.0"] = [round(float(er[m].min()) / 1e3, 3), round(float(psi00[m][er[m].argmin()]), 4)]
        n["shear_max_0.9-1.0"] = [round(float(we[m].max()) / 1e3, 2), round(float(ps[m][we[m].argmax()]), 4)]
    axs[0].set_title(rf"$E_r$ from pot00 (dotted: $\nabla p_i/(e n_i)$), mean {window[0]}-{window[1]} [kV/m]", color=INK)
    axs[1].set_title(rf"ExB shearing rate, mean {window[0]}-{window[1]} [10$^3$ s$^{{-1}}$]", color=INK)
    axs[2].set_title(r"$E_r$ from pot00: first record (dotted) and window end [kV/m]", color=INK)
    for ax in axs:
        ax.set_xlabel(r"$\psi_N$"); ax.set_xlim(0.8, 1.06); ax.axvline(1.0, color=INK2, lw=0.8, ls="--"); style.fit_y(ax, 0.8, 1.06)
    axs[0].axhline(0, color=INK2, lw=0.8); axs[2].axhline(0, color=INK2, lw=0.8)
    axs[0].legend(fontsize=8.5); axs[2].legend(fontsize=8)
    save(fig, "profile")

    num["figures"] = figures
    out = [f"er {' '.join(num['runs'])}: outboard midplane, window gstep {window[0]}-{window[1]} (kV/m; shear in 1e3/s)"]
    pts = [p for p in POINTS]
    rows = []
    for rid in num["runs"]:
        n = num["per_run"][rid]
        rows.append([f"Er {rid}"] + [n["Er_kV_m"].get(f"psi{p}", "-") for p in pts])
        if "Er_dia_kV_m" in n:
            rows.append([f"dia {rid}"] + [n["Er_dia_kV_m"].get(f"psi{p}", "-") for p in pts])
        rows.append([f"shear {rid}"] + [n["shear_1e3_per_s"].get(f"psi{p}", "-") for p in pts])
    out += table(["psi_N"] + [str(p) for p in pts], rows, fmt="{:>13}")
    for rid in num["runs"]:
        n = num["per_run"][rid]
        out.append(f"{rid}: Er well {n['Er_well_min_0.9-1.0'][0]} kV/m at psi_N {n['Er_well_min_0.9-1.0'][1]}; max shear "
                   f"{n['shear_max_0.9-1.0'][0]}e3/s at {n['shear_max_0.9-1.0'][1]}")
        for k, v in n["bands"].items():
            out.append(f"  band {k}: mean Er {v['Er_mean_first']} -> {v['Er_mean_last']} (window {v['Er_mean_window']}), zonal rms {v['zonal_rms_window']}")
    num["digest"] = out
    return num
