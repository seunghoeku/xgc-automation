"""First-look figures and numbers of one run from its ``basic`` reduction.

Figures: 1 profiles, 2 potential and E_r, 3 turbulence, 4 flows through flux
surfaces, 5 n != 0 potential snapshot. Definitions: analysis/lib/basicdata.py.
"""
from __future__ import annotations

import numpy as np

from analysis.lib import style
from analysis.lib.basicdata import PSI_POINTS, Basic, default_window, table

NAMES = {"e": "e", "i": "main ion", "i2": "impurity", "i3": "impurity 2"}


def make(b: Basic, prefix: str, window=None) -> dict:
    plt = style.apply(9)
    INK, INK2, SEQ, CAT = style.INK, style.INK2, style.SEQ, style.CAT
    window = tuple(window) if window else default_window([b])
    w = b.wmask(window)
    g, psi = b.gstep, b.psi
    pick = sorted({b.index(x) for x in np.linspace(g[0], g[-1], 5)})
    title = f"{b.label}  "
    figures: list[str] = []
    num: dict = {"run": b.rid, "gstep": [int(g[0]), int(g[-1])], "time_ms": [float(b.time[0] * 1e3), float(b.time[-1] * 1e3)],
                 "records_1d": int(len(g)), "window": list(window), "species": b.species}

    def save(fig, name):
        path = f"{prefix}_{name}.png"
        fig.savefig(path)
        plt.close(fig)
        figures.append(path)

    # ---- 1. profiles ---------------------------------------------------------
    ions = [s for s in b.species if s != "e"]
    el = "e" if "e" in b.species else None
    panels = []
    if el:
        panels += [(b.n(el) / 1e19, r"$n_e$ [$10^{19}$ m$^{-3}$]", "ne"), (b.T(el), r"$T_e$ [eV]", "Te")]
    panels += [(b.T(ions[0]), r"$T_i$ [eV]", "Ti")] if ions else []
    if not el and ions:
        panels.insert(0, (b.n(ions[0]) / 1e19, r"$n_i$ [$10^{19}$ m$^{-3}$]", "ni"))
    fig, axs = plt.subplots(1, len(panels) + 1, figsize=(4.3 * (len(panels) + 1), 3.8))
    for ax, (y, yl, _) in zip(axs, panels):
        for c, k in zip(SEQ[-len(pick):], pick):
            ax.plot(psi, y[k], color=c, label=f"step {g[k]}")
        ax.set_ylabel(yl); ax.set_xlabel(r"$\psi_N$"); style.sep(ax)
    axs[0].legend(loc="lower left", fontsize=8)
    for c, (y, _, nm) in zip(CAT, panels):
        axs[-1].plot(psi, 100 * (y[-1] - y[0]) / np.where(y[0] == 0, np.nan, y[0]), color=c, label=nm)
    axs[-1].axhline(0, color=INK2, lw=0.8); style.sep(axs[-1]); axs[-1].legend(fontsize=8)
    axs[-1].set_ylabel(f"change step {g[0]} -> {g[-1]} [%]"); axs[-1].set_xlabel(r"$\psi_N$")
    fig.suptitle(f"{title}profiles (df moments)", color=INK)
    save(fig, "1_profiles")
    num["profiles"] = {nm: {f"psi{p}": [round(b.at(y, p, 0), 4), round(b.at(y, p), 4)] for p in PSI_POINTS}
                       for y, _, nm in panels}

    # ---- 2. potential and E_r ------------------------------------------------
    er = b.er(window)
    if er is not None:
        psi00, ermean, method = er
        fig, axs = plt.subplots(1, 3, figsize=(13, 3.8))
        p00 = b.d["od_pot00_1d"]
        for c, k in zip(SEQ[-len(pick):], pick):
            axs[0].plot(psi00, p00[k], color=c, label=f"step {g[k]}")
            e1 = b.er((g[k], g[k]))
            axs[1].plot(psi00, e1[1] / 1e3, color=c)
        axs[0].set_ylabel(r"$\langle\phi\rangle$ (pot00) [V]"); axs[0].legend(fontsize=8)
        axs[1].plot(psi00, ermean / 1e3, color=INK, lw=2.2, ls="--", label=f"mean {window[0]}-{window[1]}")
        dia = b.er_dia(window, ions[0]) if ions else None
        if dia is not None:
            axs[1].plot(dia[0], dia[1] / 1e3, color=CAT[1], ls=":", label=r"$\nabla p_i/(e n_i)$, mean")
        axs[1].set_ylabel(r"$E_r$ outboard midplane [kV/m]"); axs[1].axhline(0, color=INK2, lw=0.8); axs[1].legend(fontsize=8)
        em = (psi00 > 0.8) & (psi00 < min(1.08, psi00.max()))
        if em.any():
            lo, hi = np.nanpercentile(np.concatenate([b.er((g[k], g[k]))[1][em] for k in pick]) / 1e3, [1, 99])
            axs[1].set_xlim(0.8, min(1.08, psi00.max())); axs[1].set_ylim(lo - 0.1 * (hi - lo), hi + 0.1 * (hi - lo))
        if "t3_shpot" in b.d:
            g3, sh = b.d["t3_gstep"], b.d["t3_shpot"]
            axs[2].plot(g3, sh.mean(axis=1), color=CAT[0], label="wall mean")
            axs[2].fill_between(g3, sh.min(axis=1), sh.max(axis=1), color=CAT[0], alpha=0.18, lw=0, label="min-max")
            axs[2].set_ylabel("sheath potential [V]"); axs[2].set_xlabel("gstep"); axs[2].legend(fontsize=8)
            num["sheath_potential_V"] = {"first_mean": float(sh[0].mean()), "last_mean": float(sh[-1].mean())}
        else:
            axs[2].set_visible(False)
        for ax in axs[:2]:
            ax.set_xlabel(r"$\psi_N$"); style.sep(ax)
        fig.suptitle(f"{title}potential", color=INK)
        save(fig, "2_potential")
        num["Er_kV_m"] = {"method": method, "window": list(window),
                          "pot00": {f"psi{p}": round(float(np.interp(p, psi00, ermean)) / 1e3, 3) for p in PSI_POINTS if p >= 0.85}}
        if dia is not None:
            num["Er_kV_m"]["dia"] = {f"psi{p}": round(float(np.interp(p, dia[0], dia[1])) / 1e3, 3) for p in PSI_POINTS if p >= 0.85}
        m = (psi00 > 0.9) & (psi00 < 1.0)
        if m.any():
            num["Er_kV_m"]["well_min_0.9-1.0"] = [round(float(ermean[m].min()) / 1e3, 3), round(float(psi00[m][ermean[m].argmin()]), 4)]

    # ---- 3. turbulence -------------------------------------------------------
    if b.has3d and b.d["t3_dphi_rms_bin"].max() > 0:
        g3, bp, amp = b.amp_map()
        fig, axs = plt.subplots(1, 3, figsize=(13, 3.8))
        im = axs[0].pcolormesh(g3, bp, amp.T, cmap=style.SEQ_CMAP, shading="nearest", vmin=0, vmax=np.nanpercentile(amp, 99.5))
        axs[0].set_ylim(0.3, bp.max()); axs[0].axhline(1.0, color=INK2, lw=0.8, ls=":"); axs[0].grid(False)
        axs[0].set_xlabel("gstep"); axs[0].set_ylabel(r"$\psi_N$")
        fig.colorbar(im, ax=axs[0], label=r"$e\,\delta\phi_{rms}/T_e$ [%]  (n$\neq$0)")
        num["amplitude_pct"] = {}
        for c, pc in zip(CAT, (0.85, 0.95, 1.02)):
            if pc > bp.max():
                continue
            j = int(np.argmin(abs(bp - pc)))
            axs[1].plot(g3, amp[:, j], color=c, label=rf"$\psi_N$={bp[j]:.2f}")
            above = np.where(amp[:, j] > 1.0)[0]
            num["amplitude_pct"][f"psi{pc}"] = {"last": round(float(amp[-1, j]), 3), "max": round(float(amp[:, j].max()), 3),
                                                "max_at_gstep": int(g3[amp[:, j].argmax()]),
                                                "window_mean": round(float(amp[b.wmask(window, g3), j].mean()), 3) if b.wmask(window, g3).any() else None,
                                                "first_step_above_1pct": int(g3[above[0]]) if len(above) else None}
        axs[1].set_yscale("log"); axs[1].set_xlabel("gstep"); axs[1].set_ylabel(r"$e\,\delta\phi_{rms}/T_e$ [%]"); axs[1].legend(fontsize=8)
        axs[1].axvspan(*window, color=INK2, alpha=0.06, lw=0)
        num["growth"], num["dominant_n"] = {}, {}
        for bi, (c0, ls) in enumerate(zip(b.bands, ("-", "--", ":"))):
            sp = b.band_spectrum(bi, window)
            if sp is not None:
                axs[2].plot(sp[0], sp[1], "o", ls=ls, ms=3.5, color=CAT[bi], label=rf"$\psi_N$={c0:.2f}")
                num["dominant_n"][f"psi{c0:.2f}"] = int(sp[0][np.argmax(sp[1])])
            num["growth"][f"psi{c0:.2f}"] = b.growth(bi)
        axs[2].set_yscale("log"); axs[2].set_xlabel("toroidal mode number n")
        axs[2].set_ylabel(rf"$e|\delta\phi_n|/T_e$ [%], mean {window[0]}-{window[1]}")
        if axs[2].get_legend_handles_labels()[0]:
            axs[2].legend(fontsize=8)
        fig.suptitle(f"{title}turbulence", color=INK)
        save(fig, "3_turbulence")

    # ---- 4. flows through flux surfaces --------------------------------------
    if b.flow(b.species[0]) is not None:
        fig, axs = plt.subplots(1, 3, figsize=(13, 3.8))
        num["heat_flow_MW"], num["particle_flow_1e20_s"] = {}, {}
        tot = 0
        for c, s in zip(CAT, b.species):
            q, qx = b.flow(s)[w].mean(0) / 1e6, b.flow(s, "radial_en_flux_ExB")[w].mean(0) / 1e6
            tot = tot + q
            axs[0].plot(psi, q, color=c, label=f"{NAMES.get(s, s)} total"); axs[0].plot(psi, qx, color=c, ls="--", lw=1.2)
            gam = b.flow(s, "radial_flux")[w].mean(0) / 1e20
            axs[1].plot(psi, gam, color=c, label=NAMES.get(s, s))
            j = int(np.argmin(abs(psi - 0.95)))
            axs[2].plot(b.ms(g), b.flow(s)[:, j] / 1e6, color=c, label=NAMES.get(s, s))
            num["heat_flow_MW"][s] = {f"psi{p}": {"total": round(float(np.interp(p, psi, q)), 4), "ExB": round(float(np.interp(p, psi, qx)), 4)} for p in PSI_POINTS}
            num["particle_flow_1e20_s"][s] = {f"psi{p}": round(float(np.interp(p, psi, gam)), 4) for p in PSI_POINTS}
        axs[0].plot(psi, tot, color=INK, lw=2.4, alpha=0.4, label="sum")
        num["heat_flow_MW"]["sum"] = {f"psi{p}": round(float(np.interp(p, psi, tot)), 4) for p in PSI_POINTS}
        axs[0].set_ylabel(f"heat flow [MW] (dashed ExB), mean {window[0]}-{window[1]}")
        axs[1].set_ylabel(r"particle flow [$10^{20}$ s$^{-1}$]")
        axs[2].set_ylabel(r"heat flow at $\psi_N$=%.2f [MW]" % psi[j]); axs[2].set_xlabel("time [ms]")
        axs[2].axvspan(*b.ms(np.array(window)), color=INK2, alpha=0.06, lw=0)
        for ax in axs[:2]:
            ax.set_xlabel(r"$\psi_N$"); style.sep(ax); ax.set_xlim(0.2, min(1.05, psi.max()))
        for ax in axs:
            ax.axhline(0, color=INK2, lw=0.8)
        axs[0].legend(fontsize=8); axs[2].legend(fontsize=8)
        fig.suptitle(f"{title}flows through flux surfaces (oneddiag df moments)", color=INK)
        save(fig, "4_flows")

    # ---- 5. potential snapshot ------------------------------------------------
    if "snap_dphi_n_ne0" in b.d and np.abs(b.d["snap_dphi_n_ne0"]).max() > 0:
        import matplotlib.tri as mtri
        from matplotlib.colors import TwoSlopeNorm
        d = b.d
        tr = mtri.Triangulation(d["m_r"], d["m_z"], d["m_tri"])
        val = d["snap_dphi_n_ne0"]
        lim = float(np.nanpercentile(np.abs(val), 99.5))
        fig, ax = plt.subplots(figsize=(4.6, 6.4))
        pc = ax.tripcolor(tr, val, cmap=style.DIV_CMAP, norm=TwoSlopeNorm(0, -lim, lim), shading="gouraud")
        ax.tricontour(tr, d["m_psin"], levels=[1.0], colors=INK2, linewidths=0.7)
        ax.set_aspect("equal"); ax.grid(False); ax.set_xlabel("R [m]"); ax.set_ylabel("Z [m]")
        fig.colorbar(pc, ax=ax, shrink=0.7, label=r"$\delta\phi$ (n$\neq$0) [V], plane 0")
        ax.set_title(f"{title}step {int(d['snap_gstep'])}", color=INK)
        save(fig, "5_dphi_snapshot")

    num["figures"] = figures
    num["digest"] = digest(num)
    return num


