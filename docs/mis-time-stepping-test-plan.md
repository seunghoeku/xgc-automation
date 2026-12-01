# MIS_KW3 time-stepping test plan

Campaign plan for validating the selectable outer time integrator in XGC-Devel branch
`mis_time_stepping` (worktree `~/Documents/git/XGC-Devel-mis`, commit 2c0a1ddde + upstream merge
21aa8e52a): `sml_time_stepping_scheme='Midpoint'` (the original RK2 predictor-corrector, default)
versus `'MIS_KW3'` (three-stage, third-order multirate infinitesimal step scheme). Two questions:

1. **Correctness.** Same physics (growth rates, frequencies, saturation levels), the expected
   convergence order in `sml_dt`, no new instability, no conservation drift.
2. **Cost.** How much wall-clock per step changes, and whether a larger `sml_dt` becomes stable.

The campaign goes from the simplest, cheapest physics to the most expensive, and every phase must
pass before the next starts. All runs get `kind="dev"` simulation IDs (`d0xxx<machine>`) through
`plan_simulation_id` / `reserve_simulation_id`, inputs come from `stage_simulation_case` +
`plan_input`, and nothing is submitted without the node count / wall time being shown and approved.

## What the scheme changes, so the expectations are right

| Quantity per time step | Midpoint | MIS_KW3 | Note |
|---|---|---|---|
| Field solves | 2 | 3 | Poisson (+Ampere) cost up 1.5x |
| Ion RK4 steps | 2 (dt/2, dt) | 3 (dt/3, 5dt/12, dt/4) | ion push cost up 1.5x |
| Electron RK4 sub-steps | 3·ncycle_half | 2·ncycle_half | electron push cost down to 2/3 |
| Particle shift / sort | 2 | 3 | communication up 1.5x |
| Ion phase0 backup/restore + electron backup copy | yes | none | memory and copy traffic down |
| Formal order of field-particle coupling | 2 | 3 (to be verified) | linear-additive MRI theory, E enters nonlinearly |
| Imaginary-axis stability of the slow method | marginal (RK2) | up to |z|≤√3 (3-stage RK3) | may allow larger dt with kinetic electrons |

So: **ion-only runs are expected to be slower with MIS_KW3** (about 1.3-1.5x per step); they are
for correctness and order only. The cost benefit appears only when the electron push dominates
(phases 2-4). The dt-stability benefit, if any, appears with kinetic electrons (ω_H-type modes).

Input constraints for MIS_KW3 (enforced by the code): `sml_3db_on=.false.`,
`sml_em_dasdt_hypvis=.false.`, no split-weight scheme, `sml_sheath_mode` ≠ 2. Electron
`sml_ncycle_half` should be a multiple of 6 so that the stage sub-step counts
(ncycles/3, 5·ncycles/12, ncycles/4) are integers; otherwise the counts are rounded and a warning
is printed. Use `sml_ncycle_half = 6, 12 or 30`.

## Metrics and how to get them

- **Growth rate γ and frequency ω** of the single unstable toroidal mode:
  `analysis/cases/linear_growth_rate.py <run_dir> --n <n> --psi <lo> <hi> --out result.json`
  (uses `xgc.3d.*.bp`; fit window via `--fit`). CI references: ITG_core_deltaf γ=0.574e5 1/s
  (±2.5 %), ecbc_low_beta_n6 γ=0.41e5 1/s (±5 %).
- **Time-step convergence order.** For a fixed case run `sml_dt = h, h/2, h/4` with
  `sml_mstep` scaled so the final time is identical and the output cadence lands on the same
  times. Error measure: `E(h) = ||A_h(t) - A_{h/4}(t)||` over the common output times for the
  mode amplitude A(t) (and for γ itself). Order = log2(E(h)/E(h/2)). Expect ≈2 for Midpoint,
  ≈3 for MIS_KW3 until the PIC noise floor is reached. Particle noise must be identical between
  the two schemes at a given h: same `ptl_num_per_vertex`, same seed (`sml_rng_seed` fixed).
- **Stability limit in dt.** Scan `sml_dt` upward by factors of 1.5 from the baseline until the
  run blows up (NaN, exponential growth of total particle weight, or γ far off); record the last
  stable dt for each scheme. Three to five short runs per scheme.
- **Conservation.** From `xgc.oneddiag.bp` / `xgc.volumes`: total weight, energy and particle
  number drift over the run; compare the two schemes at the same dt.
- **Timing.** GPTL timing output of the run (`xgc.timing*` / camtimers file): `MAIN_LOOP`,
  `SOLVE_FOR_FIELDS`, `ipc1:PUSHE`+`ipc2:PUSHE`+`ipc3:PUSHE`, `ipcN:PUSHI`, `SHIFT`, `PUSH_AS`,
  `F_SOURCE`. Report seconds per step and the fraction per component. Expected: electron push
  time ratio MIS/Midpoint ≈ 0.67, field solve ratio ≈ 1.5, shift ratio ≈ 1.5.
  A small script `analysis/cases/timing_compare.py <run_dir_a> <run_dir_b>` is to be written in this
  repository (parse the GPTL table, print the per-timer ratio).
