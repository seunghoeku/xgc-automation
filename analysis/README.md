# XGC analysis recipes

Before writing an analysis script, look here. A recipe is one command; it
finds the run from its `simulation_id`, reduces on the HPC machine, pulls a
small npz, draws the figures and prints a text digest.

**Read the digest (and the numbers JSON) first; open a PNG only when the
digest is not enough.** Do not copy a recipe into a per-run script: add an
option here instead.

## Which recipe

| Question | Command | Reads |
|---|---|---|
| How far did it get, how fast, what output exists | `xgc-analyze state <id>...` | no field data |
| First look at one run: profiles, E_r, turbulence level, n-spectrum, growth, heat/particle flows | `xgc-analyze basic <id>` | oneddiag, 3d |
| Two or more runs over the same window | `xgc-analyze compare <id> <id>... --window LO:HI` | basic reductions |
| E_r in time: map at the outboard midplane, zonal part, band traces, ExB shear | `xgc-analyze er <id>...` | basic reductions |
| Which n is growing / dominant, mode structure, (n, m) spectrum, physical n of a few-plane run | `xgc-analyze modes <id> --window LO:HI` | 3d (dpot, apars) |
| Transport by channel (ExB n!=0, ExB n=0, magnetic drift, 3db), total-f safe | `xgc-analyze flux <id>... --window LO:HI` | f3d |
| What does the turbulence look like in the poloidal plane | `xgc-analyze plane <id>... [--steps S1,S2] [--zoom R0,R1,Z0,Z1]` | 3d at those steps |
| Wall / divertor heat load: power by species, q_par at each strike point, Eich lambda_q and S | `xgc-analyze heatload <id> [--window LO:HI]` | heatdiag2 |
| Frequencies on flux surfaces, n-f map at the outboard midplane, propagation direction | `xgc-analyze freq <id> --window LO:HI [--stride N]` | 3d in the window |
| Which variables differ between two runs, and by how much | `xgc-analyze bpdiff <idA> <idB> [--step N] [--files F1,F2]` | non-step bp files |
| One 3D picture of the turbulence on a cut-away torus (slides) | `xgc-analyze torus <id> [--step N] [--view AZ,EL] [--title T]` | one 3d file |
| A torus movie for a talk: growth, zoom, 1D HUD, credit card | `uv run --extra analysis3d xgc-analyze movie <id> [--label ID=TEXT] [--credits YAML]` | 3d in the step range, basic |

`torus` and `movie` draw with pyvista (`uv sync --extra analysis3d`); `torus`
renders on the machine when it has `analysis.render_python`, `movie` renders here.
`xgc-analyze list` prints the same list; `xgc-analyze <recipe> -h` the options.
`er`, `flux`, `plane` and `compare` take several ids and overlay them; `basic`,
`modes`, `heatload` and `freq` treat each id separately. `state` and `bpdiff`
only print (no figures, nothing stored). Case-specific scripts that are not
recipes are in `analysis/cases/`; one-offs of the past are in the catalog under
`runs/*/<run_id>/summaries/`.

## Options that matter

- `--window LO:HI`: gstep range of every average. Default: last 30 % of the
  range all runs cover. State the window when quoting a number.
- `--pstep N` (compare): step of the profile panels; default the window end.
- `--label ID=TEXT` (compare): legend text, e.g. `--label n720pe=PT`.
- `--refresh`: re-reduce a finished run (only new 3D files are read).
  Running runs are refreshed on every call; finished ones use the local npz.
- `--force`: ignore the remote cache. `--offline`: no ssh.
- `--replot`: redo figures/numbers that already exist for the same step and window.
- `--stride N`: every N-th 3D / f3d file, for runs with thousands of them
  (`flux --stride 5` is usually enough for a window mean).
- `freq --fmax KHZ`: plot only up to that frequency (figures; the numbers keep
  the full range).
- `modes --surfaces`, `flux --psi LO:HI`, `plane --field/--plane/--count`: see `-h`.
- `--machine`, `--remote-dir`: for a directory the catalog does not know.

## Movie (`movie`)

Defaults make a 16:9, 24 fps H.264 mp4 that plays in PowerPoint and Keynote. Shots: top view
with the 3D separatrix (0-1 s), camera descends (1-6 s) while the separatrix fades (5-7 s), the
steps play at 4 frames each, the camera pans to the right cut plane and zooms, then zooms about
one fixed point onto the outboard midplane at the psi_N of the strongest turbulence (no sideways
sway), holds still while time runs on; the HUD (heat flow ion/electron, electron particle flow,
ExB shear vs psi_N; from the basic reduction) fades in 1.5 s before the first zoom ends; last
frame 1 s, then a 1 s cross-fade to the credit card (`--credits`, 5 s).

- Step range: from where the n != 0 potential reaches 5 % of its maximum (the growth becomes
  visible) to the last 3D file; at most `--max-steps` 160 files (the stride is raised). Another
  `--max-steps` for the same range needs `--refresh`.
