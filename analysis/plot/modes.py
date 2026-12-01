"""Toroidal / poloidal mode structure of one run from its ``modes`` reduction.

Figures: history (amplitude of each plane-FFT harmonic vs gstep), profile (harmonic amplitude vs
psi_N, window), nm (|c(n_alias, m)|^2 on the target surfaces with the field-aligned resonance lines
m = q (n_alias + N p)), ntrue (spectrum in PHYSICAL n after the sideband remap), shapes.
Amplitudes are in the field's own unit (V for dpot, T m for apars); see analysis/reduce/modes.py.
"""
from __future__ import annotations

import numpy as np

from analysis.lib import style
from analysis.lib.basicdata import growth_of, load_dedup

UNIT = {"dpot": "V", "apars": "T m"}


def make(rid: str, label: str, path: str, prefix: str) -> dict:
    plt = style.apply(10)
    from matplotlib.colors import LogNorm
    INK, INK2 = style.INK, style.INK2
    d = load_dedup(path)
    g, t, n = d["gstep"], d["time"], d["n"]
    fields = [str(f) for f in d["fields"]]
    nphi, wedge = int(d["nphi"]), int(d["wedge"])
    nper, nyq = nphi * wedge, int(n[-1])
    window = [int(x) for x in d["window"]]
    w = (g >= window[0]) & (g <= window[1])
    cmap = plt.get_cmap("turbo")
    col = lambda k: INK if k == 0 else cmap(k / max(len(n) - 1, 1))
    figures = []
    num: dict = {"run": rid, "window": window, "gstep": [int(g[0]), int(g[-1])], "planes": nphi, "wedge_n": wedge,
                 "plane_fft_nyquist_n": nyq, "fields": {}, "surfaces": {}}

    def save(fig, name):
        p = f"{prefix}_{name}.png"; fig.savefig(p); plt.close(fig); figures.append(p)

    closed = d["surf_closed"].astype(bool)
    ps = d["psin_surf"]
    # ---- history and radial profile per plane-FFT harmonic --------------------
    fig, axs = plt.subplots(1, len(fields), figsize=(6.6 * len(fields), 4.6), layout="constrained", squeeze=False)
    fig2, axs2 = plt.subplots(1, len(fields), figsize=(6.6 * len(fields), 4.6), layout="constrained", squeeze=False)
    for ax, ax2, v in zip(axs[0], axs2[0], fields):
        h, prof = d["h_" + v], d["prof_" + v]
        for k in range(len(n)):
            ax.semilogy(g, np.where(h[:, k] > 0, h[:, k], np.nan), color=col(k), lw=2.0 if k == 0 else 1.0, ls="--" if k == 0 else "-", label=f"n={n[k]}")
            ax2.semilogy(ps[closed], np.where(prof[k, closed] > 0, prof[k, closed], np.nan), color=col(k), lw=2.0 if k == 0 else 1.0, ls="--" if k == 0 else "-")
        ax.axvspan(*window, color=INK2, alpha=0.06, lw=0)
        ax.set_xlabel("gstep"); ax.set_ylabel(f"volume-rms |{v}$_n$| [{UNIT.get(v, '')}]"); ax.set_title(f"{label}: {v} harmonics (plane FFT)", color=INK)
        top = np.nanmax(h[:, 1:]) if len(n) > 1 else np.nanmax(h)
        ax.set_ylim(top * 1e-6, top * 3)
        ax2.set_xlabel(r"$\psi_N$"); ax2.set_ylabel(f"surface-rms |{v}$_n$| [{UNIT.get(v, '')}]")
        ax2.set_title(f"{label}: {v} harmonics, mean {window[0]}-{window[1]}", color=INK)
        mean = h[w].mean(0) if w.any() else h[-1]
        order = (1 + np.argsort(mean[1:])[::-1][:5]) if len(n) > 1 else np.array([0])
        num["fields"][v] = {"unit": UNIT.get(v, ""), "n0_window_mean": float(mean[0]), "top_plane_fft_n": [
            {"n": int(n[k]), "window_mean": float(mean[k]), "last": float(h[-1, k]),
             "psi_peak": round(float(ps[closed][np.argmax(prof[k, closed])]), 3) if closed.any() else None,
             "growth": growth_of(t, h[:, k], g)} for k in order]}
    axs[0][0].legend(fontsize=6.5, ncol=4)
    save(fig, "history"); save(fig2, "profile")

    # ---- (n_alias, m) maps and the remap to physical n -----------------------
    ns = len(d["target_psin"])
    if ns:
        na = d["n_alias"]; o = np.argsort(na)
        fig, axs = plt.subplots(1, ns, figsize=(4.0 * ns, 4.6), layout="constrained", squeeze=False)
        fig2, axs2 = plt.subplots(1, 2, figsize=(13, 4.6), layout="constrained")
        for i in range(ns):
            q, psn = float(d["target_q"][i]), float(d["target_psin"][i])
            P = d[f"nm_s{i}"].astype(float)[o]
            mtop = P.shape[1] - 1
            if len(d["target_mmax"]):
                mtop = min(mtop, int(1.6 * d["target_mmax"][i]))
            mtop = min(mtop, int(q * (nyq + 1.6 * nper)))
            Pm = P[:, :mtop + 1]
            vmax = Pm[:, 1:].max() or 1.0
            ax = axs[0][i]
            pc = ax.pcolormesh(np.r_[na[o] - wedge / 2, na[o][-1] + wedge / 2], np.r_[np.arange(mtop + 1) - 0.5, mtop + 0.5], Pm.T,
                               norm=LogNorm(vmin=vmax * 1e-5, vmax=vmax), cmap="magma", shading="flat")
            for p_, ls in ((0, "-"), (1, "--"), (-1, "--"), (2, ":")):
                ax.plot(na[o], q * (na[o] + nper * p_), ls, color="#4fd1c5", lw=0.9)
            ax.set_ylim(0, mtop); ax.set_xlim(na[o][0] - wedge, na[o][-1] + wedge); ax.grid(False)
            ax.set_title(rf"$\psi_N$ {psn:.3f}, q {q:.2f}", color=INK); ax.set_xlabel("n (plane FFT)")
            fig.colorbar(pc, ax=ax, shrink=0.8, pad=0.02)
            nt = d[f"nt_s{i}"]
            pw = nt[w].mean(0) if w.any() else nt[-1]
            if not pw[1:].sum() > 0:   # surface outside the simulated region (mode-filtered or buffer zone)
                num["surfaces"][f"psi{psn:.2f}"] = {"q": round(q, 3), "empty": True}
                continue
            ntrue = np.arange(len(pw))
            sel = (ntrue > 0) & (ntrue % wedge == 0)
            amp = 2 * np.sqrt(pw)
            naive = np.array([P[np.abs(na[o]) == k].sum() for k in n])
            axs2[0].semilogy(ntrue[sel], amp[sel], "o-", ms=3, color=style.CAT[i % 5], label=rf"$\psi_N$ {psn:.2f}")
            axs2[0].semilogy(n[1:], 2 * np.sqrt(naive[1:]), ":", color=style.CAT[i % 5], lw=1.0)
            top = ntrue[sel][np.argsort(pw[sel])[::-1][:5]]
            tot = pw[sel].sum() or 1.0
            kd = int(top[0])
            axs2[1].semilogy(g, 2 * np.sqrt(np.where(nt[:, kd] > 0, nt[:, kd], np.nan)), color=style.CAT[i % 5], label=rf"$\psi_N$ {psn:.2f}: n={kd}")
            num["surfaces"][f"psi{psn:.2f}"] = {
                "q": round(q, 3), "top_n_true": [{"n": int(k), "amplitude_V": round(float(amp[k]), 4)} for k in top],
                "top_plane_fft_n": [int(x) for x in n[1:][np.argsort(naive[1:])[::-1][:3]]],
                "power_fraction_above_plane_nyquist": round(float(pw[sel & (ntrue > nyq)].sum() / tot), 3),
                "dominant_growth": growth_of(t, np.sqrt(nt[:, kd]), g)}
        axs[0][0].set_ylabel(r"m (straight-field-line $\theta$)")
        fig.suptitle(rf"{label}: $|\delta\phi(n, m)|^2$, mean {window[0]}-{window[1]}; cyan: m = q (n + {nper} p)", color=INK)
        axs2[0].axvline(nyq, color=INK2, lw=0.8, ls="--")
        axs2[0].set_xlabel("physical toroidal mode number n (solid; dotted: plane FFT)"); axs2[0].set_ylabel(r"|$\delta\phi_n$| [V]")
        axs2[0].set_xlim(0, min(nyq + 2 * nper, max(len(d[f'nt_s{i}']) for i in range(ns)))); axs2[0].legend(fontsize=8)
        axs2[0].set_title(f"{label}: spectrum after sideband remap, mean {window[0]}-{window[1]}", color=INK)
        axs2[1].axvspan(*window, color=INK2, alpha=0.06, lw=0)
        axs2[1].set_xlabel("gstep"); axs2[1].set_ylabel(r"|$\delta\phi_n$| [V]"); axs2[1].set_title("dominant physical n per surface", color=INK); axs2[1].legend(fontsize=8)
        save(fig, "nm"); save(fig2, "ntrue")

    # ---- mode shapes ----------------------------------------------------------
    if "shape_k" in d and "m_tri" in d:
        import matplotlib.tri as mtri
        tr = mtri.Triangulation(d["m_r"], d["m_z"], d["m_tri"])
        ks = d["shape_k"]
        fig, axs = plt.subplots(len(fields), len(ks), figsize=(3.6 * len(ks), 5.2 * len(fields)), layout="constrained", squeeze=False)
        for r_, v in enumerate(fields):
            for c_, k in enumerate(ks):
                ax = axs[r_][c_]; val = d["shape_" + v][c_]
                vm = float(np.percentile(np.abs(val), 99.5)) or 1.0
                ax.tripcolor(tr, val, shading="gouraud", cmap=style.DIV_CMAP, vmin=-vm, vmax=vm)
                ax.tricontour(tr, d["m_psin"], levels=[1.0], colors=INK2, linewidths=0.6)
                ax.set_aspect("equal"); ax.grid(False); ax.set_xticks([]); ax.set_yticks([])
                ax.set_title(f"Re {v}, plane-FFT n={n[k]} (±{vm:.2g} {UNIT.get(v, '')})", fontsize=9, color=INK)
        fig.suptitle(f"{label}: strongest harmonics at gstep {int(d['win_steps'][-1])}", color=INK)
        save(fig, "shapes")

    num["figures"] = figures
    num["digest"] = digest(num)
    return num


