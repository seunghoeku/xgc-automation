"""Spectral form of toy_df.py (identical dynamics, about 40x cheaper).

On the tensor lattice every marker sits at x = x0 + v*s, where s is the time the markers have streamed
since t_n... more precisely since t = 0, so marker positions are fully described by one scalar 'position
time' s. Writing delta f(x0, v) = sum_k a_k(v) exp(i k x0) over the x0 lattice gives
  d a_k/dt = -f0'(v) E_k(t) exp(i k v s),   E_k = -i k phi_k,
  phi_k   = shield_k dv sum_v a_k(v) exp(-i k v s),
which is what the marker toy computes (exactly, for Nx > 2K). Reading E at the current marker position
means using the current s; gather='once' freezes exp(i k v s) at the substep start, like the XGC1 ion push.
The scheme drivers are the same as in toy_df.py with the position x replaced by s.
"""
import numpy as np
from scipy.stats import norm

KW3_DC = [1/3, 5/12, 1/4]
KW3_W = [[1, 0, 0], [-5/4, 9/4, 0], [17/12, -51/20, 32/15]]
MID2_DC = [1/2, 1/2]
MID2_W = [[1, 0], [-1, 2]]


class Toy:
    def __init__(self, Nv=800, K=16, rho=0.1, Ti=0.1, beam_frac=0.1, vb=1.5, vtb=0.2,
                 vmin=-1.6, vmax=2.8, eps=1e-3, seed=0):
        self.K = K
        self.k = np.arange(1, K + 1, dtype=float)[:, None]
        self.shield = 1.0/(1.0 + self.k[:, 0]**2*rho**2)
        rng = np.random.default_rng(seed)
        v = np.linspace(vmin, vmax, Nv)
        self.dv = v[1] - v[0]
        vt = np.sqrt(Ti)
        Mb = (1 - beam_frac)*norm.pdf(v, 0, vt)
        Mf = beam_frac*norm.pdf(v, vb, vtb)
        self.G = (Mb*(-v/vt**2) + Mf*(-(v - vb)/vtb**2))[None, :]
        self.v = v[None, :]
        ph = rng.uniform(0, 2*np.pi, K)
        self.a0 = 0.5*eps*(Mb + Mf)[None, :]*np.exp(1j*ph)[:, None]
        self.kv = self.k*self.v

    def solve(self, s, a):
        return self.shield*self.dv*np.sum(a*np.exp(-1j*self.kv*s), axis=1)

    def rate(self, phi, s):
        return -self.G*(-1j*self.k[:, 0]*phi)[:, None]*np.exp(1j*self.kv*s)

    def push(self, s, a, h, nsub, phiA, phiB=None, gather="every", rate=None):
        dt = h/nsub
        tau = 0.0
        for i in range(nsub):
            if rate is not None:
                a = a + dt*rate
            elif gather == "once":
                ph = phiA if phiB is None else phiA + phiB*(tau + 0.5*dt)
                a = a + dt*self.rate(ph, s)
            else:
                ph = (lambda t: phiA) if phiB is None else (lambda t: phiA + phiB*t)
                k1 = self.rate(ph(tau), s)
                k2 = self.rate(ph(tau + 0.5*dt), s + 0.5*dt)
                k4 = self.rate(ph(tau + dt), s + dt)
                a = a + dt/6*(k1 + 4*k2 + k4)
            s = s + dt
            tau += dt
        return s, a


def nsub_of(frac, ncycles):
    return max(1, int(round(frac*ncycles)))


def step(toy, scheme, s, a, h, nc, gather):
    F1 = toy.solve(s, a)
    if scheme == "Midpoint":
        sa, aa = toy.push(s, a, h/2, nsub_of(0.5, nc), F1, gather=gather)
        F2 = toy.solve(sa, aa)
        return toy.push(s, a, h, nsub_of(1.0, nc), F2, gather=gather), F1
    if scheme in ("MIS_KW3", "MIS_MID2"):
        dc, W = (KW3_DC, KW3_W) if scheme == "MIS_KW3" else (MID2_DC, MID2_W)
        F = [F1]
        for i in range(len(dc)):
            if i > 0:
                F.append(toy.solve(s, a))
            comb = sum(W[i][j]*F[j] for j in range(i + 1))
            s, a = toy.push(s, a, dc[i]*h, nsub_of(dc[i], nc), comb, gather=gather)
        return (s, a), F1
    if scheme == "MIS_KW3T":
        R = [toy.rate(F1, s)]
        for i in range(3):
            if i > 0:
                R.append(toy.rate(toy.solve(s, a), s))
            r = sum(KW3_W[i][j]*R[j] for j in range(i + 1))
            s, a = toy.push(s, a, KW3_DC[i]*h, nsub_of(KW3_DC[i], nc), None, rate=r)
        return (s, a), F1
    if scheme in ("HO3", "HO3C"):
        const = scheme == "HO3C"
        s2, a2 = toy.push(s, a, h/3, nsub_of(1/3, nc), F1, gather=gather)
        F2 = toy.solve(s2, a2)
        B = (F2 - F1)*3/h
        s3, a3 = (toy.push(s, a, 2*h/3, nsub_of(2/3, nc), F1 + B*h/3, gather=gather) if const else
                  toy.push(s, a, 2*h/3, nsub_of(2/3, nc), F1, B, gather=gather))
        F3 = toy.solve(s3, a3)
        B = (F3 - F1)*1.5/h
        out = (toy.push(s, a, h, nsub_of(1.0, nc), F1 + B*h/2, gather=gather) if const else
               toy.push(s, a, h, nsub_of(1.0, nc), F1, B, gather=gather))
        return out, F1
    raise ValueError(scheme)


def run(toy, scheme, h, T, nc=1, gather="every", blowup=1e8):
    """phi history at t_n of every step plus the end time; ok=False on blow-up."""
    s, a = 0.0, toy.a0.copy()
    nsteps = int(round(T/h))
    ts, phis = [], []
    amax0 = np.max(np.abs(a))
    for n in range(nsteps):
        (s, a), F1 = step(toy, scheme, s, a, h, nc, gather)
        ts.append(n*h)
        phis.append(F1)
        if not np.all(np.isfinite(a)) or np.max(np.abs(a)) > blowup*amax0:
            return np.array(ts), np.array(phis), False
    ts.append(nsteps*h)
    phis.append(toy.solve(s, a))
    return np.array(ts), np.array(phis), True
