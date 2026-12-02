"""Cut-away torus rendering of the n != 0 part of a 3D field (numpy + pyvista).

Shipped next to torus.py for rendering on the HPC machine, and imported by analysis/plot/torus.py
for rendering locally; it must not import anything else from this repository.

The picture shows two poloidal cross-sections (the faces of the cut) and one or more flux surfaces
swept around the remaining part of the torus. XGC stores the field on a few poloidal planes only,
so between planes the surface values are interpolated ALONG THE MAGNETIC FIELD: with the
straight-field-line angle theta of the mesh a field line is theta - s phi / q = const, and
    f(phi, theta) = (1 - w) f_k(theta - s (phi - phi_k) / q) + w f_k+1(theta + s (phi_k+1 - phi) / q).
The sign s is taken from the data (the shift that best maps one plane onto the next). A wedge run
(wedge_n > 1) is repeated wedge_n times around the torus.
Coordinates: x = R cos(phi), y = R sin(phi), z = Z.
"""
from __future__ import annotations

import numpy as np

UNIT = {"dpot": "V", "apars": "T m"}


def _periodic(theta_sorted, values, theta_query):
    """Periodic linear interpolation of values(theta_sorted) at theta_query."""
    t0 = theta_sorted[0]
    tq = (np.asarray(theta_query) - t0) % (2 * np.pi) + t0
    te = np.concatenate([theta_sorted, [theta_sorted[0] + 2 * np.pi]])
    ve = np.concatenate([values, values[:1]])
    return np.interp(tq, te, ve)


def surface_setup(d, psin_target):
    """Closed surface nearest psin_target with a valid theta: sorted node ids, theta, q, psi_N."""
    theta, region = d["theta"], d["m_region"]
    best = None
    for s in range(len(d["surf_len"])):
        idx = d["surf_idx"][s, : d["surf_len"][s]]
        if len(idx) < 16 or (theta[idx] < -9).any() or (region[idx] != 1).any():
            continue
        dist = abs(float(d["psin_surf"][s]) - psin_target)
        if best is None or dist < best[0]:
            best = (dist, s)
    if best is None:
        raise ValueError("no closed flux surface with a valid straight-field-line angle in the mesh")
    s = best[1]
    idx = d["surf_idx"][s, : d["surf_len"][s]]
    o = np.argsort(theta[idx])
    return idx[o], theta[idx][o].astype(float), float(d["qsafety"][s]), float(d["psin_surf"][s])


def shift_sign(vals, th, q, dphi):
    """+1 or -1: the sense of the field-line shift that maps plane k onto plane k+1."""
    score = {}
    for s in (1, -1):
        c = 0.0
        for k in range(vals.shape[0]):
            a = _periodic(th, vals[k], th - s * dphi / q)
            b = vals[(k + 1) % vals.shape[0]]
            c += float((a * b).sum() / (np.sqrt((a * a).sum() * (b * b).sum()) + 1e-300))
        score[s] = c / vals.shape[0]
    return (1 if score[1] >= score[-1] else -1), score


def swept_surface(d, psin_target, planes_shown, sub):
    """Points (nphi_fine, ntheta, 3) and values of one flux surface swept over planes 0..planes_shown."""
    f = d["ne0"]
    nphi = f.shape[0]
    wedge = int(d["wedge"])
    dphi = 2 * np.pi / (nphi * wedge)
    idx, th, q, psn = surface_setup(d, psin_target)
    vals = f[:, idx].astype(float)
    s, score = shift_sign(vals, th, q, dphi)
    R, Z = d["m_r"][idx].astype(float), d["m_z"][idx].astype(float)
    Rc, Zc, thc = np.r_[R, R[:1]], np.r_[Z, Z[:1]], np.r_[th, th[0] + 2 * np.pi]
    nj = planes_shown * sub + 1
    pts = np.zeros((nj, len(thc), 3))
    val = np.zeros((nj, len(thc)))
    for j in range(nj):
        k, m = divmod(j, sub)
        w = m / sub
        phi = j * dphi / sub
        a = _periodic(th, vals[k % nphi], thc - s * w * dphi / q)
        v = a if m == 0 else (1 - w) * a + w * _periodic(th, vals[(k + 1) % nphi], thc + s * (1 - w) * dphi / q)
        pts[j, :, 0], pts[j, :, 1], pts[j, :, 2] = Rc * np.cos(phi), Rc * np.sin(phi), Zc
        val[j] = v
    return pts, val, {"psin": round(psn, 4), "q": round(q, 3), "nodes": int(len(idx)), "shift_sign": s,
                      "plane_to_plane_correlation": {"chosen": round(score[s], 3), "other": round(score[-s], 3)}}


