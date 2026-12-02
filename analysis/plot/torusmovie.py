"""Torus movie with a camera walk, from a ``torusmovie`` reduction (pyvista + imageio-ffmpeg).

Shots (seconds at ``fps``; every duration is a parameter of ``make``):
  1. intro   top view of the torus with the 3D separatrix (translucent, muted green), first step
  2. descend camera comes down and turns to the working view (azimuth/elevation of ``view``)
  3. fade    the 3D separatrix fades out (may overlap the descent)
  4. grow    the steps play, ``frames_per_step`` frames each, colour range fixed; the camera drifts
             slowly in azimuth (``drift`` degrees) and, over ``zoom_window``, pans toward the right cut
             plane and zooms in; over ``zoom2_window`` it zooms about one fixed point onto the outboard
             midplane, ending moved right to leave room for the HUD; then it stays still while the
             steps keep playing. From ``hud_from`` a board of 1D profiles (heat flow, electron particle
             flow, E x B shear; ``HudPanel``) fades in to the right of the cut plane.
  5. hold    last frame
Same look as the dark still (analysis/reduce/torusrender.py): weak values transparent, translucent
cut planes with the separatrix in green, faint shell. Writes an H.264 mp4 (yuv420p, plays in
PowerPoint and Keynote) and a PNG of the last frame.
"""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path

import numpy as np

_spec = importlib.util.spec_from_file_location("torusrender", Path(__file__).resolve().parents[1] / "reduce" / "torusrender.py")
tr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tr)


def _ease(x):
    x = min(max(x, 0.0), 1.0)
    return x * x * (3 - 2 * x)


def _lerp(a, b, w):
    return a + (b - a) * w