- **EM only.** The `Ah/As` ratio printed by `print_Ah_As_ratio` at every pullback (grep the
  stdout); with `sml_pullback_every_stage=.true.` it should be a factor of a few smaller than with
  the default once-per-step pullback.

Every comparison pair uses the same executable build, the same node count and the same input
except `sml_time_stepping_scheme` (and, where stated, `sml_dt`/`sml_mstep`).

## Phase 0: local, no allocation (done / to finish before any submission)

- Done: unit tests of the stage table (KW3 order conditions), 69/69 ctest on macOS, the MIS_KW3
  mini-app test completing 2 steps with valid particles.
- To do on each target machine after building the branch (follow the `xgc-build` skill, then
  update `machines.local.yaml` `<machine>.xgc.exe/.commit/.build`): `xgc --dryrun` of every staged
  input of phases 1-3 with both scheme values. The MIS inputs must also be rejected correctly when
  one of the unsupported options is set (quick negative test with `sml_sheath_mode=2`).

## Phase 1: ion-only linear ITG (adiabatic electrons) — correctness and order

Case: `XGC-Examples/ITG_core_deltaf` (register it in `kb/cases/` first; it is the xgc-es CI case).
ReducedDeltaF ions, `sml_electron_on=.false.`, n=24 single mode, `sml_dt=0.005`, `sml_mstep=400`,
`sml_f_source_period=10`, collisions off, 8 planes. Machine: stellar (where CI runs it) or
Perlmutter CPU; one node, minutes per run (confirm with `plan_job`).

| Run | Scheme | dt (transit) | mstep | Purpose |
|---|---|---|---|---|
| 1a | Midpoint | 0.005 | 400 | reference, γ against CI value |
| 1b | MIS_KW3 | 0.005 | 400 | same γ, ω within the CI tolerance; timing ratio |
| 1c/1d | both | 0.0025 | 800 | convergence |
| 1e/1f | both | 0.00125 | 1600 | convergence (reference solution for the error norm) |
| 1g.. | both | 0.0075, 0.011, 0.017 | scaled | dt stability limit (ion-only, so no ω_H; tests the 3-stage stability region on the ion dynamics) |

Pass criteria: γ and ω of 1b within the CI tolerance of 1a; convergence order ≥2 for Midpoint and
clearly higher for MIS_KW3 (≥2.5) before the noise floor; no conservation drift larger than
Midpoint's; MIS_KW3 step time about 1.3-1.5x Midpoint (this is expected, not a failure).

## Phase 2: electrostatic kinetic electrons, linear — first cost measurement and ω_H

Case: `ecbc` (kb baseline, stellar, 64 ranks / 1 node; ES delta-f, kinetic ReducedDeltaF
electrons and ions, n=6, `sml_dt=2e-4`, 8 planes). Set `sml_ncycle_half=12` in both schemes so the
stage sub-step counts are 8/10/6. Shorten to `sml_mstep` ≈ 2000 (linear phase only; adjust after
1a-style trial so the fit window is exponential).

| Run | Scheme | Variation | Purpose |
|---|---|---|---|
| 2a/2b | both | baseline | γ, ω of n=6; PUSHE time ratio (expect ≈0.67), total step ratio |
| 2c-2f | both | dt/2, dt/4 | convergence order with kinetic electrons |
| 2g.. | both | dt×1.5, ×2.25, ×3.4 | ω_H stability limit; the main physics question of this phase |
| 2h | both | `sml_ncycle_half=30` | check that the electron sub-step count does not change the conclusions |

Pass criteria: same as phase 1 for γ/ω/order; measured total step-time ratio reported with its
breakdown; the stable-dt ratio MIS/Midpoint recorded (a ratio > 1 is the hoped-for result, = 1 is
acceptable, < 1 is a stop-and-investigate result).

## Phase 3: electromagnetic linear (mixed variable, IdealMHD pullback)

Case: `ecbc-low-beta-n6-ci` (kb baseline, polaris; `sml_dt=2e-4`, `sml_ncycle_half=4` →
set 6 so the stage counts are 4/5/3; CI reference γ=0.41e5 over steps 5000-9000, so plan
`sml_mstep=9000` for the reference pair and shorter for the scans). Then `XGC-Examples/ecbc_high_beta`
(KBM regime, `sml_ncycle_half=2` → set 6, `sml_dt=1e-4`) as the harder EM case.

| Run | Scheme | Variation | Purpose |
|---|---|---|---|
| 3a/3b | both | baseline | γ within the 5 % CI tolerance; timing with PUSH_AS and Ampere included |
| 3c | MIS_KW3 | `sml_pullback_every_stage=.true.` | Ah/As ratio vs 3b; γ unchanged |
| 3d-3g | both | dt/2, dt/4 | convergence order in EM |
| 3h.. | both | dt×1.5, ×2.25 | stability limit in EM |
| 3i/3j | both | ecbc_high_beta baseline | KBM γ agreement; timing |