def render(d, rid: str, label: str, out: str, surfaces=(0.985,), cut=0.75, sub=8, clim=None,
           size=(2560, 1440), view=(0.0, 32.0), psi_max=None, style="dark", fade=0.15, surface_opacity=0.9,
           plane_opacity=0.8, shell_opacity=0.06, zoom=1.0, colorbar=False, title=None) -> dict:
    """d: the arrays torus.py collects (a dict or an opened npz). surfaces: psi_N of the swept flux
    surfaces; cut: shown fraction of the torus; view: (azimuth from the open side, elevation) in degrees.
    style "dark": black background, flux surfaces whose opacity rises from 0 below |v| = fade*clim to
    surface_opacity at clim (weak values vanish, inner surfaces show through), translucent cut planes
    with the separatrix in green, and a faint shell; style "light": the opaque white-background picture."""
    import pyvista as pv

    if "theta" not in d or "qsafety" not in d:
        raise ValueError(f"{rid}: xgc.mesh.bp has no theta / qsafety, field-aligned interpolation is not possible")
    f = d["ne0"]
    nphi, wedge = f.shape[0], int(d["wedge"])
    ntot = nphi * wedge
    dphi = 2 * np.pi / ntot
    planes_shown = max(1, min(ntot - 1, int(round(cut * ntot))))
    field = str(d["field"])
    R, Z, tri, psin = d["m_r"].astype(float), d["m_z"].astype(float), d["m_tri"], d["m_psin"]
    keep = np.ones(len(tri), bool)
    if psi_max:
        keep = (psin[tri] <= psi_max).all(axis=1)
    faces = np.hstack([np.full((int(keep.sum()), 1), 3), tri[keep]]).astype(np.int64).ravel()

    num: dict = {"run": rid, "field": field, "step": int(d["step"]), "gstep": int(d["gstep"]), "time_ms": float(d["time"]) * 1e3,
                 "planes": nphi, "wedge_n": wedge, "torus_fraction_shown": round(planes_shown / ntot, 3), "surfaces": []}
    swept = []
    for ps in surfaces:
        pts, val, info = swept_surface(d, ps, planes_shown, sub)
        swept.append((pts, val))
        num["surfaces"].append(info)
    if clim is None:
        # from the cut planes inside the separatrix: the swept surfaces repeat the same values
        clim = float(np.percentile(np.abs(np.concatenate([f[0][psin < 1.0], f[planes_shown % nphi][psin < 1.0]])), 99.5 if style != "dark" else 98.0))
    num["color_limit"] = clim
    num["style"] = style
    dark = style == "dark"
    fg = "white" if dark else "black"

    pl = pv.Plotter(off_screen=True, window_size=list(size))
    pl.set_background("black" if dark else "white")
    if dark:
        from matplotlib.colors import LinearSegmentedColormap
        # surfaces: blue - black - orange, with an opacity that vanishes for weak values, so the
        # inner surfaces show through; cut planes: blue - light grey - orange, mostly opaque
        cmap_surf = LinearSegmentedColormap.from_list("surf", ["#5aa9ff", "#2a78d6", "#0a0a0a", "#eb6834", "#ff9a5a"])
        cmap_plane = LinearSegmentedColormap.from_list("plane", ["#2a78d6", "#7fb1ea", "#d9d6d6", "#f2a27a", "#eb6834"])
        v = np.linspace(-1, 1, 21)
        op_surf = np.clip((np.abs(v) - fade) / (1 - fade), 0, 1) ** 1.3 * surface_opacity
        pl.enable_depth_peeling(number_of_peels=12)
    else:
        cmap_surf = cmap_plane = "RdBu_r"
        op_surf = 1.0
    bar = dict(title=f"{field} (n≠0) [{UNIT.get(field, '')}]", vertical=True, position_x=0.90, position_y=0.25,
               height=0.5, width=0.035, title_font_size=30, label_font_size=26, color=fg, fmt="%.0f")
    first = True
    for k in (0, planes_shown):          # the two faces of the cut are exactly on stored planes
        phi = k * dphi
        mesh = pv.PolyData(np.c_[R * np.cos(phi), R * np.sin(phi), Z], faces)
        mesh["v"] = f[k % nphi].astype(float)
        mesh["psin"] = psin.astype(float)
        pl.add_mesh(mesh, scalars="v", cmap=cmap_plane, clim=[-clim, clim], smooth_shading=False, lighting=False,
                    opacity=plane_opacity if dark else 1.0, show_scalar_bar=first and colorbar,
                    scalar_bar_args=bar if (first and colorbar) else None)
        first = False
        if dark:
            try:
                sep = mesh.contour([1.0], scalars="psin")
                if sep.n_points:
                    pl.add_mesh(sep, color="#7CFC72", line_width=4, render_lines_as_tubes=True, lighting=False)
            except Exception:
                pass
    for pts, val in swept:
        grid = pv.StructuredGrid(pts[:, :, 0], pts[:, :, 1], pts[:, :, 2])
        grid["v"] = val.ravel(order="F")
        pl.add_mesh(grid, scalars="v", cmap=cmap_surf, clim=[-clim, clim], opacity=op_surf, smooth_shading=True,
                    show_scalar_bar=False, ambient=0.85 if dark else 0.6, diffuse=0.3 if dark else 0.45, specular=0.1,
                    specular_power=20)
    if dark and shell_opacity > 0:
        # a faint shell (outermost closed surface) around the whole torus, for orientation
        idx, th, _, _ = surface_setup(d, 0.999)
        Rs, Zs = np.r_[d["m_r"][idx], d["m_r"][idx[:1]]].astype(float), np.r_[d["m_z"][idx], d["m_z"][idx[:1]]].astype(float)
        ph = np.linspace(0, 2 * np.pi, 181)
        X = Rs[None, :] * np.cos(ph)[:, None]
        Y = Rs[None, :] * np.sin(ph)[:, None]
        Zg = np.broadcast_to(Zs[None, :], X.shape)
        pl.add_mesh(pv.StructuredGrid(X, Y, Zg), color="#cfd6e0", opacity=shell_opacity, smooth_shading=True,
                    ambient=0.3, diffuse=0.6, specular=0.4, specular_power=30)
    # camera: look into the cut from outside and above
    az, el = np.radians(view[0]), np.radians(view[1])
    mid = 0.5 * planes_shown * dphi + np.pi          # opposite the middle of the shown part = the open side
    r0 = float(d["axis"][0])
    dist = 4.3 * r0 / max(zoom, 1e-3)
    direction = np.array([np.cos(mid + az) * np.cos(el), np.sin(mid + az) * np.cos(el), np.sin(el)])
    pl.camera.position = tuple(direction * dist)
    # aim a little below the axis: with a low camera the near cut plane hangs below the torus
    pl.camera.focal_point = (0.0, 0.0, float(d["axis"][1]) - 0.12 * r0)
    pl.camera.up = (0.0, 0.0, 1.0)
    pl.camera.view_angle = 28
    # title: a template with {label}, {rid}, {gstep}, {time_ms}; a font with Greek glyphs (matplotlib's DejaVu Sans)
    text = ("{label}   step {gstep}   t = {time_ms:.3f} ms" if title is None else title).format(label=label, rid=rid, gstep=num["gstep"], time_ms=num["time_ms"])
    font_file = None
    try:
        import os

        import matplotlib

        cand = os.path.join(matplotlib.get_data_path(), "fonts", "ttf", "DejaVuSans.ttf")
        font_file = cand if os.path.exists(cand) else None
    except Exception:
        pass
    if text:
        try:
            pl.add_text(text, position="upper_left", font_size=16, color=fg, font_file=font_file)
        except TypeError:  # older pyvista without font_file
            pl.add_text(text, position="upper_left", font_size=16, color=fg)
    num["title"] = text
    pl.screenshot(out)
    pl.close()
    num["figures"] = [out]
    num["digest"] = [f"{rid} torus: {field} n != 0 at gstep {num['gstep']} (t {num['time_ms']:.4g} ms), {nphi} planes x wedge {wedge}, "
                     f"{100 * num['torus_fraction_shown']:.0f}% of the torus shown, colour range +-{clim:.3g} {UNIT.get(field, '')}"]
    for s in num["surfaces"]:
        c = s["plane_to_plane_correlation"]
        num["digest"].append(f"  surface psi_N {s['psin']} (q {s['q']}, {s['nodes']} nodes): field-aligned interpolation, plane-to-plane correlation "
                             f"{c['chosen']} (opposite sense {c['other']})")
    return num