def make(path: str, out_mp4: str, title: str, fps: int = 24, size=(1920, 1080), intro=1.0, descend=(1.0, 6.0),
         fade=(5.0, 7.0), hold=1.0, frames_per_step: int = 4, start_view=(-120.0, 88.0), view=(-30.0, 20.0),
         start_zoom=0.75, zoom=1.15, end_zoom=1.6, zoom_window=(0.41, 0.665), drift=8.0, sep_opacity=0.22,
         sep_color="#5f9e7a", surface_opacity=0.4, fade_level=0.25, plane_opacity=0.8, shell_opacity=0.06, sub=8,
         clim=None, max_frames=None, card=None, card_seconds=5.0, card_fade=1.0, zoom2_window=(0.665, 0.93),
         zoom2_mag=5.0, zoom2_psin=None, zoom2_shift=0.3, zoom2_ramp=0.12,
         hud=None, hud_from=None, hud_fade=1.2, snapshot_at=None, title_keys=None) -> dict:
    """Timing in seconds from the start: intro until ``intro``; camera descent over ``descend`` (start, end);
    separatrix fade over ``fade`` (start, end), which may overlap the descent; then the steps play from
    max(descend end, fade end), ``frames_per_step`` frames each. The zoom toward the right cut plane runs
    over ``zoom_window`` (fractions of the playback); the second zoom (``zoom2_window``) magnifies the
    outboard midplane at psi_N ``zoom2_psin`` ``zoom2_mag`` times, ending with the camera moved right by
    ``zoom2_shift`` half-widths of the frame (room for the HUD). It is a zoom about one fixed point: every
    point of the scene moves straight outward on the screen, no sideways sway; magnification grows
    geometrically at a constant rate, with ``zoom2_ramp`` (fraction of the window) of soft start and stop.
    The camera then stays still while the steps keep playing to the end; ``hold`` seconds of the last
    frame close the movie.

    Defaults that depend on the run: ``zoom2_psin`` None = the psi_N of the strongest turbulence on
    the outboard midplane over the last third of the steps (closed surfaces, 0.3-0.95); ``hud_from``
    None = 1.5 s before the first zoom ends. ``title`` is a template with {time_ms} {gstep} and the
    keys of ``title_keys`` (e.g. label, rid). ``snapshot_at`` (seconds) writes one PNG frame to
    ``out_mp4`` instead of the movie."""
    import pyvista as pv
    from matplotlib.colors import LinearSegmentedColormap

    d = np.load(path)
    steps, times = d["steps"], d["time"]
    nphi, wedge = int(d["nphi"]), int(d["wedge"])
    ntot, planes_shown = nphi * wedge, int(d["planes_shown"])
    dphi = 2 * np.pi / ntot
    R, Z, tri, psin = d["m_r"].astype(float), d["m_z"].astype(float), d["m_tri"], d["m_psin"].astype(float)
    r0, z0 = float(d["axis"][0]), float(d["axis"][1])
    inside = psin < 1.0
    rms = np.sqrt((d["plane_a"][:, inside].astype(float) ** 2).mean(axis=1))
    kref = int(np.argmax(rms))
    if clim is None:
        clim = float(np.percentile(np.abs(np.concatenate([d["plane_a"][kref][inside], d["plane_b"][kref][inside]])), 98.0))

    # flux surfaces: geometry once, field-aligned interpolation per frame
    surfs = []
    for i in range(int(d["n_surfaces"])):
        idx = d[f"s{i}_idx"]
        th = d["theta"][idx].astype(float)
        q = float(d[f"s{i}_q"])
        vals = d[f"s{i}_vals"]                                   # (nt, nphi, nidx)
        s, _ = tr.shift_sign(vals[kref].astype(float), th, q, dphi)
        Rc, Zc = np.r_[R[idx], R[idx[:1]]], np.r_[Z[idx], Z[idx[:1]]]
        thc = np.r_[th, th[0] + 2 * np.pi]
        nj = planes_shown * sub + 1
        phis = np.arange(nj) * dphi / sub
        X = Rc[None, :] * np.cos(phis)[:, None]
        Y = Rc[None, :] * np.sin(phis)[:, None]
        grid = pv.StructuredGrid(X, Y, np.broadcast_to(Zc[None, :], X.shape).copy())
        surfs.append(dict(th=th, thc=thc, q=q, s=s, vals=vals, grid=grid, nj=nj))

    def surf_values(sf, it):
        v = sf["vals"][it].astype(float)
        out = np.empty((sf["nj"], len(sf["thc"])))
        for j in range(sf["nj"]):
            k, m = divmod(j, sub)
            w = m / sub
            a = tr._periodic(sf["th"], v[k % nphi], sf["thc"] - sf["s"] * w * dphi / sf["q"])
            out[j] = a if m == 0 else (1 - w) * a + w * tr._periodic(sf["th"], v[(k + 1) % nphi], sf["thc"] + sf["s"] * (1 - w) * dphi / sf["q"])
        return out.ravel(order="F")

    cmap_surf = LinearSegmentedColormap.from_list("surf", ["#5aa9ff", "#2a78d6", "#0a0a0a", "#eb6834", "#ff9a5a"])
    cmap_plane = LinearSegmentedColormap.from_list("plane", ["#2a78d6", "#7fb1ea", "#d9d6d6", "#f2a27a", "#eb6834"])
    vv = np.linspace(-1, 1, 21)
    op_surf = np.clip((np.abs(vv) - fade_level) / (1 - fade_level), 0, 1) ** 1.3 * surface_opacity

    pl = pv.Plotter(off_screen=True, window_size=list(size))
    pl.set_background("black")
    pl.enable_depth_peeling(number_of_peels=12)
    faces = np.hstack([np.full((len(tri), 1), 3), tri]).astype(np.int64).ravel()
    planes = []
    for k, key in ((0, "plane_a"), (planes_shown, "plane_b")):
        phi = k * dphi
        mesh = pv.PolyData(np.c_[R * np.cos(phi), R * np.sin(phi), Z], faces)
        mesh["v"] = d[key][0].astype(float)
        mesh["psin"] = psin
        pl.add_mesh(mesh, scalars="v", cmap=cmap_plane, clim=[-clim, clim], lighting=False, opacity=plane_opacity,
                    show_scalar_bar=False)
        sep = mesh.contour([1.0], scalars="psin")
        if sep.n_points:
            pl.add_mesh(sep, color="#7CFC72", line_width=4, render_lines_as_tubes=True, lighting=False)
        planes.append((mesh, key, phi))
    for sf in surfs:
        sf["grid"]["v"] = surf_values(sf, 0)
        pl.add_mesh(sf["grid"], scalars="v", cmap=cmap_surf, clim=[-clim, clim], opacity=op_surf, smooth_shading=True,
                    show_scalar_bar=False, ambient=0.85, diffuse=0.3, specular=0.1, specular_power=20)
    # faint shell and the 3D separatrix (the psi_N = 1 contour of the plane rotated about the axis)
    idx_s, _, _, _ = tr.surface_setup(d, 0.999)
    Rs, Zs = np.r_[R[idx_s], R[idx_s[:1]]], np.r_[Z[idx_s], Z[idx_s[:1]]]
    ph = np.linspace(0, 2 * np.pi, 181)
    Xs = Rs[None, :] * np.cos(ph)[:, None]
    pl.add_mesh(pv.StructuredGrid(Xs, Rs[None, :] * np.sin(ph)[:, None], np.broadcast_to(Zs[None, :], Xs.shape).copy()),
                color="#cfd6e0", opacity=shell_opacity, smooth_shading=True, ambient=0.3, diffuse=0.6, specular=0.4)
    # the closed last flux surface only: rotating the full psi_N = 1 contour would also sweep the divertor
    # legs into a skirt below the plasma
    sep3d = pv.StructuredGrid(Xs, Rs[None, :] * np.sin(ph)[:, None], np.broadcast_to(Zs[None, :], Xs.shape).copy())
    # muted green, mostly diffuse: a quiet envelope rather than a glowing one
    sep_actor = pl.add_mesh(sep3d, color=sep_color, opacity=sep_opacity, smooth_shading=True, ambient=0.25, diffuse=0.7,
                            specular=0.1, specular_power=10)

    # camera
    mid = 0.5 * planes_shown * dphi + np.pi
    focal0 = np.array([0.0, 0.0, z0 - 0.12 * r0])

    def direction(az, el):
        az, el = np.radians(az), np.radians(el)
        return np.array([np.cos(mid + az) * np.cos(el), np.sin(mid + az) * np.cos(el), np.sin(el)])

    # right-hand cut plane in the working view: the plane centre with the larger screen-right component
    dview = -direction(*view)
    right = np.cross(dview, [0, 0, 1.0])
    centres = [np.array([r0 * np.cos(phi), r0 * np.sin(phi), z0]) for _, _, phi in planes]
    target = centres[int(np.argmax([c @ right for c in centres]))]
    focal_zoom = 0.3 * focal0 + 0.7 * target
    # second zoom: the outboard midplane of the right cut plane, at psi_N = zoom2_psin (where the
    # turbulence is strongest), magnified zoom2_mag times relative to the working view
    phi_r = planes[int(np.argmax([c @ right for c in centres]))][2]
    mid_nodes = np.where((R > r0) & (np.abs(Z - z0) < 0.03 * r0) & (d["m_region"] == 1))[0]
    if zoom2_psin is None:
        zoom2_psin = strongest_psin(d)
    r_omp = float(R[mid_nodes[np.argmin(np.abs(psin[mid_nodes] - zoom2_psin))]]) if len(mid_nodes) else r0
    focal_zoom2 = np.array([r_omp * np.cos(phi_r), r_omp * np.sin(phi_r), z0])

    def set_camera(az, el, zm, focal, mag=1.0):
        # zm moves the camera (dolly); mag narrows the view angle (lens zoom, no parallax), so the near
        # cut plane does not swell when zooming toward the far one
        pl.camera.position = tuple(direction(az, el) * (4.3 * r0 / zm) + (focal - focal0))
        pl.camera.focal_point = tuple(focal)
        pl.camera.up = (0.0, 0.0, 1.0)
        pl.camera.view_angle = 28.0 / mag

    nt = len(steps)
    t_play = max(descend[1], fade[1])
    n_pre = int(round(t_play * fps))
    n_grow = nt * frames_per_step
    plan = []        # (step index, az, el, dolly, focal, separatrix opacity, lens magnification)
    for f in range(n_pre):
        t = f / fps
        w = _ease((t - descend[0]) / (descend[1] - descend[0]))          # 0 during the intro
        sop = sep_opacity * (1 - _ease((t - fade[0]) / (fade[1] - fade[0])))
        plan.append((0, _lerp(start_view[0], view[0], w), _lerp(start_view[1], view[1], w), _lerp(start_zoom, zoom, w),
                     focal0, sop, 1.0))
    z0f, z1f = (int(round(x * n_grow)) for x in zoom_window)
    z2a, z2b = (int(round(x * n_grow)) for x in (zoom2_window or (1.0, 1.0)))
    # second zoom: camera moved right at the end so the cut plane sits left of centre
    az_end = view[0] + drift
    fwd_end = -direction(az_end, view[1])
    rgt_end = np.cross(fwd_end, [0, 0, 1.0])
    rgt_end /= np.linalg.norm(rgt_end)
    half_w = 4.3 * r0 / zoom * np.tan(np.radians(28.0 / zoom2_mag) / 2) * size[0] / size[1]
    f1, m1 = focal_zoom, end_zoom / zoom
    f2, m2 = focal_zoom2 + rgt_end * zoom2_shift * half_w, float(zoom2_mag)
    # the one point that keeps its screen position while the magnification goes m1 -> m2 and the focal
    # point f1 -> f2 (lens zoom plus translation): focal(m) = P + (f1 - P) m1 / m
    fixed = (m2 * f2 - m1 * f1) / (m2 - m1) if m2 != m1 else f2

    def ramp(u):
        # linear with soft ends: constant speed in the middle, eased over zoom2_ramp at each end
        u = min(max(u, 0.0), 1.0)
        r = max(min(zoom2_ramp, 0.49), 1e-6)
        v = 1.0 / (1.0 - r)                                               # peak speed
        if u < r:
            return 0.5 * v * u * u / r
        if u > 1 - r:
            return 1.0 - 0.5 * v * (1 - u) ** 2 / r
        return 0.5 * v * r + v * (u - r)

    for f in range(n_grow):
        fd = min(f, z1f)                                                  # the drift stops with the zoom
        az = view[0] + drift * fd / max(z1f, 1)
        w = _ease((f - z0f) / max(z1f - z0f, 1))
        focal = focal0 + (focal_zoom - focal0) * w
        mag = _lerp(1.0, m1, w)
        if zoom2_window and f >= z2a:
            mag = m1 * (m2 / m1) ** ramp((f - z2a) / max(z2b - z2a, 1))
            focal = fixed + (f1 - fixed) * m1 / mag
        plan.append((f // frames_per_step, az, view[1], zoom, focal, 0.0, mag))
    plan += [plan[-1]] * int(round(hold * fps))
    if hud_from is None:
        hud_from = (n_pre + z1f) / fps - 1.5
    if max_frames:
        plan = plan[:max_frames]

    hud = dict(hud or {})
    hud_screen, hud_height = hud.pop("screen", (0.58, 0.0)), hud.pop("height", 0.86)
    hud_anchor = hud.pop("anchor_t", None)
    hud_panel = HudPanel(**hud) if hud else None
    if hud_panel:
        # final camera -> world position of the board so that it lands at hud_screen of the last frame
        # the camera the board is laid out for: the last frame, or the frame at anchor_t seconds
        kf = len(plan) - 1 if hud_anchor is None else min(int(round(hud_anchor * fps)), len(plan) - 1)
        it_f, az_f, el_f, zm_f, focal_f, _, mag_f = plan[kf]
        set_camera(az_f, el_f, zm_f, focal_f, mag_f)
        cpos, cfoc = np.array(pl.camera.position), np.array(pl.camera.focal_point)
        fwd = (cfoc - cpos) / np.linalg.norm(cfoc - cpos)
        upv = np.array([0, 0, 1.0]) - fwd[2] * fwd
        upv /= np.linalg.norm(upv)
        rgt = np.cross(fwd, upv)
        dist = float(np.linalg.norm(cfoc - cpos))
        th = np.tan(np.radians(pl.camera.view_angle) / 2)
        asp = size[0] / size[1]
        hud_c = cpos + dist * (fwd + rgt * hud_screen[0] * th * asp + upv * hud_screen[1] * th)
        img0 = hud_panel.image(int(steps[0]))
        hud_h = 2 * dist * th * hud_height
        hud_w = hud_h * img0.shape[1] / img0.shape[0]
        board = pv.PolyData(np.zeros((4, 3)), np.array([4, 0, 1, 2, 3]))
        board.active_texture_coordinates = np.array([[0, 0], [1, 0], [1, 1], [0, 1]], float)
        tex_cache = {}

        def board_texture(g):
            if g not in tex_cache:
                t = pv.Texture(np.ascontiguousarray(hud_panel.image(g)))
                t.interpolate = True
                t.mipmap = True
                tex_cache[g] = t
            return tex_cache[g]

        hw, hh = 0.5 * hud_w, 0.5 * hud_h
        board.points = np.array([hud_c - rgt * hw - upv * hh, hud_c + rgt * hw - upv * hh,
                                 hud_c + rgt * hw + upv * hh, hud_c - rgt * hw + upv * hh])
        board_actor = pl.add_mesh(board, texture=board_texture(int(steps[0])), lighting=False, opacity=1.0)
        board_actor.SetVisibility(False)
    frame_t = [i / fps for i in range(len(plan))]
    if snapshot_at is not None:                 # one frame only: no movie, a PNG with the HUD
        k = min(int(round(snapshot_at * fps)), len(plan) - 1)
        plan, frame_t = [plan[k]], [frame_t[k]]
    else:
        pl.open_movie(out_mp4, framerate=fps, quality=8)
    shown = -1
    for (it, az, el, zm, focal, sop, mag), tf in zip(plan, frame_t):
        if it != shown:
            for mesh, key, _ in planes:
                mesh["v"] = d[key][it].astype(float)
            for sf in surfs:
                sf["grid"]["v"] = surf_values(sf, it)
            pl.add_text(title.format(**(title_keys or {}), time_ms=float(times[it]) * 1e3, gstep=int(steps[it])), position="upper_left",
                        font_size=16, color="white", name="title", font_file=_font())
            shown = it
        sep_actor.prop.opacity = sop
        sep_actor.SetVisibility(sop > 1e-3)
        set_camera(az, el, zm, focal, mag)
        if hud_panel:
            a = _ease((tf - hud_from) / hud_fade)
            board_actor.SetVisibility(a > 0)
            if a > 0:
                board_actor.texture = board_texture(int(steps[it]))
                board_actor.prop.opacity = a
        if snapshot_at is not None:
            pl.screenshot(out_mp4)
            pl.close()
            return {"snapshot": out_mp4, "t_movie_s": tf, "gstep": int(steps[it]), "time_ms": float(times[it]) * 1e3}
        pl.write_frame()
    poster = os.path.splitext(out_mp4)[0] + "_last.png"
    last_img = pl.screenshot(poster, return_img=True)
    if card:
        img = card_image(card, size)
        nf = int(round(card_fade * fps))
        for f in range(nf):                      # cross-fade from the last frame to the card
            w = _ease((f + 1) / nf)
            pl.mwriter.append_data(((1 - w) * last_img[..., :3] + w * img).astype(np.uint8))
        for _ in range(int(round(card_seconds * fps))):
            pl.mwriter.append_data(img)
        import imageio.v3 as iio
        iio.imwrite(os.path.splitext(out_mp4)[0] + "_card.png", img)
    pl.close()
    total = len(plan) + (int(round(card_fade * fps)) + int(round(card_seconds * fps)) if card else 0)
    return {"movie": out_mp4, "poster": poster, "frames": total, "seconds": round(total / fps, 1), "fps": fps,
            "steps": [int(steps[0]), int(steps[-1])], "time_ms": [float(times[0]) * 1e3, float(times[-1]) * 1e3],
            "color_limit": clim, "reference_step": int(steps[kref]), "size": list(size),
            "zoom2_psin": round(float(zoom2_psin), 3), "hud_from_s": round(float(hud_from), 2) if hud_panel else None}


def strongest_psin(d, lo=0.2, hi=0.95, frac=0.85) -> float:
    """psi_N of the strongest turbulence on the outboard midplane of the cut planes: rms of the n != 0 field over
    all steps in 0.02-wide psi_N bins (closed surfaces), centroid of the bins above ``frac`` of the maximum
    (the profile is often flat-topped, so the maximum alone is fragile)."""
    R, Z, psin = d["m_r"].astype(float), d["m_z"].astype(float), d["m_psin"].astype(float)
    r0, z0 = float(d["axis"][0]), float(d["axis"][1])
    sel = np.where((R > r0) & (np.abs(Z - z0) < 0.05 * r0) & (d["m_region"] == 1) & (psin >= lo) & (psin <= hi))[0]
    ms = np.mean([(d[k][:, sel].astype(float) ** 2).mean(axis=0) for k in ("plane_a", "plane_b")], axis=0)
    edges = np.arange(lo, hi + 0.02, 0.02)
    b = np.clip(np.digitize(psin[sel], edges) - 1, 0, len(edges) - 2)
    rms = np.array([np.sqrt(ms[b == i].mean()) if np.any(b == i) else 0.0 for i in range(len(edges) - 1)])
    rms = np.convolve(np.pad(rms, 1, mode="edge"), np.ones(3) / 3, mode="valid")
    w = np.clip(rms - frac * rms.max(), 0.0, None)
    return float(np.sum(w * 0.5 * (edges[:-1] + edges[1:])) / max(w.sum(), 1e-30))


def _font():
    try:
        import matplotlib

        p = os.path.join(matplotlib.get_data_path(), "fonts", "ttf", "DejaVuSans.ttf")
        return p if os.path.exists(p) else None
    except Exception:
        return None


def time_lowpass(path: str, out: str, fc_khz: float = 150.0, taper=(0.97, 1.0), keys=("plane_a", "plane_b")) -> dict:
    """Time low-pass of the cut-plane values outside the separatrix, written to a new npz.

    The SOL (and private region) of a total-f run carries particle noise that changes from one 3D
    output to the next and flickers in a movie; the turbulence inside is slow by comparison. Each
    node's time series is mirrored at both ends (no wrap-around) and multiplied in frequency by a
    Gaussian with half power at ``fc_khz``; the result replaces the raw value with a weight rising
    from 0 at psi_N = taper[0] to 1 at taper[1] (and 1 in the private region). Flux-surface values
    and the closed region are untouched.
    """
    d = dict(np.load(path))
    t = d["time"].astype(float)
    dt = float(np.mean(np.diff(t)))
    psin, reg = d["m_psin"].astype(float), d["m_region"]
    w = np.clip((psin - taper[0]) / (taper[1] - taper[0]), 0.0, 1.0)
    w[reg == 3] = 1.0
    sel = w > 0
    n = len(t)
    f = np.fft.rfftfreq(2 * n, dt)
    H = np.exp(-np.log(2.0) * (f / (fc_khz * 1e3)) ** 2)        # |H|^2 = 1/2 at fc
    H = np.sqrt(H)
    info = {"fc_kHz": fc_khz, "taper": list(taper), "nodes_filtered": int(sel.sum()), "frame_spacing_us": dt * 1e6}
    for key in keys:
        x = d[key][:, sel].astype(float)
        ext = np.concatenate([x, x[::-1]], axis=0)               # mirror: even extension, no jump at the ends
        y = np.fft.irfft(np.fft.rfft(ext, axis=0) * H[:, None], n=2 * n, axis=0)[:n]
        before = np.mean([np.corrcoef(x[i], x[i + 1])[0, 1] for i in range(n - 1)])
        after = np.mean([np.corrcoef(y[i], y[i + 1])[0, 1] for i in range(n - 1)])
        blended = d[key].astype(float)
        blended[:, sel] = (1 - w[sel]) * x + w[sel] * y
        d[key] = blended.astype(np.float32)
        info[key] = {"step_to_step_corr": [round(float(before), 3), round(float(after), 3)],
                     "rms_V": [round(float(np.sqrt((x ** 2).mean())), 3), round(float(np.sqrt((y ** 2).mean())), 3)],
                     "max_abs_V": [round(float(np.abs(x).max()), 2), round(float(np.abs(y).max()), 2)]}
    d["time_lowpass"] = np.array(str(info))
    np.savez_compressed(out, **d)
    return info


def card_image(blocks, size=(1920, 1080)) -> np.ndarray:
    """A black card with centred white text. blocks: list of (lines, scale) groups, separated by space;
    scale 1.0 is the body size, larger for the heading."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    w, h = size
    fig = plt.figure(figsize=(w / 100, h / 100), dpi=100, facecolor="black")
    base = h / 1080 * 30
    heights = [sum(1.45 * base * sc for _ in lines) for lines, sc in blocks]
    gap = 1.6 * base
    total = sum(heights) + gap * (len(blocks) - 1)
    y = (h + total) / 2
    font = _font()
    props = {"fname": font} if font else {}
    from matplotlib.font_manager import FontProperties
    for (lines, sc), hb in zip(blocks, heights):
        for line in lines:
            y -= 1.45 * base * sc
            fig.text(0.5, (y + 0.35 * base * sc) / h, line, ha="center", va="baseline", color="white",
                     fontproperties=FontProperties(size=base * sc * 72 / 100, **props))
        y -= gap
    fig.canvas.draw()
    img = np.asarray(fig.canvas.buffer_rgba())[..., :3].copy()
    plt.close(fig)
    return img


class HudPanel:
    """1D insets vs psi_N shown as a textured board in the 3D scene, stacked top to bottom:
    heat flow through flux surfaces (ion, electron), electron particle flow, and E x B shear.

    basic: path of the run's ``basic`` reduction (oneddiag, analysis/reduce/basic.py); flows are
    n * flux_df * dV/dpsi * wedge_n (analysis/lib/basicdata.py); shear = (R B_p)^2/B |d2<pot00>/dpsi2| at
    the outboard midplane (as in the ``er`` recipe). Every curve is averaged over +-``smooth`` records;
    pot00 is also smoothed in psi before each derivative. The y range of each panel comes from the
    turbulent phase (gstep >= ``g_scale``); the start-up transient is much larger. The shear range is
    set inside psi_N <= ``shear_psi_max``: the separatrix shear layer is a few times larger and runs off
    the top of its panel.
    The board stands to the right of the right cut plane, facing the final camera, so it zooms with
    the scene (see ``make``).
    """

    def __init__(self, basic, smooth=3, psi=(0.3, 1.02), g_scale=1000, shear_smooth=3, shear_psi_max=0.97,
                 panels=("heat", "particle", "shear")):
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
        from analysis.lib.basicdata import Basic, smooth as psmooth

        b = Basic(basic)
        d = b.d
        self.g = b.gstep

        def tsmooth(a):
            k = np.ones(2 * smooth + 1) / (2 * smooth + 1)
            pad = np.pad(a, ((smooth, smooth), (0, 0)), mode="edge")
            return np.array([np.convolve(pad[:, j], k, mode="valid") for j in range(a.shape[1])]).T

        late = self.g >= g_scale
        self.panels = []
        for name in panels:
            if name == "heat":
                x = b.psi
                curves = [(tsmooth(b.flow(s) / 1e6), lab, c)
                          for s, lab, c in (("i", "ion", "#ffc15e"), ("e", "electron", "#7fdbff"))]
                ylabel = "Q [MW]"
            elif name == "particle":
                x = b.psi
                curves = [(tsmooth(b.flow("e", "radial_flux") / 1e20), "electron", "#7fdbff")]
                ylabel = r"$\Gamma_e$ [10$^{20}$/s]"
            elif name == "shear":
                if "od_pot00_1d" not in d or "omp_bp" not in d:
                    continue
                x = d["od_psi00"]
                psim = x * b.psix
                rbp = np.interp(x, d["omp_psin"], d["omp_r"] * d["omp_bp"])
                bb = np.interp(x, d["omp_psin"], d["omp_b"])
                pot = tsmooth(d["od_pot00_1d"])
                w = shear_smooth
                sh = np.array([rbp ** 2 / bb * np.abs(np.gradient(psmooth(np.gradient(psmooth(p, w), psim), w), psim))
                               for p in pot]) / 1e5
                curves = [(sh, None, "#b39ddb")]
                ylabel = r"$\omega_{E\times B}$ [10$^5$/s]"
            else:
                raise ValueError(f"unknown HUD panel {name!r}")
            m = (x >= psi[0]) & (x <= psi[1])
            mr = m & (x <= shear_psi_max) if name == "shear" else m
            top = max(float(np.nanmax(v[late][:, mr])) for v, _, _ in curves)
            bot = min(float(np.nanmin(v[late][:, mr])) for v, _, _ in curves)
            self.panels.append(dict(x=x, m=m, curves=curves, ylabel=ylabel, ymax=1.12 * top,
                                    ymin=min(0.0, 1.12 * bot), ytick=_floor_1sig(top)))
        self.psi_range = psi
        self._cache = {}

    def image(self, gstep, px=(1600, 2560)):
        """RGBA image (transparent background) for the record nearest gstep: x and y axes only, few ticks;
        psi_N tick labels on the bottom panel only."""
        if gstep in self._cache:
            return self._cache[gstep]
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib.font_manager import FontProperties

        k = int(np.argmin(np.abs(self.g - gstep)))
        font = _font()
        u = px[0] / 960                                           # sizes below are for a 960 px wide board
        fp = lambda sz: FontProperties(fname=font, size=sz * u) if font else FontProperties(size=sz * u)
        fig = plt.figure(figsize=(px[0] / 100, px[1] / 100), dpi=100)
        fig.patch.set_alpha(0.0)
        n = len(self.panels)
        bottom, top, gap = 0.07, 0.985, 0.045
        h = (top - bottom - gap * (n - 1)) / n
        for i, p in enumerate(self.panels):
            ax = fig.add_axes([0.2, top - (i + 1) * h - i * gap, 0.76, h])
            ax.set_facecolor((0, 0, 0, 0))
            for v, lab, c in p["curves"]:
                ax.plot(p["x"][p["m"]], v[k, p["m"]], color=c, lw=7.0 * u, label=lab, solid_capstyle="round")
            ax.set_xlim(*self.psi_range)
            ax.set_ylim(p["ymin"], p["ymax"])
            for side in ("top", "right"):
                ax.spines[side].set_visible(False)
            for side in ("left", "bottom"):
                ax.spines[side].set_color((1, 1, 1, 0.85))
                ax.spines[side].set_linewidth(4.0 * u)
            ax.set_xticks([self.psi_range[0], 1.0])
            ax.set_yticks([0, p["ytick"]])
            ax.set_yticklabels(["0", f"{p['ytick']:g}"])
            ax.tick_params(colors="white", width=4 * u, length=14 * u, pad=8 * u)
            for lab in ax.get_xticklabels() + ax.get_yticklabels():
                lab.set_fontproperties(fp(30))
            if i < n - 1:
                ax.tick_params(axis="x", labelbottom=False)
            else:
                ax.set_xlabel(r"$\psi_N$", color="white", fontsize=36 * u, labelpad=-10 * u)
            ax.set_ylabel(p["ylabel"], color="white", fontproperties=fp(30))
            ax.yaxis.set_label_coords(-0.15, 0.5)             # clear of two-digit tick labels
            if any(lab for _, lab, _ in p["curves"]) and len(p["curves"]) > 1:
                leg = ax.legend(loc="upper right", frameon=False, prop=fp(30), handlelength=1.2)
                for line in leg.get_lines():
                    line.set_linewidth(7.0 * u)
                for t, (_, _, c) in zip(leg.get_texts(), p["curves"]):
                    t.set_color(c)
        fig.canvas.draw()
        img = _bleed(np.asarray(fig.canvas.buffer_rgba()).copy())
        plt.close(fig)
        self._cache[gstep] = img
        return img


def _bleed(img):
    """Fill the RGB of transparent pixels with the colour of the nearest drawn ones (pull-push pyramid).

    Mipmapping averages RGB without alpha weighting, so the white RGB matplotlib leaves under a transparent
    background washes thin coloured lines out to grey when the board is small on the screen."""
    a = img[..., 3:4].astype(float) / 255.0
    cs, ws = [img[..., :3].astype(float) * a], [a]
    while min(cs[-1].shape[:2]) > 1:
        c, w = cs[-1], ws[-1]
        h, wd = c.shape[0] + c.shape[0] % 2, c.shape[1] + c.shape[1] % 2
        c = np.pad(c, ((0, h - c.shape[0]), (0, wd - c.shape[1]), (0, 0)))
        w = np.pad(w, ((0, h - w.shape[0]), (0, wd - w.shape[1]), (0, 0)))
        cs.append(c.reshape(h // 2, 2, wd // 2, 2, 3).sum((1, 3)))
        ws.append(w.reshape(h // 2, 2, wd // 2, 2, 1).sum((1, 3)))
    col = cs[-1] / np.maximum(ws[-1], 1e-9)
    for c, w in zip(cs[-2::-1], ws[-2::-1]):
        up = np.repeat(np.repeat(col, 2, 0), 2, 1)[:c.shape[0], :c.shape[1]]
        col = np.where(w > 1e-6, c / np.maximum(w, 1e-9), up)
    out = img.copy()
    out[..., :3] = np.clip(np.where(a > 0, img[..., :3], col), 0, 255).astype(np.uint8)
    return out


def _floor_1sig(v):
    """v rounded down to one significant digit (a tick that stays inside the axis)."""
    if v <= 0:
        return 1.0
    e = 10 ** np.floor(np.log10(v))
    return float(np.floor(v / e) * e)