Pass criteria: γ agreement within tolerance for both ECBC cases; every-stage pullback reduces Ah/As
without changing γ; order and stability results consistent with phase 2.

## Phase 4: nonlinear turbulence at production scale — the cost number that matters

Only after phases 1-3 pass. Two options, in order of cost:

- 4a: `dadt-ecbc-em` (polaris, TotalF, EM, 16 planes, 128 ranks, `sml_dt=1.2e-4`; set
  `sml_ncycle_half` to a multiple of 6). Run both schemes for ~1000 steps from the same start.
  Compare: time per step and its breakdown; heat-flux and δφ RMS time traces in the saturated
  phase (statistical agreement, not pointwise); Ah/As ratio; weight growth. This is also the
  natural place to later plug in the NN dA_s/dt predictor, since the diag_dadt_nn_input_on
  diagnostic is already in this case.
- 4b (optional): `tcv-nt-es-turb` (perlmutter, ES TotalF edge with sheath mode 1, 512 ranks,
  1000 steps ≈ 2.5 h). Sheath mode 1 and collisions-off are MIS-compatible. Compare step time and
  saturated turbulence statistics. Expensive; do only if 4a is clean and the speedup is material.

Pass criteria: no qualitative change of the saturated state; step-time ratio reported with the
breakdown; a recommendation on when MIS_KW3 is worth enabling (electron-push fraction above a
threshold) and what `sml_dt` increase, if any, it buys.

## Stop conditions

Stop and go back to the code if any of these happens: a MIS_KW3 run is unstable where Midpoint is
stable at the same dt; γ differs by more than the tolerance while Midpoint matches; conservation
drift grows with stage count; the convergence order of MIS_KW3 is not above Midpoint's before the
noise floor; or the electron push time ratio is far from 0.67 (would indicate the stage sub-step
split is not what was intended).

## Bookkeeping

- Register `ITG_core_deltaf` and `ecbc_high_beta` as kb cases before use (the other cases exist).
- Each run: dev simulation ID, catalog record with `sml_time_stepping_scheme`, `sml_dt`,
  `sml_ncycle_half`, executable commit (branch `mis_time_stepping`), timing summary and the
  `result.json` of the growth-rate analysis attached.
- A results table per phase goes into this document under a "Results" heading when available.

## Changes to the plan made while running it (2026-10-31)

- **Phase 2 case.** `ecbc` (ES, ReducedDeltaF kinetic electrons) uses the split-weight scheme, which MIS_KW3
  rejects. Phase 2 uses `xgc1example-stellarai` instead (ES, total-f kinetic electrons, `sml_ncycle_half=30`,
  sources on) with `ptl_num=100000`, `col_mode=0`, 100 steps, so the electron push dominates. It has no
  linear growth rate: correctness is checked by the dpot RMS history, and kinetic-electron growth rates come
  from the EM ECBC case of phase 3.
- **Phase 2 dt scan.** `sml_ncycle_half` is scaled with `sml_dt` (30, 60, 120, 240 for dt x1, x2, x4, x8)
  so the electron orbit sub-step stays fixed and only the field-update interval grows.
- **Phase 3 case.** `ecbc-low-beta-n6-restart8000-stellarai`: the xgc-eem CI setup (restart from the CI
  step-8000 checkpoint, 1000 steps), `diag_3d_period=20` for the scheme comparison, plus a MIS_KW3 run with
  `sml_pullback_every_stage=.true.`.
- **Bugs found and fixed on the branch by the first runs.** (1) The Fortran `&sml_param` read aborted on the
  two new inputs (job 8617) -> declared in `inputs_unused_in_fortran.F90` (b083efda7). (2) Ions were never
  pushed in MIS_KW3 because `lround(dt_fraction*1)` is 0 for 1/3, 5/12, 1/4 (jobs 8618/8620 cancelled) ->
  at least one sub-step per stage, unit-tested (b90025162).

## Results

Machine stellarai, branch `mis_time_stepping` b90025162 (Midpoint runs d0143sa/d0145sa used 2b52c77f3 and
b083efda7, which do not differ for Midpoint). Layout 12 ranks x 8 threads per node.

### Phase 1: ion-only ITG (itg-core-deltaf-stellarai, 2 nodes, 300 steps)

| Run | Scheme | gamma CI script (1/s) | gamma mode fit (1/s) | f (kHz) | s/step |
|---|---|---|---|---|---|
| d0143sa | Midpoint | 5.789e4 (PASSED, +0.9 % vs 5.74e4) | 5.806e4 | -22.56 | 2.68 |
| d0144sa | MIS_KW3 | 5.720e4 (PASSED, -0.3 %) | 5.722e4 | -22.60 | 3.87 |

Timing ratio MIS/Midpoint: main loop 1.44, field solve 1.52, ion push 1.43 (each stage costs as much as a
Midpoint stage), shift 1.38, stage-field combination 0.002 s/step. dt-convergence runs d0147-d0150 pending.

### Phase 2: ES kinetic electrons (xgc1example-stellarai, 1 node, 100 steps)

