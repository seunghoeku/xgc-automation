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

`xgc-analyze list` prints the same list; `xgc-analyze <recipe> -h` the options.
Planned, not built yet: `modes`, `flux` (f3d, f0 + df), `er`, `plane`, `freq`,
`heatload`, `bpdiff`. Until then the one-off scripts are in the catalog under
`runs/*/<run_id>/summaries/` and case-specific ones in `analysis/*.py`.

## Options that matter

- `--window LO:HI`: gstep range of every average. Default: last 30 % of the
  range all runs cover. State the window when quoting a number.
- `--pstep N` (compare): step of the profile panels; default the window end.
- `--label ID=TEXT` (compare): legend text, e.g. `--label n720pe=PT`.
- `--refresh`: re-reduce a finished run (only new 3D files are read).
  Running runs are refreshed on every call; finished ones use the local npz.
- `--force`: ignore the remote cache. `--offline`: no ssh.
- `--replot`: redo figures/numbers that already exist for the same step and window.
- `--stride N`: every N-th 3D file, for runs with thousands of them.
- `--machine`, `--remote-dir`: for a directory the catalog does not know.

## Where things go

| What | Where |
|---|---|
| reducer copy + npz cache on the machine | `<remote_run_dir>/analysis/xgc_analyze/` |
| npz, PNG | data directory, `runs/<class>/<first run_id>/summaries/` |
| numbers JSON (with digest, command, commit) | catalog, same relative path; committed by the tool |

Names: `<id>_basic.npz`, `<id>_basic_g<last gstep>[_wLO-HI]*.png|json`,
`cmp_<id>_<id>_wLO-HI*.png|json` (under the first id).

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
3. Register it in `RECIPES` and add a `run_<name>` in `tools/analysis_runner.py`.
4. Add one row to the table above and a test in `tests/test_analysis_runner.py`.
