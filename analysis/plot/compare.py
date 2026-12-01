"""Side-by-side comparison of several runs from their ``basic`` reductions.

Figures: timetraces, profiles, heatflow, spectrum. Averages use one gstep
window for every run; time axes are in ms from each run's own time base, so
runs with different dt line up. Definitions: analysis/lib/basicdata.py.
"""
from __future__ import annotations

import numpy as np

from analysis.lib import style
from analysis.lib.basicdata import PSI_POINTS, Basic, default_window, table


def make(runs: list[Basic], prefix: str, window=None, pstep: int | None = None) -> dict:
    plt = style.apply(12)
    INK, INK2 = style.INK, style.INK2
    window = tuple(window) if window else default_window(runs)
    pstep = int(pstep) if pstep else window[1]
    col = {r.rid: style.RUNS[i % len(style.RUNS)] for i, r in enumerate(runs)}
    figures: list[str] = []
    num: dict = {"runs": [r.rid for r in runs], "window": list(window), "profile_step": pstep,
                 "per_run": {r.rid: {"label": r.label, "gstep": [int(r.gstep[0]), int(r.gstep[-1])]} for r in runs}}
    head = " vs ".join(r.label for r in runs)

    def save(fig, name):
        path = f"{prefix}_{name}.png"
        fig.savefig(path)
        plt.close(fig)
        figures.append(path)

    # ---- time traces ---------------------------------------------------------
    have3d = all(r.has3d for r in runs)
    have_flow = all(r.flow(r.species[0]) is not None for r in runs)
    pcs = (0.85, 0.95, 0.98)
    fig, axs = plt.subplots(1, 4, figsize=(22, 4.8), layout="constrained")
    for r in runs:
        n = num["per_run"][r.rid]
        if have3d:
            n["amplitude_pct"], n["growth"] = {}, {}
            for ax, pc in zip(axs[:3], pcs):
                g3, a = r.amp(pc)
                ax.plot(r.ms(g3), a, color=col[r.rid], label=r.label)
                w3 = r.wmask(window, g3)
                above = np.where(a > 1.0)[0]
                n["amplitude_pct"][f"psi{pc}"] = {"window_mean": round(float(a[w3].mean()), 3) if w3.any() else None,
                                                  "first_step_above_1pct": int(g3[above[0]]) if len(above) else None}
            for bi, c0 in enumerate(r.bands):
                n["growth"][f"psi{c0:.2f}"] = r.growth(bi)
        if have_flow:
            j = int(np.argmin(abs(r.psi - 0.95)))
            for s, kw in (("e", dict(lw=2.0)), ("i", dict(lw=1.0, alpha=0.55))):
                if s in r.species:
                    axs[3].plot(r.ms(r.gstep), r.flow(s)[:, j] / 1e6, color=col[r.rid], label=f"{r.label}: Q$_{s}$", **kw)
    for ax, pc in zip(axs[:3], pcs):
        ax.set_title(rf"$e\,\delta\phi_{{rms}}/T_e$ (n$\neq$0) [%] at $\psi_N$={pc}", color=INK)
        if have3d:
            ax.set_yscale("log")
    axs[3].set_title(r"heat flow at $\psi_N$=0.95 [MW]", color=INK); axs[3].axhline(0, color=INK2, lw=0.8)
    for ax in axs:
        ax.set_xlabel("time [ms]")
        for r in runs:  # the averaging window, per run in its own time base
            ax.axvspan(*r.ms(np.array(window)), color=col[r.rid], alpha=0.05, lw=0)
    axs[0].legend(fontsize=10) if have3d else None
    axs[3].legend(fontsize=9) if have_flow else None
    fig.suptitle(head, color=INK, fontsize=15)
    save(fig, "timetraces")

    # ---- profiles ------------------------------------------------------------
    fig, axs = plt.subplots(1, 4, figsize=(22, 4.8), layout="constrained")
    for r in runs:
        n = num["per_run"][r.rid]
        k = r.index(pstep); p = r.psi; c = col[r.rid]
        ion = next((s for s in r.species if s != "e"), None)
        prof = {}
        if "e" in r.species:
            axs[0].plot(p, r.T("e")[k], color=c, label=r.label); axs[1].plot(p, r.n("e")[k] / 1e19, color=c, label=r.label)
            prof.update(Te=r.T("e")[k], ne=r.n("e")[k])
        if ion:
            axs[0].plot(p, r.T(ion)[k], color=c, ls="--", label=None if "e" in r.species else r.label)
            axs[1].plot(p, r.n(ion)[k] / 1e19, color=c, ls="--", label=None if "e" in r.species else r.label)
            prof.update(Ti=r.T(ion)[k], ni=r.n(ion)[k])
        n["profiles"] = {"gstep": int(r.gstep[k]),
                         **{f"psi{pp}": {q: float(np.interp(pp, p, v)) for q, v in prof.items()} for pp in PSI_POINTS}}
        er = r.er(window)
        if er is not None:
            w = r.wmask(window)
            axs[2].plot(r.d["od_psi00"], r.d["od_pot00_1d"][w].mean(0), color=c, label=r.label)
            axs[3].plot(er[0], er[1] / 1e3, color=c, label=f"{r.label}: from pot00")
            n["Er_kV_m"] = {"method": er[2], "pot00": {f"psi{pp}": round(float(np.interp(pp, er[0], er[1])) / 1e3, 3) for pp in (0.9, 0.95, 0.97, 0.99)}}
            dia = r.er_dia(window, ion) if ion else None
            if dia is not None:
                axs[3].plot(dia[0], dia[1] / 1e3, color=c, ls=":", lw=1.4, label=f"{r.label}: $\\nabla p_i/(e n_i)$")
                n["Er_kV_m"]["dia"] = {f"psi{pp}": round(float(np.interp(pp, dia[0], dia[1])) / 1e3, 3) for pp in (0.9, 0.95, 0.97, 0.99)}
    axs[0].set_title(f"T$_e$ (solid), T$_i$ (dashed) at step {pstep} [eV]", color=INK)
    axs[1].set_title(f"n$_e$ (solid), n$_i$ g.c. (dashed) at step {pstep} [10$^{{19}}$ m$^{{-3}}$]", color=INK, fontsize=12)
    axs[2].set_title(f"pot00, mean {window[0]}-{window[1]} [V]", color=INK)
    axs[3].set_title(f"E$_r$ [kV/m], mean {window[0]}-{window[1]}", color=INK)
    for ax in axs:
        ax.set_xlabel(r"$\psi_N$"); ax.set_xlim(0.6, 1.05); ax.axvline(1.0, color=INK2, lw=0.8, ls="--")
    for ax in axs:
        style.fit_y(ax, 0.6, 1.05)
    axs[0].legend(fontsize=9); axs[3].legend(fontsize=9)
    axs[3].axhline(0, color=INK2, lw=0.8)
    fig.suptitle("Profiles", color=INK, fontsize=15)
    save(fig, "profiles")

    # ---- heat flow through flux surfaces --------------------------------------
    if have_flow:
        fig, axs = plt.subplots(1, 3, figsize=(20, 5.0), layout="constrained")
        for r in runs:
            n = num["per_run"][r.rid]; n["heat_flow_MW"] = {}
            w = r.wmask(window); c = col[r.rid]; tq = 0; tx = 0
            for s in r.species:
                tot, exb = r.flow(s)[w].mean(0) / 1e6, r.flow(s, "radial_en_flux_ExB")[w].mean(0) / 1e6
                tq, tx = tq + tot, tx + exb
                ax = axs[1] if s == "e" else axs[0]
                ls = "-" if s in ("e", "i") else "-."
                ax.plot(r.psi, tot, color=c, ls=ls, lw=2.2, label=f"{r.label}: {s} total")
                ax.plot(r.psi, exb, color=c, ls=":", lw=1.4, label=f"{r.label}: {s} ExB")
                n["heat_flow_MW"][s] = {f"psi{pp}": {"total": round(float(np.interp(pp, r.psi, tot)), 4),
                                                     "ExB": round(float(np.interp(pp, r.psi, exb)), 4)} for pp in PSI_POINTS}
            axs[2].plot(r.psi, tq, color=c, label=r.label); axs[2].plot(r.psi, tx, color=c, ls=":", lw=1.4)
            n["heat_flow_MW"]["sum"] = {f"psi{pp}": round(float(np.interp(pp, r.psi, tq)), 4) for pp in PSI_POINTS}
        for ax, tt in zip(axs, ("ion heat flow [MW]", "electron heat flow [MW]", "all species [MW] (dotted ExB)")):
            ax.set_title(f"{tt}, mean {window[0]}-{window[1]}", color=INK); ax.set_xlabel(r"$\psi_N$"); ax.set_xlim(0.3, 1.02)
            ax.axvline(1.0, color=INK2, lw=0.8, ls="--"); ax.axhline(0, color=INK2, lw=0.8)
        axs[0].legend(fontsize=8.5); axs[2].legend(fontsize=10)
        fig.suptitle("Heat flow through flux surfaces (oneddiag df moments: total and ExB)", color=INK, fontsize=15)
        save(fig, "heatflow")

    # ---- toroidal spectrum ----------------------------------------------------
    if have3d and all(r.bands for r in runs):
        fig, axs = plt.subplots(1, 2, figsize=(14, 4.8), layout="constrained")
        for r in runs:
            n = num["per_run"][r.rid]; n["dominant_n"] = {}
            g3 = r.d["t3_gstep"]; P = r.d["t3_band_power"]
            for bi, (c0, ls) in enumerate(zip(r.bands, ("-", "--", ":"))):
                sp = r.band_spectrum(bi, window)
                if sp is not None:
                    axs[0].plot(sp[0], sp[1], ls=ls, marker="o", ms=3.5, color=col[r.rid], label=rf"{r.label}, $\psi_N$={c0:.2f}")
                    n["dominant_n"][f"psi{c0:.2f}"] = int(sp[0][np.argmax(sp[1])])
                tot = P[:, bi, 1:].sum(1)
                axs[1].plot(r.ms(g3), 0.5 * np.log10(np.where(tot > 0, tot, np.nan)), color=col[r.rid], ls=ls, label=rf"{r.label}, $\psi_N$={c0:.2f}")
        axs[0].set_yscale("log"); axs[0].set_xlabel("toroidal mode number n")
        axs[0].set_ylabel(rf"$e|\delta\phi_n|/T_e$ [%], mean {window[0]}-{window[1]}")
        axs[1].set_xlabel("time [ms]"); axs[1].set_ylabel(r"log$_{10}$ |$\delta\phi$| (n$\neq$0) [V]")
        axs[0].legend(fontsize=9); axs[1].legend(fontsize=9)
        fig.suptitle("Toroidal spectrum and growth", color=INK, fontsize=15)
        save(fig, "spectrum")

    num["figures"] = figures
    num["digest"] = digest(num)
    return num