| Timer (s/step) | Midpoint d0145sa | MIS_KW3 d0146sa | ratio |
|---|---|---|---|
| main loop | 17.61 | 13.08 | 0.74 |
| electron push (all stages) | 15.51 | 10.30 | 0.66 |
| ion push (all stages) | 0.56 | 0.79 | 1.40 |
| field solve | 0.40 | 0.60 | 1.51 |
| shift | 1.07 | 1.16 | 1.09 |

dpot RMS history agrees within 0.2 % over the 100 steps (e.g. step 91: 58.32 vs 58.32). dt stability scan
d0154-d0159 pending.

### Phase 3: EM linear (ecbc-low-beta-n6-restart8000-stellarai, 2 nodes, steps 8001-9000)

| Run | Scheme | gamma dpot n=6 (1/s) | f (kHz) | gamma apars (1/s) | CI script (100-step cadence) | Ah/As median | s/step |
|---|---|---|---|---|---|---|---|
| d0151sa | Midpoint | 4.278e4 | -19.23 | 4.461e4 | 4.292e4 PASSED | 4.83e-2 | 2.32 |
| d0152sa | MIS_KW3 | 4.277e4 | -19.24 | 4.465e4 | 4.295e4 PASSED | 4.83e-2 | 2.32 |
| d0153sa | MIS_KW3 + pullback every stage | 4.164e4 (-2.6 %) | -19.35 | 4.375e4 (-2.0 %) | - | 1.45e-2 | 2.40 |

Mode fits use only the files written after the restart (steps 8020-9000, every 20 steps). The CI script on all
files reports 4.34e4 for both schemes and fails the 5 % tolerance because the denser late output (period 20 instead
of 100) shifts its least-squares fit; restricted to the CI cadence both pass.
With `sml_ncycle_half=4` the electron push is too small a share for MIS_KW3 to gain: electron push x0.68, ion push
x1.48, field solve x1.41, shift x1.41, main loop x1.00. Pullback every stage reduces Ah/As by 3.3x as intended but
shifts gamma by 2-2.6 % (the combined A_s seen by the particles no longer matches the partition the weights were
pulled back to); not usable as is.

### Design limitation found: frozen ion fields

In XGC1 the ion push gathers the gyroaveraged field once at the start of each push kernel and keeps it for the RK4
step (`FieldAlignedLocalFields` GyroKin specialization; an intermediate RK position may leave the rank's toroidal
sector). With Midpoint the full-step push gathers at the end point of the half step, which is the midpoint rule.
With MIS_KW3 each stage gathers at its own start position, so over a stage the ion sees a field frozen in space:
first order in the stage length. Electrons gather at every RK4 sub-step and are not affected. This shows up in the
phase-1 ion-only gamma, which converges more slowly in dt with MIS_KW3 than with Midpoint.

### Phase 1 dt scan: MIS_KW3 is unstable for the ion-only ITG at 2x the base dt

Same end time, `diag` every step for dt>=0.01; gamma from `linear_growth_rate.py --n 24` (last 40 % of the record).

| dt (transit) | Midpoint gamma (1/s) | f (kHz) | MIS_KW3 gamma (1/s) | f (kHz) |
|---|---|---|---|---|
| 0.04 (x8) | 5.122e4 (stable, -12 %) | -23.20 | blow-up (amplitude 3e4) | +39.6 |
| 0.02 (x4) | 5.792e4 | -22.65 | blow-up | -14.6 |
| 0.01 (x2) | 5.818e4 | -22.58 | blow-up: numerical growth 1.1e6 1/s from step 10, saturates by step 50 | +13.6 |
| 0.005 (base) | 5.806e4 | -22.56 | 5.722e4 | -22.60 |
| 0.0025 | 5.800e4 | -22.55 | 5.776e4 | -22.59 |
| 0.00125 | 5.7997e4 | -22.55 | (d0150sa running) | |

Midpoint converges quickly (|dgamma| 62 1/s at the base dt) and stays stable to dt x8. MIS_KW3 has a larger error
at the base dt (|dgamma| 540 1/s vs its dt/2 run) and a stability limit between 1x and 2x the base dt. A toy model of
a spatially uniform collective oscillation driven by stage-start field solves is *more* stable with the MIS_KW3 stage
structure than with Midpoint, so the time extrapolation with negative weights is not the cause by itself. The likely
cause is the frozen ion field: MIS theory needs the slow forcing evaluated at each stage state (the field at the ion
position of stage j), but the combined field is taken at the current ion position and frozen over the stage, a first
order error per stage for ions streaming and drifting through the n=24 structure. To be confirmed.

### Phase 1 fine-dt convergence (n=24 gamma, reference = dt/4 run of the same scheme)

| dt | Midpoint gamma (1/s) | MIS_KW3 gamma (1/s) | MIS_MID2 gamma (1/s) |
|---|---|---|---|
| 0.005 | 5.8059e4 | 5.7216e4 | 5.7468e4 |
| 0.0025 | 5.8001e4 | 5.7755e4 | - |
| 0.00125 | 5.7997e4 | 5.7881e4 | - |
| 0.01 (x2) | 5.8185e4 | unstable | unstable (2.5e5) |
| 0.02 (x4) | 5.7922e4 | unstable | unstable (2.0e5) |

