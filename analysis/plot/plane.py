"""Poloidal-plane maps of the n != 0 part of a field at a few steps, one row per run."""
from __future__ import annotations

import numpy as np

from analysis.lib import style


def make(runs: list[tuple[str, str, str]], prefix: str, zoom=None) -> dict:
    """runs: (rid, label, npz path); zoom: (R0, R1, Z0, Z1) or None."""
    plt = style.apply(9)
    import matplotlib.tri as mtri
    INK, INK2 = style.INK, style.INK2
    data = [(rid, lab, np.load(path)) for rid, lab, path in runs]
    ncol = max(len(d["steps"]) for _, _, d in data)
    num: dict = {"runs": [r[0] for r in runs], "per_run": {}, "zoom": list(zoom) if zoom else None}
    asp = 1.4
    if zoom:
        asp = max(0.5, min(2.5, (zoom[3] - zoom[2]) / (zoom[1] - zoom[0])))
    fig, axs = plt.subplots(len(data), ncol, figsize=(3.4 * ncol, 3.2 * asp * len(data) + 0.6), layout="constrained", squeeze=False)
    for row, (rid, lab, d) in enumerate(data):
        tr = mtri.Triangulation(d["m_r"], d["m_z"], d["m_tri"])
        field = str(d["field"])
        sel = np.ones(len(d["m_r"]), bool)
        if zoom:
            sel = (d["m_r"] >= zoom[0]) & (d["m_r"] <= zoom[1]) & (d["m_z"] >= zoom[2]) & (d["m_z"] <= zoom[3])
        steps = [int(s) for s in d["steps"]]
        lim = float(np.percentile(np.abs(d[f"ne0_{steps[-1]}"][sel]), 99.5)) or 1.0
        num["per_run"][rid] = {"label": lab, "field": field, "color_limit": lim, "steps": {}}
        for c in range(ncol):
            ax = axs[row][c]
            if c >= len(steps):
                ax.set_visible(False); continue
            s = steps[c]; val = d[f"ne0_{s}"]
            pc = ax.tripcolor(tr, val, cmap=style.DIV_CMAP, vmin=-lim, vmax=lim, shading="gouraud")
            ax.tricontour(tr, d["m_psin"], levels=[1.0], colors=INK2, linewidths=0.6)
            ax.set_aspect("equal"); ax.grid(False)
            if zoom:
                ax.set_xlim(zoom[0], zoom[1]); ax.set_ylim(zoom[2], zoom[3])
            ax.set_title(f"{lab}  step {s}  t={float(d['time'][c]) * 1e3:.4g} ms", fontsize=8.5, color=INK)
            a = np.abs(val[sel]); k = int(np.argmax(a))
            num["per_run"][rid]["steps"][str(s)] = {
                "time_ms": float(d["time"][c]) * 1e3, "rms_ne0": float(d["rms_ne0"][c]), "rms_n0": float(d["rms_n0"][c]),
                "max_abs": float(a[k]), "max_at_RZ": [round(float(d["m_r"][sel][k]), 4), round(float(d["m_z"][sel][k]), 4)],
                "max_at_psin": round(float(d["m_psin"][sel][k]), 4)}
        fig.colorbar(pc, ax=list(axs[row]), shrink=0.8, pad=0.01, label=rf"{field} (n$\neq$0), plane {int(d['plane'])}")
    path = f"{prefix}.png"
    fig.savefig(path); plt.close(fig)
    num["figures"] = [path]
    out = [f"plane {' '.join(num['runs'])}: n != 0 part" + (f", zoom R {zoom[0]}-{zoom[1]} Z {zoom[2]}-{zoom[3]}" if zoom else "")]
    for rid, n in num["per_run"].items():
        for s, v in n["steps"].items():
            out.append(f"  {rid} step {s} (t {v['time_ms']:.4g} ms): {n['field']} rms n!=0 {v['rms_ne0']:.3g}, n=0 {v['rms_n0']:.3g}; "
                       f"max |n!=0| {v['max_abs']:.3g} at R,Z {v['max_at_RZ']} psi_N {v['max_at_psin']}")
    num["digest"] = out
    return num
