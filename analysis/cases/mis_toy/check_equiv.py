import numpy as np, sys
sys.path.insert(0, '.')
import toy_df, toy_spec
td = toy_df.Toy(Nx=40, Nv=200)
tsp = toy_spec.Toy(Nv=200)
for scheme in ["Midpoint", "MIS_KW3", "MIS_KW3T", "HO3"]:
    for gather in ["every", "once"]:
        _, p1, _ = toy_df.run(td, scheme, 0.1, 3.0, nc=2, gather=gather)
        _, p2, _ = toy_spec.run(tsp, scheme, 0.1, 3.0, nc=2, gather=gather)
        # marker toy uses the real field 2 Re(phi e^{ikx}); spectral uses phi of the e^{ikx} part: same phi
        print(scheme, gather, np.max(np.abs(p1 - p2))/np.max(np.abs(p1)))
