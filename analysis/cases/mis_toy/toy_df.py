"""Linear delta-f 1D electrostatic ion toy with adiabatic electrons, built to mimic the XGC stage structure.

Markers stream freely (x' = v, v fixed, loaded on f0) and carry weights w = delta f/f0 with
w' = -G(v) E(x, t), G = f0'(v)/f0(v). f0 is a Maxwellian bulk plus a small ion beam, which drives
beam-ion-acoustic modes at low k while high k modes are Landau damped. The field comes from
quasineutrality with adiabatic electrons and a polarization-like shielding term,
(1 + k^2 rho^2) phi_k = <w e^{-ikx}>, modes k = 1..K on a 2 pi periodic domain. The Fourier
coefficients phi_k play the role of XGC's raw potentials: schemes combine them linearly, E is derived
from the combination and read at each marker's current position.

Inner integrator: RK4 for w with nsub substeps per stage (x is advanced exactly). gather='every' reads E
at every RK4 sub-stage (electron-like); gather='once' reads E at the substep-start position and keeps it
for the four sub-stages (XGC1 gyrokinetic ion push). Time-dependent forcing phi(tau) = A + B tau is
supported.

Schemes (h = dt):
  Midpoint : F1(y_n); y_a = push(y_n, h/2, F1); F2(y_a); y_{n+1} = push(y_n, h, F2)          [restart]
  MIS_KW3  : forward stages over dc = (1/3, 5/12, 1/4) with combined potentials sum_j W_kj F_j
  MIS_MID2 : forward stages over (1/2, 1/2), weights (1,0), (-1,2)
  MIS_KW3T : MIS_KW3 with the textbook MIS slow tendency: per-marker rate r_j = -G E_j(x at stage j),
             combined as a constant per-marker vector (field not re-read at the current position)
  HO3      : Hochbruck-Ostermann 3rd-order exponential RK in field-history form             [restart]
             F1(y_n); push h/3 with F1 -> F2; push 2h/3 with F1 + (3 tau/h)(F2-F1) -> F3;
             push h with F1 + (3 tau/(2h))(F3-F1).
  HO3C     : HO3 with piecewise-constant field per stage (time variation dropped; F at stage midpoint
             of the linear history). Shows what is lost without time-dependent forcing in the kernel.
"""
import numpy as np
from scipy.stats import norm

KW3_DC = [1/3, 5/12, 1/4]
KW3_W = [[1, 0, 0], [-5/4, 9/4, 0], [17/12, -51/20, 32/15]]
MID2_DC = [1/2, 1/2]
MID2_W = [[1, 0], [-1, 2]]
SCHEMES = ["Midpoint", "MIS_KW3", "MIS_MID2", "MIS_KW3T", "HO3", "HO3C"]


class Toy:
    def __init__(self, Nx=40, Nv=800, K=16, rho=0.1, Ti=0.1, beam_frac=0.1, vb=1.5, vtb=0.2,
                 vmin=-1.6, vmax=2.8, eps=1e-3, seed=0):
        """Tensor lattice: Nx uniform positions for each of Nv uniform velocities, marker value = delta f.
        With Nx > 2K the modes k = 1..K stay exactly decoupled (no sampling noise), and the uniform v grid
        resolves the Landau resonances up to the recurrence time 2 pi/(k dv)."""
        self.K = K
        self.k = np.arange(1, K + 1, dtype=float)
        self.shield = 1.0/(1.0 + self.k**2*rho**2)
        rng = np.random.default_rng(seed)
        vg = np.linspace(vmin, vmax, Nv)
        self.dv = vg[1] - vg[0]
        xg = 2*np.pi*(np.arange(Nx) + 0.5)/Nx
        X, V = np.meshgrid(xg, vg, indexing="ij")
        self.x0 = X.ravel()
        v = V.ravel()
        vt = np.sqrt(Ti)
        Mb = (1 - beam_frac)*norm.pdf(v, 0, vt)
        Mf = beam_frac*norm.pdf(v, vb, vtb)
        # delta f evolves with d(delta f)/dt = -E f0'(v); G holds f0'
        self.G = Mb*(-v/vt**2) + Mf*(-(v - vb)/vtb**2)
        self.v = v
        ph = rng.uniform(0, 2*np.pi, K)
        self.w0 = eps*(Mb + Mf)*sum(np.cos((m + 1)*self.x0 + ph[m]) for m in range(K))
        self.Nx = Nx
        self.N = self.x0.size

    def powers(self, x):
        e1 = np.exp(1j*x)
        return np.cumprod(np.broadcast_to(e1, (self.K, x.size)), axis=0)

    def solve(self, x, w):
        return (np.conj(self.powers(x)) @ w)*(self.dv/self.Nx)*self.shield

    def efield(self, phi, x):
        return 2.0*np.real((-1j*self.k*phi) @ self.powers(x))

    def push(self, x, w, h, nsub, phiA, phiB=None, gather="every", rate=None):
        v, G = self.v, self.G
        dt = h/nsub
        tau = 0.0
        for s in range(nsub):
            if rate is not None:
                w = w + dt*rate
            elif gather == "once":
                EA = self.efield(phiA, x)
                if phiB is None:
                    w = w - dt*G*EA
                else:
                    EB = self.efield(phiB, x)
                    # RK4 of a linear-in-time rate with frozen position is exact: rate at tau + dt/2
                    w = w - dt*G*(EA + EB*(tau + 0.5*dt))
            else:
                ph = (lambda t: phiA) if phiB is None else (lambda t: phiA + phiB*t)
                k1 = -G*self.efield(ph(tau), x)
                k2 = -G*self.efield(ph(tau + 0.5*dt), x + 0.5*dt*v)
                k4 = -G*self.efield(ph(tau + dt), x + dt*v)
                w = w + dt/6*(k1 + 4*k2 + k4)
            x = x + dt*v
            tau += dt
        return x, w