def digest(num: dict) -> list[str]:
    out = [f"{num['run']} modes: gstep {num['gstep'][0]}..{num['gstep'][1]}, window {num['window'][0]}-{num['window'][1]}, "
           f"{num['planes']} planes x wedge {num['wedge_n']} (plane-FFT Nyquist n = {num['plane_fft_nyquist_n']})"]
    for v, f in num["fields"].items():
        out.append(f"{v} [{f['unit']}], plane-FFT harmonics by window-mean volume rms (n=0: {f['n0_window_mean']:.3g}):")
        for m in f["top_plane_fft_n"]:
            gr = m["growth"]
            out.append(f"  n={m['n']:<4d} {m['window_mean']:.3g} (last {m['last']:.3g}), peak psi_N {m['psi_peak']}"
                       + (f", growth {gr['gamma_kHz']} kHz over {gr['window'][0]}-{gr['window'][1]}" if gr else ""))
    if num["surfaces"]:
        out.append("physical n after the sideband remap (dpot amplitude [V]); use these, not the plane-FFT n:")
    for k, s in num["surfaces"].items():
        if s.get("empty"):
            out.append(f"  {k} (q {s['q']}): no n != 0 potential on this surface")
            continue
        gr = s["dominant_growth"]
        out.append(f"  {k} (q {s['q']}): " + ", ".join(f"n={m['n']} {m['amplitude_V']}" for m in s["top_n_true"])
                   + f" | plane FFT says n={s['top_plane_fft_n']} | {100 * s['power_fraction_above_plane_nyquist']:.0f}% of n!=0 power above Nyquist"
                   + (f" | dominant grows {gr['gamma_kHz']} kHz over {gr['window'][0]}-{gr['window'][1]}" if gr else ""))
    return out