- `--lowpass 150`: Gaussian time low-pass (kHz) of the cut planes outside the separatrix, tapered
  in over psi_N 0.97-1.0; total-f SOL noise otherwise flickers from frame to frame. 0 = off.
- `--preview 20,28`: single PNG frames at those movie times, to check framing in seconds.
- `--label ID='TCV #69271'` fills `{label}` of the title; `--zoom-psin`, `--hud-from`,
  `--frames-per-step`, `--size` override the automatic choices.
- Credits: YAML list of `{lines: [...], scale: S}`; example `analysis/cases/n716pe_movie_credits.yaml`.
  The n716pe movie: `movie n716pe --steps 500:1800 --label "n716pe=TCV #69271" --zoom-psin 0.4
  --credits analysis/cases/n716pe_movie_credits.yaml`.

## Where things go

| What | Where |
|---|---|
| reducer copy + npz cache on the machine | `<remote_run_dir>/analysis/xgc_analyze/` |
| npz, PNG | data directory, `runs/<class>/<first run_id>/summaries/` |
| numbers JSON (with digest, command, commit) | catalog, same relative path; committed by the tool |

Names: `<id>_<recipe>[_args].npz`, `<id>_movie_gLO-HI[_name].mp4` (+ `_last.png`, `_card.png`), `<id>_basic_g<last gstep>[_wLO-HI]*.png|json`,
`<id>_modes_wLO-HI*`, and `cmp_|er_|flux_|plane_<id>_<id>...` under the first id.

## Definitions (fixed in `lib/basicdata.py`; do not re-derive)

- Total-f moments are the `*_df_1d` group. T = 2/3 (perp_temperature +
  parallel_mean_en), no mean-flow correction.
- Flow through a surface = n * flux_df * dV/dpsi * wedge_n (W or 1/s), the
  xgc_reader `heat_flux_all` definition. The oneddiag df fluxes omit the f0
  background: do not split total-f channels with them (use f3d).
- E_r = -R B_p d<pot00>/dpsi at the outboard midplane, window mean, lightly
  smoothed; "dia" is grad p_i / (e n_i).
- Amplitude = e * rms(dphi, n != 0) / T_e per psi_N bin. Band spectrum: closed
  surfaces within +-0.02 of psi_N 0.85 and 0.95, n = k * wedge_n. With few
  planes higher n alias into the resolved ones.
- Growth = steepest straight stretch (R^2 >= 0.97, >= 15 outputs) of
  ln|dphi| (n != 0) before its maximum.
- `modes`: harmonic amplitudes are peak amplitudes (rfft doubled), volume-rms
  over closed + SOL nodes. Physical n: each (n_alias, m) on a surface goes to
  the nearest field-aligned sideband, p = round((m/q - n_alias)/(wedge*nphi)),
  n_true = |n_alias + wedge*nphi*p|. Quote n_true, not the plane-FFT n.
- `flux`: line-integral surface average (dl/B_p) times V' = 2 pi sum dl/B_p,
  f0 + df summed; closed surfaces only. Its ExB n!=0 part agrees with the
  oneddiag ExB flow; the total differs by the f0 part oneddiag omits.
- `er` map: E_r = -d pot0/dR on the outboard-midplane chord (3D cadence);
  zonal part = E_r minus a +-1 cm running mean; shear = (R B_p)^2/B |d2<phi>/dpsi2|.
- `heatload`: q_surf = power / (2 pi R ds); q_par = q_surf / cos(strike_angle)
  where cos > 5e-3; distance mapped to the outer midplane with xgc.bfieldm.bp;
  Eich fit over -10..40 mm; a strike point is where the wall crosses psi_N = 1.
- `freq`: linear detrend, Hann window, one-sided PSD with sum(p) df = variance,
  averaged over planes and the nodes of each surface half (split at R_axis).
  n-f maps: for n > 0, f > 0 moves toward -phi, f < 0 toward +phi. Resolution
  1/(window duration), Nyquist 1/(2 x sample spacing).
- Restart overlaps are removed by keeping the last record per gstep.

## Layout

| Path | Runs on | Needs |
|---|---|---|
| `reduce/*.py`, `reduce/xgcred.py` | HPC login node | numpy, adios2 (no XGC_reader) |
| `lib/`, `plot/` | local | numpy, matplotlib (`uv sync --extra analysis`) |
| `tools/analysis_runner.py` | local | the `xgc-analyze` entry point |

The remote Python is `analysis.python` of the machine in `machines.local.yaml`.

## Adding a recipe

1. `reduce/<name>.py`: `<run_dir> <out.npz>` arguments, end with
   `xgcred.finish(...)`, file-access dominant, npz well under 400 MB.
2. `plot/<name>.py`: `make(...)` returning a dict with `figures` and `digest`.
3. Register it in `RECIPES` and add a `run_<name>` in `tools/analysis_runner.py`
   (and a row in `.claude/skills/xgc-analysis/SKILL.md`).
4. Add one row to the table above and a test in `tests/test_analysis_runner.py`.