def nsub_of(frac, ncycles):
    return max(1, int(round(frac*ncycles)))


def step(toy, scheme, x, w, h, nc, gather):
    F1 = toy.solve(x, w)
    if scheme == "Midpoint":
        xa, wa = toy.push(x, w, h/2, nsub_of(0.5, nc), F1, gather=gather)
        F2 = toy.solve(xa, wa)
        return toy.push(x, w, h, nsub_of(1.0, nc), F2, gather=gather), F1
    if scheme in ("MIS_KW3", "MIS_MID2"):
        dc, W = (KW3_DC, KW3_W) if scheme == "MIS_KW3" else (MID2_DC, MID2_W)
        F = [F1]
        for s in range(len(dc)):
            if s > 0:
                F.append(toy.solve(x, w))
            comb = sum(W[s][j]*F[j] for j in range(s + 1))
            x, w = toy.push(x, w, dc[s]*h, nsub_of(dc[s], nc), comb, gather=gather)
        return (x, w), F1
    if scheme == "MIS_KW3T":
        R = [-toy.G*toy.efield(F1, x)]
        for s in range(3):
            if s > 0:
                R.append(-toy.G*toy.efield(toy.solve(x, w), x))
            r = sum(KW3_W[s][j]*R[j] for j in range(s + 1))
            x, w = toy.push(x, w, KW3_DC[s]*h, nsub_of(KW3_DC[s], nc), None, rate=r)
        return (x, w), F1
    if scheme in ("HO3", "HO3C"):
        const = scheme == "HO3C"
        x2, w2 = toy.push(x, w, h/3, nsub_of(1/3, nc), F1, gather=gather)
        F2 = toy.solve(x2, w2)
        B = (F2 - F1)*3/h
        x3, w3 = (toy.push(x, w, 2*h/3, nsub_of(2/3, nc), F1 + B*h/3, gather=gather) if const else
                  toy.push(x, w, 2*h/3, nsub_of(2/3, nc), F1, B, gather=gather))
        F3 = toy.solve(x3, w3)
        B = (F3 - F1)*1.5/h
        out = (toy.push(x, w, h, nsub_of(1.0, nc), F1 + B*h/2, gather=gather) if const else
               toy.push(x, w, h, nsub_of(1.0, nc), F1, B, gather=gather))
        return out, F1
    raise ValueError(scheme)


def run(toy, scheme, h, T, nc=1, gather="every", blowup=1e6):
    """phi history at t_n for every step plus the end time; stops early on blow-up."""
    x, w = toy.x0.copy(), toy.w0.copy()
    nsteps = int(round(T/h))
    ts, phis = [], []
    for n in range(nsteps):
        (x, w), F1 = step(toy, scheme, x, w, h, nc, gather)
        ts.append(n*h)
        phis.append(F1)
        if not np.all(np.isfinite(w)) or np.max(np.abs(w)) > blowup:
            return np.array(ts), np.array(phis), False
    ts.append(nsteps*h)
    phis.append(toy.solve(x, w))
    return np.array(ts), np.array(phis), True