def digest(num: dict) -> list[str]:
    runs = num["runs"]
    per = num["per_run"]
    out = [f"compare {' '.join(runs)}: window gstep {num['window'][0]}-{num['window'][1]}, profiles at step {num['profile_step']}"]
    for rid in runs:
        out.append(f"  {rid}: {per[rid]['label']}, gstep {per[rid]['gstep'][0]}..{per[rid]['gstep'][1]}")
    pts = list(PSI_POINTS)
    rows = []
    for q in ("Te", "Ti", "ne", "ni"):
        for rid in runs:
            p = per[rid].get("profiles", {})
            if q in p.get(f"psi{pts[0]}", {}):
                sc = 1e-19 if q[0] == "n" else 1.0
                rows.append([f"{q} {rid}"] + [p[f"psi{x}"][q] * sc for x in pts])
    for s in ("i", "e", "i2", "sum"):
        for rid in runs:
            h = per[rid].get("heat_flow_MW", {}).get(s)
            if h:
                rows.append([f"Q_{s} {rid}"] + [(h[f"psi{x}"] if s == "sum" else h[f"psi{x}"]["total"]) for x in pts])
    out += table(["psi_N"] + [str(p) for p in pts], rows, fmt="{:>12}")
    out.append("(T in eV, n in 1e19 m^-3, Q in MW through the surface, window mean)")
    for rid in runs:
        n = per[rid]
        er = n.get("Er_kV_m")
        if er:
            out.append(f"Er kV/m {rid}: " + ", ".join(f"{k[3:]}: {v}" + (f" (dia {er['dia'][k]})" if "dia" in er else "") for k, v in er["pot00"].items()))
        for k, v in n.get("amplitude_pct", {}).items():
            out.append(f"e dphi/Te {rid} {k}: window mean {v['window_mean']}%, >1% from gstep {v['first_step_above_1pct']}")
        for k, v in n.get("growth", {}).items():
            if v:
                out.append(f"growth {rid} {k}: {v['gamma_kHz']} kHz over {v['window'][0]}-{v['window'][1]}, dominant n {n.get('dominant_n', {}).get(k)}")
    return out