MIS_KW3 converges toward the Midpoint value with observed order 1.7 (ln A error) to 2.4 (gamma), not 3, and its error
is about 10x Midpoint's at every dt. MIS_MID2 (diagnostic: Midpoint's stage times and midpoint weights, but continuing
forward with 2*E2 - E1 instead of restarting from t_n) is also unstable at dt x2: the instability comes from the
forward-continuing stage structure in XGC's push, not from the KW3 coefficients.

### Phase 2 dt scan (xgc1example, electron sub-step fixed)

| dt | Midpoint dpot RMS at t_end vs base | MIS_KW3 |
|---|---|---|
| x2 | -0.02 % | -0.04 % |
| x4 | -0.08 % | +5.3 %, growing from step ~18 |
| x8 | -0.7 % | unstable (dpot RMS 30 -> 330 between steps 6 and 9) |

### Phase 3 timing scan and dt x2 (EM restart case)

| sml_ncycle_half | Midpoint s/step | MIS_KW3 s/step | ratio | electron push ratio |
|---|---|---|---|---|
| 4 | 2.32 | 2.32 | 1.00 | 0.68 |
| 12 | 5.03 | 4.14 | 0.82 | 0.67 |
| 30 | 11.16 | 8.19 | 0.73 | 0.67 |

EM at dt x2 (500 steps, ncycle_half 8): both stable, gamma 4.269e4 (Midpoint) vs 4.272e4 (MIS_KW3), base dt 4.278e4.
The n=6 gamma at ncycle_half 12 also agrees (4.776e4 vs 4.781e4). EM dt x4 and x8 (electron sub-step fixed, steps 8001 to the same end time; reference gamma 4.278e4 at the base dt):

| dt | Midpoint gamma (1/s) | MIS_KW3 gamma (1/s) | wall (min) Midpoint / MIS_KW3 |
|---|---|---|---|
| x2 (ncycle_half 8) | 4.269e4 (-0.2 %) | 4.272e4 (-0.1 %) | 31.1 / 26.7 |
| x4 (ncycle_half 16) | 4.215e4 (-1.5 %) | 4.261e4 (-0.4 %) | 27.3 / 21.6 |
| x8 (ncycle_half 32) | 3.843e4 (-10 %, fit rms 0.047) | 4.258e4 (-0.5 %, fit rms 0.017) | 28.0 / 18.6 |

In the EM case MIS_KW3 is stable to dt x8 and more accurate than Midpoint at large dt.

### Status against the plan's stop conditions

Phase 1 and phase 2 hit the stop condition "a MIS_KW3 run is unstable where Midpoint is stable at the same dt", so
phase 4 (nonlinear production) is not run.


## Conclusions (2026-10-31)

1. **Correctness at the base dt.** Both schemes reproduce the CI growth rates (ITG and EM) and agree with each
   other within 1.4 % (ITG) and 0.1 % (EM, ES kinetic electrons); the default Midpoint path is unchanged.
2. **Cost.** MIS_KW3 pushes electrons at 0.67x the Midpoint cost (as designed), but ions, field solves and
   particle shifts cost about 1.4-1.5x. Net main-loop ratio: 1.44 (ion only), 1.00 (EM, ncycle_half 4),
   0.82 (EM, ncycle_half 12), 0.74 (ES kinetic electrons, ncycle_half 30), 0.73 (EM, ncycle_half 30).
3. **Stability is case dependent.** Electrostatic cases (ion-only ITG with adiabatic electrons; total-f kinetic
   electrons) become unstable with MIS_KW3 at 2x (ITG) and 4-8x (kinetic electrons) the base dt, where Midpoint
   stays stable to 8x. The same happens with the diagnostic MIS_MID2, so the cause is the forward-continuing stage
   structure as implemented (stage-combined fields, ions with fields frozen at the stage start), not the KW3
   coefficients. The EM case is stable with MIS_KW3 to 8x and is then much more accurate than Midpoint.
4. **Accuracy order.** Ion-only: MIS_KW3 converges with observed order ~1.7-2.4 and an error ~10x Midpoint's.
5. **Pullback every stage** lowers Ah/As 3.3x but shifts gamma by 2-2.6 %; not usable as is.

Open items before MIS_KW3 can be recommended: find the electrostatic instability mechanism (toy model with
streaming particles and delta-f weights; an XGC experiment with ions gathering the field at every RK sub-step in a
single-sector setup), evaluate the ion field at the stage-state positions (per-particle storage) or a
predictor gather, and repeat the EM large-dt result on a nonlinear EM case (dadt-ecbc-em) where MIS_KW3 at
dt x4 with ncycle_half scaled could save ~30-50 % wall time per physical time.

Runs: d0143sa-d0178sa on stellarai (catalog kind dev, tag mis_time_stepping). Analysis scripts:
analysis/cases/timing_compare.py, analysis/cases/dpot_rms_compare.py, analysis/cases/dt_convergence.py,
analysis/cases/linear_growth_rate.py; per-run JSON results in each run directory (growth_n24.json, growth_n6.json,
timing_vs_*.json).


