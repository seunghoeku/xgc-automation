"""Helpers shared by the remote reducers (numpy + adios2 only, no XGC_reader).

This file is copied next to the reducer on the HPC machine by
``tools/analysis_runner.py``; reducers import it as a plain module.
"""
import glob
import json
import os
import re

import numpy as np

try:
    import adios2
except ImportError:  # state.py still reports file-level facts without it
    adios2 = None


def scalar(f, name, default=None):
    try:
        return np.asarray(f.read(name)).ravel()[0]
    except Exception:
        return default


def read_units(run_dir):
    """xgc.units.bp scalars used everywhere (psix, axis, dt, wedge)."""
    keys = ("eq_x_psi", "eq_axis_r", "eq_axis_z", "eq_axis_b", "sml_dt", "sml_tran",
            "sml_wedge_n", "sml_nphi_total", "i_ptl_mass_au", "ptl_ion_mass_au")
    out = {}
    with adios2.FileReader(os.path.join(run_dir, "xgc.units.bp")) as f:
        for k in keys:
            v = scalar(f, k)
            if v is not None:
                out[k] = float(v)
    return out


def keep_last_per_gstep(gstep):
    """Record indices of a restart chain with overlaps removed.

    A restarted job rewrites the steps after its checkpoint, so whenever a
    record's gstep does not exceed the previous kept one, the older records
    are dropped (the last write wins).
    """
    keep = []
    for i, s in enumerate(gstep):
        while keep and gstep[keep[-1]] >= s:
            keep.pop()
        keep.append(i)
    return np.array(keep, dtype=int)


def step_files(run_dir, stem):
    """Sorted [(step, path)] of a per-step series such as ``xgc.3d``."""
    out = []
    for p in glob.glob(os.path.join(run_dir, stem + ".[0-9]*.bp")):
        m = re.search(r"\.(\d+)\.bp$", p)
        if m:
            out.append((int(m.group(1)), p))
    return sorted(out)


def bp_mtime(path):
    """Newest modification time inside a .bp product (a directory in BP4/BP5)."""
    t = os.path.getmtime(path)
    if os.path.isdir(path):
        for n in os.listdir(path):
            try:
                t = max(t, os.path.getmtime(os.path.join(path, n)))
            except OSError:
                pass
    return t


def bp_size(path):
    if not os.path.isdir(path):
        return os.path.getsize(path)
    total = 0
    for n in os.listdir(path):
        try:
            total += os.path.getsize(os.path.join(path, n))
        except OSError:
            pass
    return total


class Oned:
    """All records of xgc.oneddiag.bp, restart overlaps removed."""

    def __init__(self, run_dir, stride=1):
        self.f = adios2.FileReader(os.path.join(run_dir, "xgc.oneddiag.bp"))
        self.vars = self.f.available_variables()
        self.n = int(self.vars["gstep"]["AvailableStepsCount"])
        g = np.ravel(self.f.read("gstep", step_selection=[0, self.n])).astype(int)
        keep = keep_last_per_gstep(g)
        if stride > 1:
            keep = np.unique(np.concatenate([keep[::stride], keep[-1:]]))
        self.keep = keep
        self.gstep = g[keep]

    def has(self, name):
        return name in self.vars

    def read(self, name):
        """(records, npsi) array of one variable over the kept records."""
        a = np.asarray(self.f.read(name, step_selection=[0, self.n]))
        return a.reshape(self.n, -1)[self.keep]

    def first(self, name):
        return np.asarray(self.f.read(name, step_selection=[0, 1])).ravel()

    def prefixes(self):
        """Species prefixes as they appear in variable names, e.g. 'e_', 'i_', 'i2_'."""
        out = []
        for v in self.vars:
            m = re.match(r"^(e_?|i\d*_?)gc_density(_df)?_1d$", v)
            if m and m.group(1) not in out:
                out.append(m.group(1))
        return sorted(out)

    def close(self):
        self.f.close()


def surface_offset(surf_idx, surf_len, psi, psi_surf):
    """0 or 1: whether surf_idx is zero- or one-based in this build's xgc.mesh.bp.

    Builds differ, so the base is chosen by which one puts the listed nodes on
    their own flux surface.
    """
    nn = len(psi)
    best = None
    for off in (1, 0):
        err, cnt = 0.0, 0
        for s in range(0, len(surf_len), max(1, len(surf_len) // 20)):
            idx = surf_idx[s, :surf_len[s]] - off
            if len(idx) == 0 or idx.min() < 0 or idx.max() >= nn:
                err = np.inf
                break
            err += float(np.abs(psi[idx] - psi_surf[s]).mean())
            cnt += 1
        if cnt and (best is None or err < best[0]):
            best = (err, off)
    return best[1] if best else 1


def finish(out_path, res, **info):
    """Write the npz and print the one-line JSON receipt the runner parses."""
    np.savez_compressed(out_path, **res)
    info.update(out=out_path, bytes=os.path.getsize(out_path))
    print("XGC_ANALYZE_RESULT " + json.dumps(info))
