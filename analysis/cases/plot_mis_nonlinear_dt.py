"""Plot the nonlinear EM dt scan (MIS_KW3 vs Midpoint) from the JSON files written by mis_nonlinear_dt.py.

    python plot_mis_nonlinear_dt.py midpoint_baseline.json mis_kw3_scan.json --out mis_nonlinear_dt.png

Panels: (a) window-averaged A_par rms ratio to the half-dt reference vs dt, (b) excess over the 1x run on log-log
axes with dt^1, dt^2, dt^3 guides, (c, d) the ratio time series for each dt, Midpoint and MIS_KW3.
"""
import argparse, json
import numpy as np
import matplotlib.pyplot as plt

MID = "#2a78d6"
MIS = "#eb6834"
INK = "#3d3d3a"
MUTED = "#8a8980"
GRID = "#e6e5e0"


def load(path, label):
    d = json.load(open(path))
    runs = [r for r in d["runs"] if r["label"] == label and "A_ratio" in r]
    return d["reference"], sorted(runs, key=lambda r: r["dt_mult"])


def style(ax):
    ax.grid(True, color=GRID, lw=0.8)
    ax.set_axisbelow(True)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(MUTED)
    ax.tick_params(colors=INK, labelsize=9)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("midpoint")
    ap.add_argument("mis")
    ap.add_argument("--out", default="mis_nonlinear_dt.png")
    ap.add_argument("--t-min", type=float, default=0.005)
    ap.add_argument("--t-max", type=float, default=0.045)
    a = ap.parse_args()

    ref, mid = load(a.midpoint, "Midpoint")
    _, mis = load(a.mis, "MIS")
    fig, axs = plt.subplots(2, 2, figsize=(11, 8), constrained_layout=True)

    # (a) window mean ratio vs dt
    ax = axs[0, 0]
    for runs, c, lab, mk in ((mid, MID, "Midpoint", "o"), (mis, MIS, "MIS_KW3", "s")):
        x = [r["dt_mult"] for r in runs]
        ax.errorbar(x, [r["A_ratio"] for r in runs], yerr=[r["A_ratio_std"] for r in runs], color=c, lw=2,
                    marker=mk, ms=7, mec="white", mew=1.5, capsize=3, label=lab)
    ax.axhline(1, color=MUTED, lw=1, ls=":")
    ax.set_xlabel("dt / 1e-4", color=INK)
    ax.set_ylabel(r"$\langle A_{rms}/A_{rms,ref}\rangle$, t = %.3f-%.3f transit" % (a.t_min, a.t_max), color=INK)
    ax.set_title("(a) A_par rms ratio to the 0.5x Midpoint reference", color=INK, fontsize=10, loc="left")
    ax.legend(frameon=False, fontsize=9)
    style(ax)

    # (b) excess over the 1x run, log-log
    ax = axs[0, 1]
    for runs, c, lab, mk in ((mid, MID, "Midpoint", "o"), (mis, MIS, "MIS_KW3", "s")):
        base = [r for r in runs if r["dt_mult"] == 1.0][0]["A_ratio"]
        rr = [r for r in runs if r["dt_mult"] > 1.0]
        x = np.array([r["dt_mult"] for r in rr])
        y = np.array([r["A_ratio"] - base for r in rr])
        ax.loglog(x, y, color=c, lw=2, marker=mk, ms=7, mec="white", mew=1.5, label=lab)
        ok = x >= 2.0
        p = np.polyfit(np.log(x[ok]), np.log(y[ok]), 1)[0]
        ax.annotate(f"slope {p:.2f}", (x[-1], y[-1]), xytext=(6, -4), textcoords="offset points", color=INK, fontsize=9)
    x0, y0 = 2.25, 0.064
    xs = np.array([2.0, 8.0])
    for n, ls in ((1, "--"), (2, "-."), (3, ":")):
        ax.loglog(xs, y0*(xs/x0)**n, color=MUTED, lw=1, ls=ls)
        xl = min(xs[-1], x0*(0.9/y0)**(1/n))
        ax.annotate(f"dt$^{n}$", (xl, y0*(xl/x0)**n), xytext=(3, 0), textcoords="offset points",
                    color=MUTED, fontsize=8, va="center")
    ax.set_ylim(0.04, 1.0)
    ax.set_xlim(1.9, 9.5)
    ax.set_xticks([2, 3, 4, 5, 6, 8])
    ax.set_xticklabels(["2", "3", "4", "5", "6", "8"])
    ax.minorticks_off()
    ax.set_xlabel("dt / 1e-4", color=INK)
    ax.set_ylabel("ratio minus the 1x value", color=INK)
    ax.set_title("(b) dt error relative to the 1x run", color=INK, fontsize=10, loc="left")
    ax.legend(frameon=False, fontsize=9, loc="upper left")
    style(ax)

    # (c, d) ratio time series
    rt = np.array(ref["t"])
    for ax, runs, name, cmap in ((axs[1, 0], mid, "Midpoint", "Blues"), (axs[1, 1], mis, "MIS_KW3", "Oranges")):
        colors = plt.get_cmap(cmap)(np.linspace(0.35, 0.95, len(runs)))
        for c, r in zip(colors, runs):
            t = np.array(r["t"])
            sel = t <= rt[-1]
            ax.plot(t[sel], np.array(r["A_rms"])[sel]/np.interp(t[sel], rt, ref["A_rms"]), color=c, lw=2,
                    marker="o", ms=3, label=f"{r['dt_mult']:g}x")
        ax.axvspan(a.t_min, a.t_max, color=GRID, alpha=0.5, lw=0)
        ax.axhline(1, color=MUTED, lw=1, ls=":")
        ax.set_xlim(0, 0.065)
        ax.set_ylim(0.9, 1.7)
        ax.set_xlabel("t since restart (transit)", color=INK)
        ax.set_ylabel(r"$A_{rms}(t)/A_{rms,ref}(t)$", color=INK)
        ax.set_title(f"({'c' if name == 'Midpoint' else 'd'}) {name}: ratio vs time (shaded = averaging window)",
                     color=INK, fontsize=10, loc="left")
        ax.legend(frameon=False, fontsize=8, title="dt", title_fontsize=8, loc="upper left", ncol=2)
        style(ax)

    fig.suptitle("Nonlinear EM dt scan, dAdt ECBC case restarted from n661po gstep 5000 (rms of n!=0 A_par, "
                 "0.2<psi_N<0.7)", color=INK, fontsize=11)
    fig.savefig(a.out, dpi=150, facecolor="white")
    print(a.out)


if __name__ == "__main__":
    main()
