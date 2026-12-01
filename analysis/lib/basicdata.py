"""Read a ``basic`` reduction (analysis/reduce/basic.py) and derive the usual quantities.

Every definition that used to be retyped in per-run scripts lives here once:

* T = 2/3 (perp_temperature + parallel_mean_en) from the ``*_df_1d`` moments
  (the physical moments of total-f species; no mean-flow correction).
* flow through a whole flux surface [W or 1/s] = n * flux_df * dV/dpsi * wedge_n
  (the xgc_reader ``heat_flux_all`` definition). The oneddiag ``*_df_1d``
  fluxes omit the f0 background part; for channel splits of total-f runs use
  the f3d-based ``flux`` recipe instead.
* E_r at the outboard midplane = -R B_p d<pot00>/dpsi, window-averaged and
  lightly smoothed; ``er_dia`` is the main-ion diamagnetic term grad p_i/(e n_i).
* fluctuation amplitude = e * rms(dphi, n != 0) / T_e per psi_N bin.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

E = 1.602176634e-19
PSI_POINTS = (0.5, 0.7, 0.85, 0.9, 0.95, 0.98, 1.0)


def keep_last_per_gstep(gstep) -> np.ndarray:
    keep: list[int] = []
    for i, s in enumerate(gstep):
        while keep and gstep[keep[-1]] >= s:
            keep.pop()
        keep.append(i)
    return np.array(keep, dtype=int)


def smooth(y, w=3):
    k = np.exp(-0.5 * (np.arange(-3 * w, 3 * w + 1) / w) ** 2)
    k /= k.sum()
    return np.convolve(np.pad(y, 3 * w, mode="edge"), k, mode="valid")


def best_fit(t, y, g, gmin, gmax, minlen=15, r2min=0.97):
    """Steepest straight stretch of y(t): (slope, gstep_start, gstep_end) or None.

    Every window of at least ``minlen`` points inside [gmin, gmax] is fitted
    with a line (closed form from prefix sums); among those with R^2 >= r2min
    the largest slope wins.
    """
    ok = np.where((g >= gmin) & (g <= gmax) & np.isfinite(y))[0]
    n = len(ok)
    minlen = max(4, min(minlen, n // 3))
    if n < minlen:
        return None
    scale = max(float(np.ptp(t[ok])), 1e-300)
    x, v = (t[ok] - t[ok][0]) / scale, y[ok] - y[ok].mean()
    c = lambda q: np.concatenate(([0.0], np.cumsum(q)))
    sx, sy, sxx, sxy, syy = c(x), c(v), c(x * x), c(x * v), c(v * v)
    a, b = np.meshgrid(np.arange(n + 1), np.arange(n + 1), indexing="ij")
    m = (b - a) >= minlen
    a, b = a[m], b[m]
    cnt = (b - a).astype(float)
    dx, dy = sx[b] - sx[a], sy[b] - sy[a]
    vxx = (sxx[b] - sxx[a]) - dx * dx / cnt
    vxy = (sxy[b] - sxy[a]) - dx * dy / cnt
    vyy = (syy[b] - syy[a]) - dy * dy / cnt
    with np.errstate(divide="ignore", invalid="ignore"):
        slope = vxy / vxx
        r2 = vxy * vxy / (vxx * vyy)
    good = np.isfinite(slope) & (r2 >= r2min) & (vyy > 0)
    if not good.any():
        return None
    k = int(np.argmax(np.where(good, slope, -np.inf)))
    return float(slope[k] / scale), int(g[ok[a[k]]]), int(g[ok[b[k] - 1]])


class Basic:
    def __init__(self, path, rid: str | None = None, label: str | None = None):
        self.path = Path(path)
        self.rid = rid or self.path.name.split("_")[0]
        self.label = label or self.rid
        d = dict(np.load(self.path, allow_pickle=False))
        n = len(d["od_gstep"])
        keep = keep_last_per_gstep(d["od_gstep"])
        fixed = {"od_psi", "od_psi00", "od_dvdp"}
        for k, v in d.items():
            if k.startswith("od_") and k not in fixed and v.ndim >= 1 and v.shape[0] == n:
                d[k] = v[keep]
        if "t3_gstep" in d:
            n3 = len(d["t3_gstep"])
            k3 = keep_last_per_gstep(d["t3_gstep"])
            for k, v in d.items():
                if k.startswith("t3_") and v.ndim >= 1 and v.shape[0] == n3:
                    d[k] = v[k3]
        self.d = d
        self.psi = d["od_psi"]
        self.gstep = d["od_gstep"]
        self.time = d["od_time"]
        self.psix = float(d["psix"])
        self.wedge = int(d["u_sml_wedge_n"]) if "u_sml_wedge_n" in d else 1
        if "species_prefixes" in d:
            self._prefix = {str(p).rstrip("_"): str(p) for p in d["species_prefixes"]}
        else:
            self._prefix = {s: s + "_" for s in ("e", "i", "i2", "i3") if f"od_{s}_gc_density_df_1d" in d}
        self.species = list(self._prefix)
        self.has3d = "t3_gstep" in d and len(d["t3_gstep"]) > 0

    # ---- 1D moments ----------------------------------------------------------
    def od(self, s, ch, df=True):
        """One oneddiag channel of species s, the total-f (_df) group by default."""
        p = self._prefix[s]
        names = [f"od_{p}{ch}_df_1d", f"od_{p}{ch}_1d"] if df else [f"od_{p}{ch}_1d"]
        for n in names:
            if n in self.d:
                return self.d[n]
        return None

    def n(self, s):
        return self.od(s, "gc_density")

    def T(self, s):
        return 2.0 / 3.0 * (self.od(s, "perp_temperature") + self.od(s, "parallel_mean_en"))

    def flow(self, s, ch="radial_en_flux"):
        """Flow through the whole surface: W for *_en_flux, 1/s for radial_flux."""
        if "od_dvdp" not in self.d or self.od(s, ch) is None:
            return None
        return self.n(s) * self.od(s, ch) * self.d["od_dvdp"] * self.wedge

    def per_area(self, s, ch):
        g = np.sqrt(np.abs(self.od(s, "grad_psi_sqr", df=False)))
        return self.n(s) * self.od(s, ch) / g

    # ---- time helpers --------------------------------------------------------
    def ms(self, g):
        return np.interp(g, self.gstep, self.time) * 1e3

    def wmask(self, window, g=None):
        g = self.gstep if g is None else g
        return (g >= window[0]) & (g <= window[1])

    def at(self, y, p, k=-1):
        return float(np.interp(p, self.psi, y[k]))

    def index(self, g):
        return int(np.argmin(np.abs(self.gstep - g)))

    # ---- potential and E_r ---------------------------------------------------
    def er(self, window):
        """(psi_N, E_r [V/m], method) at the outboard midplane from the mean pot00."""
        d = self.d
        if "od_pot00_1d" not in d or "od_psi00" not in d:
            return None
        psi00 = d["od_psi00"]
        ph = smooth(d["od_pot00_1d"][self.wmask(window)].mean(0))
        d1 = np.gradient(ph, psi00 * self.psix)
        if "omp_bp" in d:
            rbp = np.interp(psi00, d["omp_psin"], d["omp_r"] * d["omp_bp"])
            return psi00, -rbp * d1, "-R Bp d<pot00>/dpsi at the outboard midplane"
        gps = np.sqrt(np.abs(self.od("e" if "e" in self.species else self.species[0], "grad_psi_sqr", df=False)))
        return psi00, -np.interp(psi00, self.psi, gps.mean(0)) * d1, "-sqrt(<|grad psi|^2>) d<pot00>/dpsi (surface average)"

    def er_dia(self, window, s="i"):
        if "omp_bp" not in self.d or s not in self.species:
            return None
        w = self.wmask(window)
        ni, ti = self.n(s)[w].mean(0), self.T(s)[w].mean(0)
        rbp = np.interp(self.psi, self.d["omp_psin"], self.d["omp_r"] * self.d["omp_bp"])
        return self.psi, rbp * np.gradient(ni * ti * E, self.psi * self.psix) / (E * ni)

    # ---- turbulence ----------------------------------------------------------
    def te_at(self, pc, g3):
        te = self.T("e" if "e" in self.species else self.species[0])
        return np.array([np.interp(pc, self.psi, te[self.index(x)]) for x in g3])

    def amp(self, pc):
        """(gstep, e*rms(dphi n!=0)/Te [%]) in the psi_N bin nearest pc."""
        d = self.d
        g3 = d["t3_gstep"]
        j = int(np.argmin(np.abs(d["bin_psin"] - pc)))
        return g3, 100 * d["t3_dphi_rms_bin"][:, j] / self.te_at(float(d["bin_psin"][j]), g3)

    def amp_map(self):
        d = self.d
        g3, bp = d["t3_gstep"], d["bin_psin"]
        te = self.T("e" if "e" in self.species else self.species[0])
        te_bin = np.array([np.interp(bp, self.psi, te[self.index(x)]) for x in g3])
        return g3, bp, 100 * d["t3_dphi_rms_bin"] / te_bin

    @property
    def bands(self):
        return [float(c) for c in self.d["band_centers"]] if "t3_band_power" in self.d else []

    def band_spectrum(self, bi, window):
        """(n, e|dphi_n|/Te [%]) of band bi, mean over the window, n >= 1."""
        d = self.d
        P = d["t3_band_power"]
        w = self.wmask(window, d["t3_gstep"])
        kmax = P.shape[2] - 1
        if not w.any() or kmax < 1:
            return None
        te = float(np.interp(self.bands[bi], self.psi, self.T("e" if "e" in self.species else self.species[0])
                             [self.wmask(window)].mean(0)))
        npl_even = True  # the last rfft bin is the Nyquist term when nplanes is even: weight 1, not 2
        amp = np.array([(1.0 if (k == kmax and npl_even) else 2.0) * np.sqrt(P[w, bi, k].mean())
                        for k in range(1, kmax + 1)]) / te * 100
        return np.arange(1, kmax + 1) * self.wedge, amp

    def growth(self, bi):
        """Linear-phase growth of the n != 0 potential in band bi, or None."""
        d = self.d
        P = d["t3_band_power"][:, bi, 1:].sum(1)
        if not (P > 0).any() or "t3_time" not in d:
            return None
        y = 0.5 * np.log(np.where(P > 0, P, np.nan))
        g = d["t3_gstep"]
        gmax = int(g[int(np.nanargmax(y))])
        fb = best_fit(d["t3_time"], y, g, int(g[0]), gmax)
        return None if fb is None else {"gamma_kHz": round(fb[0] / 1e3, 1), "window": [fb[1], fb[2]]}


def default_window(runs, frac=0.3):
    """Last ``frac`` of the gstep range every run covers."""
    lo = max(int(r.gstep[0]) for r in runs)
    hi = min(int(r.gstep[-1]) for r in runs)
    return (int(round(hi - frac * (hi - lo))), hi)


def table(header, rows, fmt="{:>9}"):
    """Fixed-width text table for the digest printed to the terminal."""
    out = ["".join(fmt.format(h) for h in header)]
    for r in rows:
        out.append("".join(fmt.format(c if isinstance(c, str) else f"{c:.3g}") for c in r))
    return out


def load_dedup(path, key="gstep") -> dict:
    """npz -> dict with restart overlaps removed along the per-file axis of ``key``."""
    d = dict(np.load(path, allow_pickle=False))
    n = len(d[key])
    keep = keep_last_per_gstep(d[key])
    if len(keep) != n:
        for k, v in d.items():
            if v.ndim >= 1 and v.shape[0] == n and k not in ("psin", "Vp"):
                d[k] = v[keep]
    return d


def growth_of(time, amp, gstep):
    """Linear-phase growth rate [1/s] of one amplitude history before its maximum, or None."""
    amp = np.asarray(amp, float)
    if not (amp > 0).any():
        return None
    y = np.log(np.where(amp > 0, amp, np.nan))
    fb = best_fit(np.asarray(time, float), y, gstep, int(gstep[0]), int(gstep[int(np.nanargmax(y))]))
    return None if fb is None else {"gamma_kHz": round(fb[0] / 1e3, 1), "window": [fb[1], fb[2]]}
