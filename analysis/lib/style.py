"""One plot style for every recipe figure."""
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.colors import LinearSegmentedColormap  # noqa: E402

INK, INK2, GRID = "#0b0b0b", "#52514e", "#e4e3df"
SEQ = ["#9ec5f4", "#6da7ec", "#3987e5", "#256abf", "#0d366b"]      # early -> late
CAT = ["#2a78d6", "#eb6834", "#1baf7a", "#8e5bd0", "#c9a227"]      # species / channels
RUNS = ["#e34948", "#1d4f91", "#1baf7a", "#c9a227", "#8e5bd0", "#52514e"]  # one colour per run
SEQ_CMAP = LinearSegmentedColormap.from_list("seq", ["#f5f9fe", "#cde2fb", "#6da7ec", "#256abf", "#0d366b"])
DIV_CMAP = LinearSegmentedColormap.from_list("div", ["#1c5cab", "#86b6ef", "#f0efec", "#ef9a8f", "#b3261e"])


def apply(font=10):
    plt.rcParams.update({
        "font.size": font, "axes.edgecolor": INK2, "axes.labelcolor": INK, "xtick.color": INK2,
        "ytick.color": INK2, "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.6,
        "axes.spines.top": False, "axes.spines.right": False, "lines.linewidth": 1.7,
        "legend.frameon": False, "figure.dpi": 130, "savefig.bbox": "tight",
    })
    return plt


def sep(ax):
    ax.axvline(1.0, color=INK2, lw=0.8, ls=":")


def fit_y(ax, x0, x1, pad=0.08):
    """Set the y range from the data inside [x0, x1] only (1-99 percentile)."""
    import numpy as np

    ys = []
    for line in ax.get_lines():
        x, y = np.atleast_1d(line.get_xdata()), np.atleast_1d(line.get_ydata())
        if len(x) > 2:
            ys.append(np.asarray(y, float)[(x >= x0) & (x <= x1)])
    ys = np.concatenate(ys) if ys else np.array([])
    ys = ys[np.isfinite(ys)]
    if len(ys):
        lo, hi = np.percentile(ys, [1, 99])
        d = (hi - lo) or 1.0
        ax.set_ylim(lo - pad * d, hi + pad * d)
