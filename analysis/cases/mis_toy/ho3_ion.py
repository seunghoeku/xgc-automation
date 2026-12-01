"""HO3 with the XGC ion gather pattern (Lagrangian): stage k gathers its raw field at the end position of the
previous stage, then restarts from t_n; F1 is gathered at x(t_n) and kept per marker. Inside a stage the
forcing is R1 + tau*slope with the gathered values (no re-gather). Compared with Mid_XGC and KW3T (textbook MIS)."""
import numpy as np, sys
sys.path.insert(0, '.')
from toy_spec import Toy, KW3_DC, KW3_W
from conv import exact_phi

def lin(a, h, R1, slope):          # exact integral of R1 + tau*slope over [0,h]
    return a + h*R1 + 0.5*h*h*slope

def step(toy, name, s, a, h):
    F1 = toy.solve(s, a); R1 = toy.rate(F1, s)
    if name == "Mid_XGC":
        a1 = a + h/2*R1; F2 = toy.solve(s + h/2, a1)
        return s + h, a + h*toy.rate(F2, s + h/2), F1
    if name == "HO3_ion":
        a2 = a + h/3*R1; s2 = s + h/3
        R2 = toy.rate(toy.solve(s2, a2), s2)
        a3 = lin(a, 2*h/3, R1, (R2 - R1)*3/h); s3 = s + 2*h/3
        R3 = toy.rate(toy.solve(s3, a3), s3)
        return s + h, lin(a, h, R1, (R3 - R1)*1.5/h), F1
    if name == "KW3T":
        R = [R1]
        for i in range(3):
            if i: R.append(toy.rate(toy.solve(s, a), s))
            hh = KW3_DC[i]*h
            a = a + hh*sum(KW3_W[i][j]*R[j] for j in range(i + 1)); s = s + hh
        return s, a, F1

def run(toy, name, h, T, blowup=1e250):
    s, a = 0.0, toy.a0.copy(); n = int(round(T/h)); ts, ph = [], []; a0 = np.max(np.abs(a))
    for i in range(n):
        s, a, F1 = step(toy, name, s, a, h); ts.append(i*h); ph.append(F1)
        if not np.all(np.isfinite(a)) or np.max(np.abs(a)) > blowup*a0: return np.array(ts), np.array(ph), False
    ts.append(n*h); ph.append(toy.solve(s, a)); return np.array(ts), np.array(ph), True

toy = Toy(); names = ["Mid_XGC", "KW3T", "HO3_ion"]
T = 10.0; ex = exact_phi(toy, T); hs = [0.2, 0.1, 0.05, 0.025, 0.0125]
print("relative phi error at T=10 (observed order), h =", hs)
for nm in names:
    rows = []
    for h in hs:
        ts, ph, ok = run(toy, nm, h, T); rows.append(np.linalg.norm(ph[-1] - ex)/np.linalg.norm(ex) if ok else np.inf)
    print(f"{nm:9s}" + "".join(f" {e:9.2e}" + (f" ({np.log(rows[i-1]/e)/np.log(2):4.2f})" if i else "       ") for i, e in enumerate(rows)), flush=True)
T = 30.0
print("\nmax_k late-time growth over T=30 (exact max 0.680)")
print(f"{'h':>5} " + " ".join(f"{n:>10}" for n in names))
for h in [0.1, 0.15, 0.2, 0.3, 0.4, 0.5]:
    line = f"{h:5.2f} "
    for nm in names:
        ts, ph, ok = run(toy, nm, h, T)
        if not ok: line += f" {'BLOWUP':>10}"; continue
        sel = ts >= T/2
        g = max(np.polyfit(ts[sel], np.log(np.abs(ph[sel, m]) + 1e-300), 1)[0] for m in range(toy.K))
        line += f" {g:9.3f}" + ("*" if g > 0.75 else " ")
    print(line, flush=True)