## Toy model: restart-type 3rd-order scheme (2026-10-31)

Question: is there a higher-order scheme that restarts every stage from t_n like Midpoint, instead of continuing
forward like MIS? Candidate: the Hochbruck-Ostermann 3rd-order exponential RK (c = 0, 1/3, 2/3, b2 = 0), written
in field-history form ("HO3"): F1 at t_n; restart, push dt/3 with F1, solve F2; restart, push 2dt/3 with
F1 + (3 tau/dt)(F2 - F1), solve F3; restart, push dt with F1 + (3 tau/(2 dt))(F3 - F1). It needs a field that
varies linearly in time inside a stage (push kernel change); "HO3C" is the same with a constant field per stage.

Toy (analysis/cases/mis_toy): linear delta-f 1D electrostatic ions streaming through beam-driven ion-acoustic modes
k = 1..16 with adiabatic electrons. Validated against the dispersion relation (growth and frequency of k = 1..12
to 3-4 digits); the marker and spectral forms agree to round-off. Also run: MIS_KW3T, the textbook MIS with the
slow tendency stored per marker at the stage positions.

Error at T = 10 against the exact solution, field read at every RK4 sub-stage (nc = 1; nc = 8 identical):

| scheme | dt 0.1 | dt 0.0125 | observed order |
|---|---|---|---|
| Midpoint | 2.5e-1 | 4.0e-3 | 2.0 |
| MIS_KW3 | 4.1e-2 | 8.2e-5 | 3.0 |
| MIS_MID2 | 6.7e-1 | 7.9e-3 | 2.0 |
| MIS_KW3T | 9.7e-2 | 1.9e-4 | 3.0 |
| HO3 | 4.0e-2 | 7.8e-5 | 3.0 |
| HO3C | 3.9e-1 | 7.9e-3 | 2.0 |

With the field frozen at the substep-start position (gather once, XGC1 ion push) every scheme that reads the
field drops to order 1 (errors 0.2-0.5 at dt 0.0125); MIS_KW3 is still about 2.6x better than Midpoint and
MIS_KW3T stays 3rd order.

Largest stable dt (maximum numerical growth rate within 0.07 of the exact 0.680):

| scheme | gather every | gather once |
|---|---|---|
| Midpoint | 0.2 | 0.15 |
| MIS_KW3 | 0.2 | 0.2 |
| MIS_MID2 | 0.1 | 0.15 |
| MIS_KW3T | 0.3 | 0.3 |
| HO3 | 0.4 | 0.2 |
| HO3C | 0.4 | 0.2 |

At dt 0.2 (gather every) the maximum growth rate is 0.596 (Midpoint, -12 %), 0.689 (MIS_KW3, +1 %) and 0.665
(HO3, -2 %).

Conclusions:
1. A restart-type 3rd-order scheme exists and works: HO3 is 3rd order, as accurate as MIS_KW3 and stable to
   twice the Midpoint dt. Without the time-varying field inside the stage (HO3C) it is only 2nd order.
2. The toy refutes the hypothesis that reading the combined field at the current position breaks MIS_KW3: in the
   toy MIS_KW3 is 3rd order and as stable as Midpoint.
3. The toy does not reproduce the XGC result (MIS_KW3 unstable at 2x dt where Midpoint is stable to 8x, error
   10x Midpoint's). The XGC behaviour therefore comes from something the toy lacks (geometry, gyroaverage,
   field-aligned interpolation, flux-surface-averaged response, multiple field components) or from the MIS path
   in XGC itself. Species phase0 is used only for the restart restore, so a stale phase0 is ruled out.
4. Freezing the ion field over the substep costs accuracy in every scheme in the toy; its size in XGC depends on
   k_par v_par dt and the drift displacement, which are much smaller there than in the toy.

### Why XGC MIS_KW3 is not 3rd order for ions (code check, 2026-10-31)

Code path checked on the branch (74a46aa6c): `solve_for_fields` stores and combines dpot_h, pot0_h, dpot_n0_h
(and Ah/As) before `get_potential_grad`, and every field the push reads (E, pot, E00, dAdt_guess) is derived from
the combination; the 3D output is written at stage 1 (F1 at t_n); the stage-indexed solver histories
(save_dpot, nonlinear-Poisson ipc==1 bookkeeping) are consistent per stage. Nothing there breaks the order.

The order is lost in the ion push (`push_algorithm.tpp`, `FieldAlignedLocalFields<GyroKin>`): the gyrokinetic
ion gathers the field once, in field-aligned components, at its position when the kernel starts, and keeps it
for the whole stage. Midpoint gets away with this because its full-step push gathers *after* the half step
(at the predicted midpoint x(t_n+dt/2)) and only then restores phase0, so the frozen field is a midpoint
quadrature in space and time (2nd order). MIS stages gather the combined field at the stage-start position:
a left-endpoint rule, 1st order per stage.

Toy check (`analysis/cases/mis_toy/gather_pos.py`, ion-like: one step per stage, field frozen over the stage):

