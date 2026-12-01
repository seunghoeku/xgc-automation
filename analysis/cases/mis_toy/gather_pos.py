"""Ion-like frozen gather (one RK4 step per stage, field frozen over the stage) at different positions.
Mid_XGC: XGC Midpoint (full step from t_n with F2 gathered at the half-step end position).
*_start: field gathered at the stage start position (XGC MIS as implemented). *_mid: at the stage midpoint."""
import numpy as np, sys
sys.path.insert(0, '.')
from toy_spec import Toy, KW3_DC, KW3_W, MID2_DC, MID2_W
from conv import exact_phi

def step(toy, name, s, a, h):
    F1 = toy.solve(s, a)
    if name.startswith("Mid_"):
        a1 = a + h/2*toy.rate(F1, s)
        F2 = toy.solve(s + h/2, a1)
        pos = s + h/2 if name == "Mid_XGC" else s
        return s + h, a + h*toy.rate(F2, pos), F1
    dc, W = (KW3_DC, KW3_W) if name.startswith("KW3") else (MID2_DC, MID2_W)
    F = [F1]
    for i in range(len(dc)):
        if i > 0: F.append(toy.solve(s, a))
        comb = sum(W[i][j]*F[j] for j in range(i + 1))
        hh = dc[i]*h
        pos = s + hh/2 if name.endswith("_mid") else s
        a = a + hh*toy.rate(comb, pos)
        s = s + hh
    return s, a, F1

def run(toy, name, h, T, blowup=1e250):
    s, a = 0.0, toy.a0.copy(); n = int(round(T/h)); ts, ph = [], []
    a0 = np.max(np.abs(a))
    for i in range(n):
        s, a, F1 = step(toy, name, s, a, h); ts.append(i*h); ph.append(F1)
        if not np.all(np.isfinite(a)) or np.max(np.abs(a)) > blowup*a0: return np.array(ts), np.array(ph), False
    ts.append(n*h); ph.append(toy.solve(s, a))
    return np.array(ts), np.array(ph), True

toy = Toy()
names = ["Mid_XGC", "Mid_start", "KW3_start", "KW3_mid", "MID2_start", "MID2_mid"]
T = 10.0; ex = exact_phi(toy, T); hs = [0.2, 0.1, 0.05, 0.025, 0.0125]
print("relative phi error at T=10 (observed order), h =", hs)
for nm in names:
    rows = []
    for h in hs:
        ts, ph, ok = run(toy, nm, h, T)
        rows.append(np.linalg.norm(ph[-1] - ex)/np.linalg.norm(ex) if ok else np.inf)
    line = f"{nm:11s}"
    for i, e in enumerate(rows):
        o = np.log(rows[i-1]/e)/np.log(2) if i and np.isfinite(e) and np.isfinite(rows[i-1]) else np.nan
        line += f" {e:9.2e}" + (f" ({o:4.2f})" if i else "       ")
    print(line, flush=True)

T = 30.0; hs = [0.05, 0.1, 0.15, 0.2, 0.3, 0.4]
print("\nmax_k late-time numerical growth rate over T=30 (exact max 0.680)")
print(f"{'h':>5} " + " ".join(f"{n:>10}" for n in names))
for h in hs:
    line = f"{h:5.2f} "
    for nm in names:
        ts, ph, ok = run(toy, nm, h, T)
        if not ok: line += f" {'BLOWUP':>10}"; continue
        sel = ts >= T/2
        g = max(np.polyfit(ts[sel], np.log(np.abs(ph[sel, m]) + 1e-300), 1)[0] for m in range(toy.K))
        line += f" {g:9.3f}" + ("*" if g > 0.75 else " ")
    print(line, flush=True)
