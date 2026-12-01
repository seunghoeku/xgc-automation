"""Linear dispersion of the toy: D(w) = 1 + k^2 rho^2 + sum_s n_s/s_s^2 (1 + z Z(z)), z = (w/k - mu_s)/(sqrt2 s_s)."""
import numpy as np
from scipy.special import wofz

def Z(z):
    return 1j*np.sqrt(np.pi)*wofz(z)

def D(w, k, rho, Ti, a, vb, vtb):
    out = 1 + k*k*rho*rho
    for n, mu, s in ((1 - a, 0.0, np.sqrt(Ti)), (a, vb, vtb)):
        z = (w/k - mu)/(np.sqrt(2)*s)
        out += n/s**2*(1 + z*Z(z))
    return out

def roots(k, pars, guesses):
    found = []
    for g in guesses:
        w = complex(g)
        for it in range(100):
            f = D(w, k, *pars)
            df = (D(w + 1e-7, k, *pars) - f)/1e-7
            dw = -f/df
            w += dw
            if abs(dw) < 1e-12:
                break
        if abs(D(w, k, *pars)) < 1e-9 and not any(abs(w - r) < 1e-6 for r in found):
            found.append(w)
    return sorted(found, key=lambda r: -r.imag)

if __name__ == "__main__":
    import sys
    rho, Ti, a, vb, vtb = [float(s) for s in sys.argv[1:6]]
    for k in range(1, 17):
        gs = [k*u + 1j*g for u in np.linspace(-2.5, 2.5, 21) for g in (-0.3, 0.05, 0.5)]
        r = roots(k, (rho, Ti, a, vb, vtb), gs)
        print(f"k={k:2d} " + "  ".join(f"{z.real:+7.3f}{z.imag:+.4f}i" for z in r[:3]))