| scheme (gather position) | error dt 0.05 | error dt 0.0125 | order at small dt | largest stable dt |
|---|---|---|---|---|
| Midpoint, XGC (half-step end) | 1.6e-1 | 1.1e-2 | 2.0 | 0.2 |
| Midpoint, t_n (old toy `once`) | 1.2 | 5.2e-1 | 0.8 | 0.15 |
| MIS_KW3, stage start (XGC now) | 6.8e-1 | 2.0e-1 | 0.9 | 0.2 |
| MIS_KW3, stage midpoint | 5.6e-3 | 1.8e-4 | 2.3 | 0.2 |
| MIS_MID2, stage start | 9.2e-1 | 2.8e-1 | 0.9 | 0.15 |
| MIS_MID2, stage midpoint | 1.4e-1 | 8.3e-3 | 2.0 | 0.1 |

So the XGC result "MIS_KW3 error ~10x Midpoint's, lower order" is reproduced (toy: 18x at dt 0.0125, order 1),
and the earlier toy statement that gather-once drops Midpoint to 1st order was a toy artifact (it gathered
Midpoint's full step at t_n). The stability limit of KW3 with stage-start gather equals XGC Midpoint's in the toy,
so this does **not** explain the ES blow-up at 2x dt; that remains open.

Fix candidates for ions: (a) textbook MIS (toy MIS_KW3T, 3rd order, stable to 0.3): each stage gathers only its
own raw field F_k at the stage-start position, stores it per ion, and stage k pushes with sum_j w_kj F_j(x_j)
from the stored values; the stored fields must travel with the ions in `shift` (like phase0 in Midpoint);
(b) gather the combined field at a predicted stage-midpoint position (2nd order; needs a predictor and the
toroidal-sector validity that made XGC1 freeze the ion gather in the first place).

### HO3 with the XGC ion gather pattern (toy, 2026-10-31)

Ions as XGC Midpoint does it, generalized: stage k gathers its raw field F_k at the end position of the previous
stage, restores phase0 and pushes from t_n; F1(x(t_n)) is kept per marker; inside the stage the forcing is
F1 + tau*slope from the gathered values only (no re-gather, so no toroidal-sector issue). `analysis/cases/mis_toy/ho3_ion.py`:

| scheme | error dt 0.0125 | order | largest stable dt |
|---|---|---|---|
| Midpoint (XGC ion gather) | 1.1e-2 | 2.0 | 0.2 |
| MIS_KW3T (textbook MIS, per-marker stage fields) | 1.9e-4 | 3.0 | 0.3 |
| HO3 (XGC ion gather + stored F1) | 1.3e-4 | 3.0 | 0.3 |

Cost note: with the electron sub-step fixed by electron physics, the electron push per unit physical time is set
by the sum of the stage lengths per step: Midpoint 1.5, MIS_KW3 1.0, HO3 2.0 (in units of dt). HO3 therefore costs
4/3 of Midpoint in electron push at any dt; it gains only on field solves, ion pushes and shifts per physical time
when dt can be raised.

### Cost model for the D3D QH EM production run n700po (2026-10-31)

GPTL `timing_all.txt_stats` of n700po run 4 (job 7786486, Polaris 128 nodes / 512 ranks, gstep 7739-10490,
2751 steps, dt 0.8e-4, sml_ncycle_half 6, e + D + C total-f, EM mixed variable): 30.5 s/step. Mean per rank per
step: PUSH_AS 8.9 s (29 %, almost all FIELD_FILTER_FFT / FILTER_N_M gatherv+bcast; it is the first collective after
the push, so it also absorbs push load imbalance), SOLVE_FOR_FIELDS 7.0 (23 %), SHIFT 5.3 (17.5 %), F_SOURCE 2.9
(9.4 %), PUSH 5.3 (electrons 2.8 = 9 %, ions 2.1). Slowest-rank push 11.6 s/step, of which electrons up to 6.7
(ipc2:PUSHE max/mean 3.1), so the electron push on the critical path is 9-22 % of the step.

Cost per unit physical time relative to Midpoint at the current dt, with the electron sub-step fixed and the dt
multiplier m applied to all schemes (stage-proportional: push_as, solve, shift, ion push; per-step: f_source etc.):

| scheme | m=1 | m=2 | m=4 | m=8 |
|---|---|---|---|---|
| Midpoint | 1.00 | 0.55-0.61 | 0.32-0.42 | 0.21-0.32 |
| MIS_KW3 | 1.25-1.36 | 0.70-0.71 | 0.39-0.42 | 0.22-0.29 |
| HO3 | 1.40-1.42 | 0.77-0.85 | 0.45-0.57 | 0.29-0.43 |

(first value: mean-rank electron cost, second: slowest-rank electron cost.) Neither scheme is cheaper than Midpoint
at the same dt; MIS_KW3 is cheaper than HO3 at every dt. A higher-order scheme pays off only if it runs at a dt
1.3-1.45x (MIS_KW3) or 1.5-1.9x (HO3) larger than the largest dt Midpoint can use for this case, which is unknown.

## Nonlinear EM dt scan on the dAdt ECBC case (Polaris, submitted 2026-10-31)

Same protocol as the dAdt NN dt study: restart from n661po gstep 5000 (TotalF e + D, EM mixed variable, IdealMHD
pullback, sml_ncycle_half 6 fixed for every dt, 32+2 nodes), dt = 1e-4 x 1.5^k, metric = window average
(t = 0.005-0.045 transit after the restart) of rms over 0.2 < psi_N < 0.7 of the n != 0 part of A_par
(apars + aparh) and dpot, divided by the half-dt Midpoint run d0014po at equal time
(`analysis/cases/mis_nonlinear_dt.py`, xgc.3d based because the MIS binary has no dadt_prediction diagnostics).
Binary: mis_time_stepping 74a46aa6c, /grand/TokamakProfile/shku/XGC-Devel-mis/build/bin/xgc
(machines.local.yaml polaris.xgc.observed_builds.mis_kw3_gpu). Input = d0004po input with sml_dt, sml_mstep,
sml_time_stepping_scheme changed and diag_dadt_nn_input_* removed (diag_3d_period 5 for 5.1x and 7.6x).

| run | scheme | dt/1e-4 | steps | job | walltime |
|---|---|---|---|---|---|
| d0179po | Midpoint (control vs n661po, same binary family check) | 1 | 50 | 7803602 | 1 h |
| d0180po | MIS_KW3 | 1 | 450 | 7803603 | 4 h |
| d0181po | MIS_KW3 | 2.25 | 222 | 7803606 | 2.5 h |
| d0182po | MIS_KW3 | 3.375 | 148 | 7803607 | 2 h |
| d0183po | MIS_KW3 | 5.0625 | 99 | 7803609 | 1.5 h |
| d0184po | MIS_KW3 | 7.59375 | 66 | 7803610 | 1.5 h |

Midpoint baseline with this metric (existing runs, A ratio / phi ratio, window mean +- std):
1x 1.015+-0.015 / 0.999; 1.5x 1.039+-0.023 / 0.998; 2.25x 1.082+-0.026 / 0.997; 3.375x 1.150+-0.025 / 0.996;
5.06x 1.243+-0.055 / 0.995; 7.59x 1.425+-0.045 / 0.998 (the NN study's metric gave 1.019, 1.047, 1.094, 1.177,
1.290 for the first five: same trend, slightly smaller with the restricted xgc.3d metric).

### Results (2026-11-02)

All six jobs ran 2026-11-01 22:29 UTC (control at 03:00) and ended with exit 0 at the planned last step; none went
unstable, including 7.6x. d0179po (Midpoint, MIS binary) reproduces n661po at gstep 5010-5050 to < 1e-8 relative
in A_par and dpot, so the default path of 74a46aa6c is unchanged on GPU. Analysis output:
`/grand/TokamakProfile/shku/mis_analysis/mis_kw3_scan.json`.

| dt/1e-4 | Midpoint A/A_ref | MIS_KW3 A/A_ref | Midpoint excess over 1x | MIS excess over 1x | MIS/Midpoint | MIS phi ratio |
|---|---|---|---|---|---|---|
| 1 | 1.015 +- 0.015 | 1.014 +- 0.015 | - | - | - | 0.999 |
| 2.25 | 1.082 +- 0.026 | 1.074 +- 0.023 | 0.067 | 0.061 | 0.91 | 0.998 |
| 3.375 | 1.150 +- 0.025 | 1.131 +- 0.022 | 0.135 | 0.117 | 0.87 | 0.998 |
| 5.06 | 1.243 +- 0.055 | 1.201 +- 0.048 | 0.228 | 0.187 | 0.82 | 0.998 |
| 7.59 | 1.425 +- 0.045 | 1.294 +- 0.069 | 0.410 | 0.280 | 0.68 | 0.998 |

(+- is the scatter of single-time ratios in the window, not the error of the mean; the 2.25x difference is within
it, the 7.6x difference is not.)

- MIS_KW3 is somewhat more accurate at every dt > 1x and the gain grows with dt, but the error slope from 2.25x to
  7.6x is about dt^1.25 (Midpoint about dt^1.5): no sign of 3rd-order convergence, consistent with the first-order
  ion gather (section "Why XGC MIS_KW3 is not 3rd order for ions").
- Equal-accuracy dt: MIS reaches Midpoint's 3.375x error at about 3.8x and Midpoint's 5.06x error at about 6.2x,
  i.e. 1.1-1.2x larger dt.
- Cost per step from the launch wall time (incl. about 1 min init and diagnostics): Midpoint 1x 21.0 s
  (50 steps), MIS 1x 21.6 s (450 steps), MIS 2.25x-7.6x 24-28 s (more frequent 3d output at 5.1x/7.6x). MIS is
  about 3-8 % more expensive per step, so the net gain at equal accuracy is about 0-10 %, only at large dt.
- The EM nonlinear case is stable to 7.6x with MIS_KW3, unlike the ES cases on stellarai that went unstable at 2x.
