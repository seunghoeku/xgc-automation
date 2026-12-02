---
name: xgc-analysis
description: Analyze an XGC simulation with the xgc-analyze recipes instead of writing a script - run state, basic profiles/Er/turbulence, run-to-run comparison, toroidal/poloidal mode structure and physical n, transport by channel from f3d, Er maps and shear, poloidal-plane maps, wall heat load with Eich fit, frequency spectra, variable-by-variable diff of two runs, 3D torus pictures and torus movies for talks. Use whenever the user asks how a run is doing, to look at / analyze / compare / plot results of a simulation id (n720pe, d0123po, ...), for growth rates, dominant mode numbers, heat flux, lambda_q, spectra, a 3D picture or movie of the turbulence, or before writing any reduce_*/plot_* script.
---

# XGC analysis with `xgc-analyze`

One command per question. It finds the run from the `simulation_id`, reduces on
the HPC login node (numpy + adios2), pulls a small npz, draws figures locally
and prints a **text digest**. Run it from the xgc-automation checkout:
`uv run --extra analysis xgc-analyze <recipe> <id>... [options]`.

## Working rules

1. Pick the recipe from the table; do not write a reduce/plot script for
   something a recipe covers. If an option is missing, add it to the recipe
   (`analysis/README.md`, "Adding a recipe"), not to a per-run copy.
2. Answer from the digest and the numbers JSON it names. Open a PNG only when
   the user wants to see it or the digest cannot settle the question.
3. Quote the gstep window with every averaged number. Give `--window LO:HI`
   explicitly for anything that will be reported or compared; the default is
   the last 30 % of the run.
4. `state` first when it is unclear how far a run got; it reads no field data.
5. Finished runs reuse the local reduction (`--refresh` to update); running
   runs are re-reduced each call and only new files are read.
6. After a finding worth keeping, update the record's `ai_note` (`set_ai_note`).

## Recipes

| Question | Command |
|---|---|
| How far, how fast, what output and checkpoints exist | `state <id>...` |
| First look: profiles, Er, turbulence level, n-spectrum, growth, heat/particle flows | `basic <id>` |
| Two or more runs over one window | `compare <id> <id>... --window LO:HI [--label ID=TEXT]` |
| Er in time, zonal part, ExB shear | `er <id>...` |
| Which n grows / dominates, mode structure, physical n of a few-plane run | `modes <id> --window LO:HI` |
| Heat/particle flow by channel (ExB n!=0, n=0, magnetic drift, 3db), total-f safe | `flux <id>... --window LO:HI [--stride 5]` |
| Turbulence in the poloidal plane | `plane <id>... [--steps S1,S2] [--zoom R0,R1,Z0,Z1]` |
| Divertor / wall heat load, lambda_q | `heatload <id> [--window LO:HI]` |
| Frequencies, n-f dispersion, propagation direction | `freq <id> --window LO:HI [--stride N]` |
| Why do two runs differ: which variables, by how much | `bpdiff <idA> <idB> [--step N]` |
| 3D picture of the turbulence on a cut-away torus | `torus <id> [--step N]` |
| Torus movie for a talk (camera walk, zoom, 1D HUD, credits) | `movie <id> [--label ID=TEXT] [--credits YAML] [--preview S1,S2]` (needs `--extra analysis3d`) |

`xgc-analyze <recipe> -h` lists the options; `analysis/README.md` has the
definitions (temperature, flows, Er, amplitudes, remap, PSD normalisation) and
where files go. Read that file only when a definition or location is needed.

## Traps the recipes already handle (do not redo by hand)

- Total-f moments are `*_df_1d`; the oneddiag df fluxes omit the f0 background,
  so channel splits come from `flux` (f3d), not from oneddiag.
- With few toroidal planes the plane-FFT n is aliased: report the `modes`
  "physical n", not the plane-FFT harmonic.
- Restart overlaps are removed (last record per gstep); `freq` flags a window
  whose sampling is not uniform because a restart shifted the output steps.
- Large runs: use `--stride` (`modes`, `flux`, `freq`, `basic`) rather than
  reading thousands of 0.5-1 GB files; say so when reporting.

## When no recipe fits

Look for a precedent before writing new code: case-specific scripts are in
`analysis/cases/` and, per run, in the catalog under
`runs/<class>/<run_id>/summaries/`. A one-off stays a one-off; something asked
for the second time becomes a recipe or an option. Remote placement rules
(login node up to six hours for file-access-dominant work) are in
`docs/data-analysis.md`.
