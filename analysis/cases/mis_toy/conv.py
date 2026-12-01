"""Convergence order of each scheme against the exact solution of the linear toy.
Exact: in the Eulerian variable b = a exp(-i k v t), db/dt = M b with M = -i k diag(v) + i k shield dv G 1^T,
so phi_k(t) = shield dv 1^T expm(M t) b0."""
import numpy as np, sys, json
sys.path.insert(0, '.')
from toy_spec import Toy, run
from scipy.linalg import expm

def exact_phi(toy, T):
    out = np.zeros(toy.K, complex)
    for m in range(toy.K):
        k = toy.k[m, 0]
        M = -1j*k*np.diag(toy.v[0]) + 1j*k*toy.shield[m]*toy.dv*np.outer(toy.G[0], np.ones(toy.v.size))
        b = expm(M*T) @ toy.a0[m]
        out[m] = toy.shield[m]*toy.dv*b.sum()
    return out

def main(cfg):
    toy = Toy()
    T = cfg["T"]
    ex = exact_phi(toy, T)
    res = {}
    for scheme in cfg["schemes"]:
        rows = []
        for h in cfg["hs"]:
            ts, ph, ok = run(toy, scheme, h, T, nc=cfg["nc"], gather=cfg["gather"])
            err = np.linalg.norm(ph[-1] - ex)/np.linalg.norm(ex) if ok else np.inf
            rows.append((h, float(err)))
        res[scheme] = rows
        line = f"{scheme:9s}"
        for i, (h, e) in enumerate(rows):
            o = np.log(rows[i-1][1]/e)/np.log(rows[i-1][0]/h) if i > 0 and np.isfinite(e) and np.isfinite(rows[i-1][1]) else np.nan
            line += f"  {e:9.2e}" + (f" ({o:4.2f})" if i > 0 else "       ")
        print(line, flush=True)
    return res

if __name__ == "__main__":
    nc = int(sys.argv[1]); gather = sys.argv[2]
    cfg = {"T": 10.0, "nc": nc, "gather": gather, "hs": [0.2, 0.1, 0.05, 0.025, 0.0125],
           "schemes": ["Midpoint", "MIS_KW3", "MIS_MID2", "MIS_KW3T", "HO3", "HO3C"]}
    print(f"nc={nc} gather={gather}  relative phi error at T=10 (observed order); h = {cfg['hs']}")
    r = main(cfg)
    json.dump(r, open(f"conv_nc{nc}_{gather}.json", "w"))
