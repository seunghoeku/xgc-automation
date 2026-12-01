"""Heat and particle flow through flux surfaces by channel, from the ``flux`` reduction (f3d, f0 + df).

One or more runs. Channels: ExB n != 0 (turbulent), ExB n = 0, magnetic drift n = 0, and, when
present, magnetic drift n != 0 and the 3db (along perturbed field) part. Flows are through the whole
surface (MW, 1e20/s), averaged over the gstep window.
"""
from __future__ import annotations

import numpy as np

from analysis.lib import style
from analysis.lib.basicdata import load_dedup, table

POINTS = (0.5, 0.7, 0.85, 0.9, 0.95, 0.98)
CH = [("ExB_turb", r"ExB n$\neq$0", "-"), ("ExB_n0", "ExB n=0", ":"), ("mag_n0", "mag. drift n=0", "--"),
      ("mag_turb", r"mag. drift n$\neq$0", (0, (1, 1))), ("3db", "3db", "-.")]


def _channels(d, sp, q, w):
    """{channel: window-mean flow profile}; '3db' is n0 + turb; channels that are zero are dropped."""
    out = {}
    for key in ("ExB_turb", "ExB_n0", "mag_n0", "mag_turb"):
        k = f"P_{sp}_{q}_{key}"
        if k in d:
            out[key] = d[k][w].mean(0)
    k3 = [f"P_{sp}_{q}_3db_{p}" for p in ("n0", "turb") if f"P_{sp}_{q}_3db_{p}" in d]
    if k3:
        out["3db"] = sum(d[k][w].mean(0) for k in k3)
    tot = sum(out.values())
    scale = np.abs(tot).max() or 1.0
    return {k: v for k, v in out.items() if np.abs(v).max() > 1e-4 * scale}, tot


def make(runs: list[tuple[str, str, str]], prefix: str, window=None) -> dict:
    """runs: (rid, label, npz path)."""
    plt = style.apply(11)
    INK, INK2 = style.INK, style.INK2
    data = {rid: load_dedup(path) for rid, _, path in runs}
    if window is None:
        lo = max(int(d["gstep"][0]) for d in data.values()); hi = min(int(d["gstep"][-1]) for d in data.values())
        window = (int(round(hi - 0.3 * (hi - lo))), hi)
    window = tuple(window)
    col = {rid: style.RUNS[i % len(style.RUNS)] for i, (rid, _, _) in enumerate(runs)}
    single = len(runs) == 1
    species = [s for s in ("i", "e", "i2", "i3") if all(f"P_{s}_en_ExB_turb" in d for d in data.values())]
    num: dict = {"runs": [r[0] for r in runs], "window": list(window), "species": species,
                 "per_run": {rid: {"label": lab, "files_in_window": int(((data[rid]["gstep"] >= window[0]) & (data[rid]["gstep"] <= window[1])).sum()),
                                   "has_f0": bool(data[rid]["has_f0"])} for rid, lab, _ in runs}}
    figures = []

    def save(fig, name):
        path = f"{prefix}_{name}.png"; fig.savefig(path); plt.close(fig); figures.append(path)

    for q, qname, unit, sc in (("en", "heat", "MW", 1e6), ("pt", "particle", r"10$^{20}$ s$^{-1}$", 1e20)):
        fig, axs = plt.subplots(1, len(species), figsize=(6.4 * len(species), 4.8), layout="constrained", squeeze=False)
        for rid, lab, _ in runs:
            d = data[rid]; w = (d["gstep"] >= window[0]) & (d["gstep"] <= window[1])
            if not w.any():
                raise ValueError(f"{rid}: no f3d output inside the window {window}")
            n = num["per_run"][rid].setdefault(f"{qname}_flow", {})
            for ax, sp in zip(axs[0], species):
                ch, tot = _channels(d, sp, q, w)
                ax.plot(d["psin"], tot / sc, color=col[rid] if not single else INK, lw=2.8, alpha=0.35, label=f"{lab}: total")
                for j, (key, nm, ls) in enumerate(CH):
                    if key in ch:
                        ax.plot(d["psin"], ch[key] / sc, color=style.CAT[j] if single else col[rid], ls="-" if single else ls, lw=1.7,
                                label=nm if single else f"{lab}: {nm}")
                n[sp] = {f"psi{p}": {"total": round(float(np.interp(p, d["psin"], tot)) / sc, 4),
                                     **{k: round(float(np.interp(p, d["psin"], v)) / sc, 4) for k, v in ch.items()}}
                         for p in POINTS if d["psin"][0] <= p <= d["psin"][-1]}
        for ax, sp in zip(axs[0], species):
            ax.set_title(f"{sp} {qname} flow [{unit}], mean {window[0]}-{window[1]}", color=INK)
            ax.set_xlabel(r"$\psi_N$"); ax.axhline(0, color=INK2, lw=0.8)
        axs[0][0].legend(fontsize=8.5)
        fig.suptitle(f"{' vs '.join(r[1] for r in runs)}: {qname} flow through flux surfaces by channel (f3d, f0 + df)", color=INK)
        save(fig, qname)

    fig, axs = plt.subplots(1, len(species), figsize=(6.4 * len(species), 4.2), layout="constrained", squeeze=False)
    for rid, lab, _ in runs:
        d = data[rid]
        for ax, sp in zip(axs[0], species):
            tot = sum(d[k] for k in d if k.startswith(f"P_{sp}_en_"))
            for pc, ls in ((0.9, "-"), (0.95, "--")):
                if d["psin"][0] <= pc <= d["psin"][-1]:
                    j = int(np.argmin(abs(d["psin"] - pc)))
                    ax.plot(d["time"] * 1e3, tot[:, j] / 1e6, color=col[rid], ls=ls, label=rf"{lab}, $\psi_N$={pc}")
    for ax, sp in zip(axs[0], species):
        ax.set_title(f"{sp} heat flow, all channels [MW]", color=INK); ax.set_xlabel("time [ms]"); ax.axhline(0, color=INK2, lw=0.8)
    axs[0][0].legend(fontsize=8.5)
    save(fig, "traces")

    num["figures"] = figures
    num["digest"] = digest(num)
    return num


def digest(num: dict) -> list[str]:
    out = [f"flux {' '.join(num['runs'])}: f3d (f0 + df), window gstep {num['window'][0]}-{num['window'][1]}; flow through the whole surface"]
    for rid in num["runs"]:
        n = num["per_run"][rid]
        out.append(f"{rid} ({n['label']}): {n['files_in_window']} f3d files in the window" + ("" if n["has_f0"] else "; NO *_f0 part in the files (df only)"))
        for qname, unit in (("heat_flow", "MW"), ("particle_flow", "1e20/s")):
            for sp, v in n.get(qname, {}).items():
                pts = list(v)
                chans = list(next(iter(v.values())))
                if qname == "particle_flow":   # channels of the particle flow are in the JSON
                    chans = ["total"]
                rows = [[c] + [v[p].get(c, 0.0) for p in pts] for c in chans]
                out.append(f"  {sp} {qname.replace('_', ' ')} [{unit}]")
                out += ["  " + line for line in table(["psi_N"] + [p[3:] for p in pts], rows, fmt="{:>10}")]
    return out
