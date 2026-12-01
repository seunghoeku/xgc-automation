"""Large-dt stability: per-mode numerical growth rate over the second half of a long run, compared with the
exact (dispersion relation) rates. Reports max_k gamma_num and marks with * a maximum that exceeds the exact
maximum by more than 0.07 (numerical instability), for a range of h."""
import numpy as np, sys, json
sys.path.insert(0, '.')
from toy_spec import Toy, run

toy = Toy()
nc = int(sys.argv[1]); gather = sys.argv[2]
T = 30.0
# exact per-mode rate: same late-time fit applied to the exact solution (eigendecomposition of M)
tfit = np.linspace(T/2, T, 61)
gex = []
for m in range(toy.K):
    k = toy.k[m, 0]
    M = -1j*k*np.diag(toy.v[0]) + 1j*k*toy.shield[m]*toy.dv*np.outer(toy.G[0], np.ones(toy.v.size))
    lam, V = np.linalg.eig(M)
    c = np.linalg.solve(V, toy.a0[m])
    proj = toy.shield[m]*toy.dv*V.sum(axis=0)*c
    phi = np.array([np.sum(proj*np.exp(lam*t)) for t in tfit])
    gex.append(np.polyfit(tfit, np.log(np.abs(phi)), 1)[0])
gex = np.array(gex)
print("exact late-time rates:", " ".join(f"{g:+.3f}" for g in gex))
hs = [0.05, 0.1, 0.15, 0.2, 0.3, 0.4, 0.6]
schemes = ["Midpoint", "MIS_KW3", "MIS_MID2", "MIS_KW3T", "HO3", "HO3C"]
print(f"nc={nc} gather={gather}: max_k numerical growth rate (exact max {gex.max():.3f}); * = numerically unstable")
print(f"{'h':>5} " + " ".join(f"{s:>10}" for s in schemes))
out = {}
for h in hs:
    line = f"{h:5.2f} "
    for sname in schemes:
        ts, ph, ok = run(toy, sname, h, T, nc=nc, gather=gather, blowup=1e250)
        if not ok:
            line += f" {'BLOWUP':>10}"
            out[f"{sname}_{h}"] = None
            continue
        sel = ts >= T/2
        g = np.array([np.polyfit(ts[sel], np.log(np.abs(ph[sel, m]) + 1e-300), 1)[0] for m in range(toy.K)])
        line += f" {g.max():9.3f}" + ("*" if g.max() > gex.max() + 0.07 else " ")
        out[f"{sname}_{h}"] = g.tolist()
    print(line, flush=True)
json.dump(out, open(f"stab_nc{nc}_{gather}.json", "w"))
