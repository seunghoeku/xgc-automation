# MIS time-stepping toy model

Linear delta-f 1D electrostatic ion toy (streaming markers, beam-driven ion-acoustic modes, adiabatic electrons
with shielding) that reproduces the XGC stage structure: raw potentials are combined per stage, E is derived from
the combination and read at the marker's current position; `gather=once` freezes the read position over an RK4
substep like the XGC1 gyrokinetic ion push. Results and interpretation: docs/mis-time-stepping-test-plan.md,
section "Toy model".

- `toy_df.py`: marker form (tensor lattice of positions x velocities).
- `toy_spec.py`: identical dynamics per Fourier mode and velocity (about 40x cheaper); `check_equiv.py` checks
  the two agree to round-off.
- `disp.py`: linear dispersion relation (plasma Z function) for validation.
- `conv.py <nc> <every|once>`: error at T=10 against the exact matrix-exponential solution, observed order.
- `stab.py <nc> <every|once>`: maximum numerical growth rate versus dt, compared with the exact rates.

Run from this directory with numpy and scipy, e.g. `python3 conv.py 1 every`.
- `gather_pos.py`: ion-like frozen gather (field frozen over a whole stage, one RK4 step per stage) at the
  position XGC actually uses. `Mid_XGC` is XGC's Midpoint (full step from t_n with F2 gathered at the half-step
  end position, i.e. the midpoint); `*_start` gathers at the stage-start position (XGC MIS as implemented);
  `*_mid` at the stage midpoint. Note: `gather=once` in `toy_spec.py` gathers Midpoint's full step at t_n, which
  is not what XGC does, so its once-results understate XGC Midpoint.
- `ho3_ion.py`: HO3 with the XGC ion gather pattern (stage k gathers its raw field at the previous stage's end
  position, restarts from t_n, F1 gathered at x(t_n) kept per marker, forcing R1 + tau*slope inside the stage),
  against XGC Midpoint and the textbook MIS (KW3T).
