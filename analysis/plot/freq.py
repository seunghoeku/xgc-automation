"""Frequency spectra on flux surfaces of one run from its ``freq`` reduction.

Figures: psd (one-sided power spectral density per field; solid low-field side, dashed high-field
side), nf (toroidal mode number vs signed frequency near the outboard midplane). Sign convention of
the n-f maps: for n > 0, f > 0 is a pattern moving toward -phi and f < 0 toward +phi.
"""
from __future__ import annotations

import numpy as np

from analysis.lib import style

UNIT = {"dpot": "V", "apars": "T m"}


def peaks(f, p, count=3):
    """Largest local maxima of a lightly smoothed spectrum, excluding the zero-frequency bin."""
    if len(p) < 5:
        return []
    s = np.convolve(p, [0.25, 0.5, 0.25], mode="same")
    idx = [i for i in range(2, len(s) - 1) if s[i] > s[i - 1] and s[i] >= s[i + 1]]
    idx = sorted(idx, key=lambda i: -s[i])[:count]
    tot = p[1:].sum() or 1.0
    return [{"f_kHz": round(float(f[i]) / 1e3, 2), "share_of_power": round(float(p[max(i - 1, 1): i + 2].sum() / tot), 3)} for i in idx]


def make(rid: str, label: str, path: str, prefix: str, fmax_khz: float | None = None) -> dict:
    """fmax_khz limits the plotted frequency range (PSD x axis, n-f map y axis); numbers keep the full range."""
    plt = style.apply(10)
    from matplotlib.colors import LogNorm
    INK, INK2 = style.INK, style.INK2
    d = np.load(path)
    fields = [str(v) for v in d["fields"]]
    f, fs, psin, n = d["freq"], d["freq_signed"], d["psin"], d["n"]
    nt, dt = len(d["steps"]), float(d["dt"])
    num: dict = {"run": rid, "window": [int(d["steps"][0]), int(d["steps"][-1])], "samples": nt, "uniform_sampling": bool(d["uniform"]),
                 "resolution_kHz": round(1e-3 / (nt * dt), 3), "nyquist_kHz": round(0.5e-3 / dt, 2), "fields": {}}
    figures = []
    cols = [plt.get_cmap("viridis")(k / max(len(psin) - 1, 1)) for k in range(len(psin))]

    fig, axs = plt.subplots(1, len(fields), figsize=(7.0 * len(fields), 4.8), layout="constrained", squeeze=False)
    for ax, v in zip(axs[0], fields):
        nf_ = num["fields"][v] = {}
        for k, pn in enumerate(psin):
            entry = {}
            for side, ls in (("lfs", "-"), ("hfs", "--")):
                key = f"p_{v}_{k}_{side}"
                if key not in d:
                    continue
                p = d[key]
                ax.semilogy(f[1:] / 1e3, p[1:], ls, color=cols[k], lw=1.5 if side == "lfs" else 0.9,
                            label=rf"$\psi_N$ {pn:.3f}" if side == "lfs" else None)
                entry[side] = {"rms": round(float(np.sqrt(p.sum() * (f[1] - f[0]))), 5), "peaks": peaks(f, p)}
            key = f"pn_{v}_{k}"
            if key in d:
                pw = d[key]                                   # (signed f, n index)
                pos = n > 0
                sub = pw[:, pos]
                i, j = np.unravel_index(int(np.argmax(sub)), sub.shape)
                entry["midplane_peak"] = {"n": int(n[pos][j]), "f_kHz": round(float(fs[i]) / 1e3, 2),
                                          "moves_toward": "-phi" if fs[i] > 0 else "+phi",
                                          "share_of_power": round(float(sub[i, j] / (sub.sum() or 1.0)), 3)}
            nf_[f"psi{pn:.3f}"] = entry
        if fmax_khz:
            ax.set_xlim(0, fmax_khz)
            sel = (f[1:] / 1e3) <= fmax_khz
            ys = [d[f"p_{v}_{k}_{s_}"][1:][sel] for k in range(len(psin)) for s_ in ("lfs", "hfs") if f"p_{v}_{k}_{s_}" in d]
            if ys and sel.any():
                ys = np.concatenate(ys); ys = ys[ys > 0]
                if ys.size:
                    ax.set_ylim(ys.min() / 2, ys.max() * 2)
        ax.set_xlabel("frequency [kHz]"); ax.set_ylabel(f"PSD [{UNIT.get(v, '')}$^2$/Hz]"); ax.legend(fontsize=8)
        ax.set_title(f"{label}: {v}, gstep {num['window'][0]}-{num['window'][1]} (solid LFS, dashed HFS)", color=INK)
    p_ = f"{prefix}_psd.png"; fig.savefig(p_); plt.close(fig); figures.append(p_)

    v = fields[0]
    have = [k for k in range(len(psin)) if f"pn_{v}_{k}" in d]
    if have:
        o = np.argsort(n)
        fig, axs = plt.subplots(1, len(have), figsize=(4.2 * len(have), 4.6), layout="constrained", squeeze=False)
        for ax, k in zip(axs[0], have):
            pw = d[f"pn_{v}_{k}"][:, o]
            vmax = pw.max() or 1.0
            step = abs(n[o][1] - n[o][0]) if len(n) > 1 else 1
            im = ax.pcolormesh(np.r_[n[o] - step / 2, n[o][-1] + step / 2], np.r_[fs, 2 * fs[-1] - fs[-2]] / 1e3, pw,
                               norm=LogNorm(vmin=vmax * 1e-4, vmax=vmax), cmap="magma", shading="flat")
            ax.axhline(0, color="w", lw=0.5); ax.axvline(0, color="w", lw=0.5); ax.grid(False)
            ax.set_title(rf"$\psi_N$ {psin[k]:.3f}", color=INK); ax.set_xlabel("toroidal mode number n")
            if fmax_khz:
                ax.set_ylim(-fmax_khz, fmax_khz)
            fig.colorbar(im, ax=ax, shrink=0.8)
        axs[0][0].set_ylabel("frequency [kHz]  (n>0, f>0: toward $-\\phi$)")
        fig.suptitle(f"{label}: {v} near the outboard midplane, gstep {num['window'][0]}-{num['window'][1]}", color=INK)
        p_ = f"{prefix}_nf.png"; fig.savefig(p_); plt.close(fig); figures.append(p_)

    num["figures"] = figures
    out = [f"{rid} freq: gstep {num['window'][0]}-{num['window'][1]}, {nt} samples, resolution {num['resolution_kHz']} kHz, "
           f"Nyquist {num['nyquist_kHz']} kHz" + ("" if num["uniform_sampling"] else "; SAMPLING NOT UNIFORM (restart shifted the output steps)")]
    for v, per in num["fields"].items():
        out.append(f"{v} [{UNIT.get(v, '')}]:")
        for k, e in per.items():
            line = f"  {k}:"
            for side in ("lfs", "hfs"):
                if side in e:
                    line += f" {side.upper()} rms {e[side]['rms']:.3g}, peaks " + (", ".join(f"{p['f_kHz']} kHz ({100 * p['share_of_power']:.0f}%)" for p in e[side]["peaks"]) or "none") + ";"
            mp = e.get("midplane_peak")
            if mp:
                line += f" midplane n-f peak n={mp['n']} at {abs(mp['f_kHz'])} kHz toward {mp['moves_toward']}"
            out.append(line)
    num["digest"] = out
    return num