def digest(num: dict) -> list[str]:
    """The text an agent reads instead of opening the figures."""
    pts = [p for p in PSI_POINTS]
    out = [f"{num['run']} basic: gstep {num['gstep'][0]}..{num['gstep'][1]} ({num['records_1d']} records), "
           f"t = {num['time_ms'][1]:.4g} ms, window {num['window'][0]}-{num['window'][1]}, species {','.join(num['species'])}"]
    rows = []
    for nm, v in num.get("profiles", {}).items():
        rows.append([f"{nm} first"] + [v[f"psi{p}"][0] for p in pts])
        rows.append([f"{nm} last"] + [v[f"psi{p}"][1] for p in pts])
    for s, v in num.get("heat_flow_MW", {}).items():
        if s == "sum":
            rows.append(["Q sum MW"] + [v[f"psi{p}"] for p in pts])
        else:
            rows.append([f"Q_{s} MW"] + [v[f"psi{p}"]["total"] for p in pts])
            rows.append([f"Q_{s} ExB"] + [v[f"psi{p}"]["ExB"] for p in pts])
    er = num.get("Er_kV_m")
    if er:
        rows.append(["Er kV/m"] + [er["pot00"].get(f"psi{p}", "-") for p in pts])
        if "dia" in er:
            rows.append(["Er dia"] + [er["dia"].get(f"psi{p}", "-") for p in pts])
    out += table(["psi_N"] + [str(p) for p in pts], rows, fmt="{:>10}")
    if er and "well_min_0.9-1.0" in er:
        out.append(f"Er well (0.9-1.0): {er['well_min_0.9-1.0'][0]} kV/m at psi_N {er['well_min_0.9-1.0'][1]}")
    for k, v in num.get("amplitude_pct", {}).items():
        out.append(f"e dphi/Te {k}: last {v['last']}%, window mean {v['window_mean']}%, max {v['max']}% at gstep {v['max_at_gstep']}, "
                   f">1% from gstep {v['first_step_above_1pct']}")
    for k, v in num.get("growth", {}).items():
        if v:
            out.append(f"growth {k}: {v['gamma_kHz']} kHz over gstep {v['window'][0]}-{v['window'][1]}; dominant n {num['dominant_n'].get(k)}")
    if "sheath_potential_V" in num:
        out.append(f"sheath potential wall mean: {num['sheath_potential_V']['first_mean']:.3g} -> {num['sheath_potential_V']['last_mean']:.3g} V")
    return out
