#!/usr/bin/env python3
"""topopt.py - lighten a 3D-printed part by topology optimization, keeping it printable without supports.

Usage:  python3 -I topopt.py COMMAND ...   (paths in a spec are relative to the spec file)

  init      DOMAIN.stl [--out SPEC.json] [--dir +z]   starter spec for a domain (prints its bounds)
  run       SPEC.json                    optimize -> OUT_mask.stl (intersect with the exact part in OpenSCAD),
                                         OUT_rho.npy, OUT_log.json
  check     SPEC.json STL [STL..] [--h H]   FEA of any STL under the spec's load cases: stiffness at the load,
                                         von Mises (p99, max) and tension across layers -> SPEC_check.json
  printable STL [STL..] [--dir +z]       overhang past 45 deg, flat ceilings, the largest overhang patches,
                                         islands that start in mid-air, separate places it touches the bed
                                         (STL in model frame, dir = build direction)
  bedtie    STL [--domain DOMAIN.stl] [--dir +z] [--width 2] [--height 3] [--out TIE.stl]
                                         thin strips along the bed that join a part's separate feet, cut to the
                                         domain (union them with the part); run writes OUT_tie.stl by itself
  slice     STL [STL..] [--dir +z] [--ini F] [--perimeters 3] [--infill 25]   PrusaSlicer CLI: grams and time
  --selftest                             gradients, an FEA bar against theory, a small optimization; PASS

Method: SIMP on 8-node hex voxels (linear elastic, isotropic), density filter, optimality-criteria update,
pyamg multigrid CG; Langelaar's AM filter (2017) along the build direction, so every solid voxel stands on
material directly below it or one voxel over (45 deg). The result is a smooth mask, not the part: OpenSCAD
intersects it with the exact part, so every bore, groove and face stays exact.

Needs numpy, scipy, trimesh, scikit-image, pyamg, rtree, shapely, and manifold3d for bed ties (installed on first run). Lengths in mm,
forces in N, E in MPa. Negative values after an option need '=' (--dir=-z).
"""
import sys, os, json, time, math, argparse, subprocess, shutil, re, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))

def need(*mods):
    import importlib.util
    pipname = {"skimage": "scikit-image"}
    miss = [m for m in mods if importlib.util.find_spec(m) is None]
    if miss:
        print("installing " + " ".join(pipname.get(m, m) for m in miss) + " ...", flush=True)
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--break-system-packages"] + [pipname.get(m, m) for m in miss], check=False)
        importlib.invalidate_caches()

need("numpy", "scipy", "trimesh", "skimage", "pyamg", "rtree", "shapely")
import numpy as np
import scipy.sparse as sp
import scipy.ndimage as ndi
import trimesh

def say(*a): print(*a, flush=True)

# ------------------------------------------------------------------ build direction --------
DIRS = {"+x": (0, 1), "-x": (0, -1), "+y": (1, 1), "-y": (1, -1), "+z": (2, 1), "-z": (2, -1)}

def build_dir(d):
    """'+z' etc. -> (axis, sign); 'none' -> None."""
    if d in (None, "none", "", False): return None
    if d not in DIRS: raise SystemExit(f"print_dir must be one of {', '.join(DIRS)} or none, not {d!r}")
    return DIRS[d]

def dir_vec(d):
    ax, s = build_dir(d); v = np.zeros(3); v[ax] = s; return v

# ------------------------------------------------------------------ element stiffness (8-node hex) --
NAT = np.array([[-1,-1,-1],[1,-1,-1],[1,1,-1],[-1,1,-1],[-1,-1,1],[1,-1,1],[1,1,1],[-1,1,1]], float)
OFF = np.array([[0,0,0],[1,0,0],[1,1,0],[0,1,0],[0,0,1],[1,0,1],[1,1,1],[0,1,1]])

def Bmat(gx, gy, gz, h=1.0):
    dN = np.zeros((8, 3))
    for a in range(8):
        xa, ya, za = NAT[a]
        dN[a] = [xa*(1+ya*gy)*(1+za*gz)/8, ya*(1+xa*gx)*(1+za*gz)/8, za*(1+xa*gx)*(1+ya*gy)/8]
    dN *= 2.0/h
    B = np.zeros((6, 24))
    for a in range(8):
        B[0, 3*a] = dN[a, 0]; B[1, 3*a+1] = dN[a, 1]; B[2, 3*a+2] = dN[a, 2]
        B[3, 3*a] = dN[a, 1]; B[3, 3*a+1] = dN[a, 0]
        B[4, 3*a+1] = dN[a, 2]; B[4, 3*a+2] = dN[a, 1]
        B[5, 3*a] = dN[a, 2]; B[5, 3*a+2] = dN[a, 0]
    return B

def hex_KE(nu):
    """Unit-modulus stiffness of a unit cube (scale by E*h for a cube of side h), and the D matrix."""
    lam = nu/((1+nu)*(1-2*nu)); mu = 1/(2*(1+nu))
    D = np.zeros((6, 6)); D[:3, :3] = lam; D[np.arange(3), np.arange(3)] += 2*mu; D[3:, 3:] = np.eye(3)*mu
    g = 1/np.sqrt(3); KE = np.zeros((24, 24))
    for gx in (-g, g):
        for gy in (-g, g):
            for gz in (-g, g):
                B = Bmat(gx, gy, gz); KE += B.T @ D @ B * 0.125
    return KE, D

# ------------------------------------------------------------------ regions ----------------
_STL = {}
def _load_region_stl(path):
    if path not in _STL:
        m = trimesh.load(path, force="mesh")
        if not m.is_watertight: say(f"warning: region STL {path} is not watertight; inside tests may be wrong")
        _STL[path] = m
    return _STL[path]

def region(prims, P, base="."):
    """Union of primitives as a bool mask over points P (n,3). Primitives (model coordinates, mm):
    box {min,max} · cyl {axis x|y|z, c [a,b] (the other two axes in order), r [r0,r1], span [lo,hi]} ·
    cone {axis (default z), c, r [r at z0, r at z1], z [z0,z1]} · sphere {c [x,y,z], r} ·
    hull {points [[x,y,z],..]} · stl {file} (a watertight solid, e.g. a keep() module rendered by OpenSCAD)."""
    m = np.zeros(len(P), bool)
    for s in prims or []:
        t = s.get("type")
        if t == "box":
            lo, hi = np.array(s["min"], float), np.array(s["max"], float)
            m |= np.all((P >= lo) & (P <= hi), axis=1)
        elif t in ("cyl", "cone"):
            ax = "xyz".index(s.get("axis", "z")); o = [i for i in range(3) if i != ax]
            c = np.array(s["c"], float); r = np.hypot(P[:, o[0]]-c[0], P[:, o[1]]-c[1]); a = P[:, ax]
            if t == "cyl":
                r0, r1 = s.get("r", [0, 1e9]); a0, a1 = s["span"]
                m |= (r >= r0) & (r <= r1) & (a >= min(a0, a1)) & (a <= max(a0, a1))
            else:
                z0, z1 = s["z"]; r0, r1 = s["r"]
                tz = np.clip((a-z0)/(z1-z0), 0, 1)
                m |= (a >= min(z0, z1)) & (a <= max(z0, z1)) & (r <= r0 + (r1-r0)*tz)
        elif t == "sphere":
            m |= np.linalg.norm(P - np.array(s["c"], float), axis=1) <= s["r"]
        elif t == "hull":
            from scipy.spatial import Delaunay
            m |= Delaunay(np.array(s["points"], float)).find_simplex(P) >= 0
        elif t == "stl":
            mesh = _load_region_stl(os.path.join(base, s["file"]))
            lo, hi = mesh.bounds; inb = np.all((P >= lo-1e-9) & (P <= hi+1e-9), axis=1)
            if inb.any():
                sub = np.zeros(len(P), bool); sub[inb] = mesh.contains(P[inb]); m |= sub
        else:
            raise SystemExit(f"unknown region type {t!r} (box, cyl, cone, sphere, hull, stl)")
    return m

# ------------------------------------------------------------------ voxel model --------------
def contains_grid(mesh, lo, h, n):
    """Inside test for every cell centre of a regular grid: a ray up each (x,y) column, parity of crossings.
    Light on memory, exact for watertight meshes."""
    T = mesh.triangles
    xs = lo[0] + (np.arange(n[0])+0.5)*h; ys = lo[1] + (np.arange(n[1])+0.5)*h; zs = lo[2] + (np.arange(n[2])+0.5)*h
    cross = {}
    jit = 1e-7*h
    for (x0, y0, z0), (x1, y1, z1), (x2, y2, z2) in T:
        den = (y1-y2)*(x0-x2) + (x2-x1)*(y0-y2)
        if abs(den) < 1e-14: continue
        i0 = max(0, int(np.floor((min(x0, x1, x2)-lo[0])/h - 0.5))); i1 = min(n[0]-1, int(np.ceil((max(x0, x1, x2)-lo[0])/h - 0.5)))
        j0 = max(0, int(np.floor((min(y0, y1, y2)-lo[1])/h - 0.5))); j1 = min(n[1]-1, int(np.ceil((max(y0, y1, y2)-lo[1])/h - 0.5)))
        if i1 < i0 or j1 < j0: continue
        X, Y = np.meshgrid(xs[i0:i1+1]+jit, ys[j0:j1+1]+2.3*jit, indexing="ij")
        a = ((y1-y2)*(X-x2) + (x2-x1)*(Y-y2))/den
        b = ((y2-y0)*(X-x2) + (x0-x2)*(Y-y2))/den
        c = 1-a-b
        ok = (a >= 0) & (b >= 0) & (c >= 0)
        if not ok.any(): continue
        Z = a*z0 + b*z1 + c*z2
        for ii, jj in zip(*np.where(ok)):
            cross.setdefault((i0+ii, j0+jj), []).append(Z[ii, jj])
    inside = np.zeros(n, bool)
    for (i, j), zc in cross.items():
        inside[i, j, :] = (np.searchsorted(np.sort(np.array(zc)), zs) % 2) == 1
    return inside

class Model:
    def __init__(self, mesh, h):
        self.mesh = mesh; self.h = h
        lo, hi = mesh.bounds
        n = np.maximum(np.ceil((hi-lo)/h - 1e-6).astype(int), 1)
        self.lo = lo - (n*h-(hi-lo))/2
        self.n = n
        self.grid_active = contains_grid(mesh, self.lo, h, n)
        self.eidx = np.argwhere(self.grid_active)
        self.ec = self.lo + (self.eidx+0.5)*h
        ne = len(self.eidx)
        if ne == 0: raise SystemExit("the domain has no voxels inside it: is it watertight, and is h smaller than the part?")
        nn = n+1
        gn = (self.eidx[:, None, :] + OFF[None]).reshape(-1, 3)
        lin = (gn[:, 0]*nn[1] + gn[:, 1])*nn[2] + gn[:, 2]
        uniq, inv = np.unique(lin, return_inverse=True)
        self.enodes = inv.reshape(ne, 8)
        nz = uniq % nn[2]; ny = (uniq//nn[2]) % nn[1]; nx = uniq//(nn[1]*nn[2])
        self.nc = self.lo + np.stack([nx, ny, nz], 1)*h
        self.ndof = 3*len(uniq)
        self.edof = (3*self.enodes[:, :, None] + np.arange(3)[None, None]).reshape(ne, 24)
        self.ne = ne
        self.iK = np.repeat(self.edof, 24, axis=1).ravel()
        self.jK = np.tile(self.edof, (1, 24)).ravel()
    def to_grid(self, v):
        G = np.zeros(self.n); G[tuple(self.eidx.T)] = v; return G
    def from_grid(self, G):
        return G[tuple(self.eidx.T)]

# ------------------------------------------------------------------ solver -------------------
def rigid_modes(X):
    B = np.zeros((3*len(X), 6))
    B[0::3, 0] = 1; B[1::3, 1] = 1; B[2::3, 2] = 1
    x, y, z = (X - X.mean(0)).T
    B[0::3, 3] = -y; B[1::3, 3] = x
    B[1::3, 4] = -z; B[2::3, 4] = y
    B[0::3, 5] = z;  B[2::3, 5] = -x
    return B

def solve(K, F, free, X, tol=1e-7):
    import pyamg
    Kf = K[free][:, free].tocsr()
    ml = pyamg.smoothed_aggregation_solver(Kf, B=rigid_modes(X)[free], max_coarse=400, coarse_solver="splu")
    U = np.zeros_like(F)
    for j in range(F.shape[1]):
        U[free, j] = ml.solve(F[free, j], tol=tol, accel="cg", maxiter=400)
    return U

def assemble(M, E_e, KE):
    sK = (KE.ravel()[None, :]*E_e[:, None]).ravel()
    K = sp.coo_matrix((sK, (M.iK, M.jK)), shape=(M.ndof, M.ndof)).tocsr()
    return (K + K.T)/2

# ------------------------------------------------------------------ AM (overhang) filter ----------
class AMFilter:
    """Langelaar 2017: printed density xi[k] = smin(x[k], smax(xi of the 5 cells below)) layer by layer,
    so nothing stands on less than its 45 deg cone. Works along the grid's last axis, upward."""
    SHIFT = [(0, 0), (1, 0), (-1, 0), (0, 1), (0, -1)]
    def __init__(self, P=40.0, eps=1e-4, xi0=0.5, keep_needs_support=False):
        self.P = P; self.eps = eps; self.kns = keep_needs_support
        self.Q = P + np.log(5)/np.log(xi0)
    def _supp(self, L):
        Lp = np.pad(L, 1)
        return np.stack([Lp[1+a:1+a+L.shape[0], 1+b:1+b+L.shape[1]] for a, b in self.SHIFT])
    def forward(self, x, keep):
        P, Q, eps = self.P, self.Q, self.eps
        xi = np.zeros_like(x); self.cache = []
        xi[:, :, 0] = np.where(keep[:, :, 0], 1.0, x[:, :, 0])
        for k in range(1, x.shape[2]):
            S = self._supp(xi[:, :, k-1])
            sP = np.sum(S**P, 0) + 1e-300
            Xi = sP**(1/Q)
            xk = x[:, :, k]
            d = xk - Xi; r = np.sqrt(d*d + eps)
            out = 0.5*(xk + Xi - r + np.sqrt(eps))
            dx = 0.5*(1 - d/r); dXi = 0.5*(1 + d/r)
            kk = keep[:, :, k] & (not self.kns)
            out = np.where(kk, 1.0, out); dx = np.where(kk, 0, dx); dXi = np.where(kk, 0, dXi)
            dXidS = (P/Q) * sP[None]**(1/Q - 1) * S**(P-1)
            xi[:, :, k] = out
            self.cache.append((dx, dXi, dXidS))
        return xi
    def backward(self, dfdxi, keep):
        lam = dfdxi.copy(); dfdx = np.zeros_like(dfdxi)
        for k in range(dfdxi.shape[2]-1, 0, -1):
            dx, dXi, dXidS = self.cache[k-1]
            dfdx[:, :, k] = lam[:, :, k]*dx
            contrib = (lam[:, :, k]*dXi)[None]*dXidS
            acc = np.zeros((dfdxi.shape[0]+2, dfdxi.shape[1]+2))
            for s, (a, b) in enumerate(self.SHIFT):
                acc[1+a:1+a+dfdxi.shape[0], 1+b:1+b+dfdxi.shape[1]] += contrib[s]
            lam[:, :, k-1] += acc[1:-1, 1:-1]
        dfdx[:, :, 0] = np.where(keep[:, :, 0], 0, lam[:, :, 0])
        return dfdx

class DirAM(AMFilter):
    """The AM filter along any axis-aligned build direction: the grid is turned so the build axis is last
    and points up, filtered, and turned back."""
    def __init__(self, direction, **kw):
        super().__init__(**kw); self.ax, self.sg = build_dir(direction)
    def _to(self, G):
        G = np.moveaxis(G, self.ax, 2); return G[:, :, ::-1] if self.sg < 0 else G
    def _back(self, G):
        if self.sg < 0: G = G[:, :, ::-1]
        return np.moveaxis(G, 2, self.ax)
    def forward(self, x, keep): return self._back(AMFilter.forward(self, self._to(x), self._to(keep)))
    def backward(self, d, keep): return self._back(AMFilter.backward(self, self._to(d), self._to(keep)))

def unsupported(S, direction):
    """Solid voxels (bool grid) above the first layer with no solid voxel in their 5-cell support below."""
    am = DirAM(direction); G = am._to(S.astype(float)); bad = np.zeros(G.shape, bool)
    for k in range(1, G.shape[2]):
        bad[:, :, k] = (G[:, :, k] > 0) & (am._supp(G[:, :, k-1]).max(0) < 0.5)
    return am._back(bad)

# ------------------------------------------------------------------ setup ----------------------
def load_spec(path):
    spec = json.load(open(path))
    spec["_base"] = os.path.dirname(os.path.abspath(path))
    for k in ("domain", "h", "volfrac", "fixed", "loads"):
        if k not in spec: raise SystemExit(f"spec {path}: '{k}' is missing (see reference/topopt.md)")
    mat = spec.setdefault("material", {})
    if "E" not in mat: say("material E not given: using 2500 MPa (stiffness figures scale with E; the shape does not)")
    mat.setdefault("E", 2500.0); mat.setdefault("nu", 0.35)
    build_dir(spec.get("print_dir", "+z"))
    if not 0 < spec["volfrac"] < 1: raise SystemExit("volfrac must be between 0 and 1")
    return spec

def spath(spec, p): return p if os.path.isabs(p) else os.path.join(spec["_base"], p)

def load_cases(M, spec):
    base = spec["_base"]
    keep = region(spec.get("keep"), M.ec, base); void = region(spec.get("void"), M.ec, base)
    keep &= ~void
    fixed_n = region(spec["fixed"], M.nc, base)
    if not fixed_n.any(): raise SystemExit("no voxel node lies inside the 'fixed' regions: give each region at least one voxel (h) of thickness across the surface")
    fixed = np.zeros(M.ndof, bool)
    for d in range(3): fixed[3*np.where(fixed_n)[0]+d] = True
    free = np.where(~fixed)[0]
    F = np.zeros((M.ndof, len(spec["loads"]))); W = []; LN = []
    for j, lc in enumerate(spec["loads"]):
        ln = np.zeros(len(M.nc), bool)
        for p in lc.get("parts") or [dict(region=lc.get("region"), force=lc.get("force"))]:
            lp = region(p["region"], M.nc, base) & ~fixed_n
            if not lp.any(): raise SystemExit(f"load '{lc.get('name', j)}': no free voxel node lies inside its region (widen it to at least h, and keep it out of 'fixed')")
            f = np.array(p["force"], float)
            for d in range(3): F[3*np.where(lp)[0]+d, j] += f[d]/lp.sum()
            ln |= lp
        W.append(float(lc.get("weight", 1.0))); LN.append(ln)
    return keep, void, fixed_n, free, F, np.array(W), LN

def density_filter(M, rmin):
    r = int(np.ceil(rmin))
    offs = [(a, b, c) for a in range(-r, r+1) for b in range(-r, r+1) for c in range(-r, r+1) if a*a+b*b+c*c < rmin*rmin]
    gid = -np.ones(M.n, int); gid[tuple(M.eidx.T)] = np.arange(M.ne)
    rows, cols, vals = [], [], []
    for a, b, c in offs:
        q = M.eidx + [a, b, c]
        ok = np.all((q >= 0) & (q < M.n), 1)
        e = np.where(ok)[0]; nb = gid[tuple(q[ok].T)]; good = nb >= 0
        rows.append(e[good]); cols.append(nb[good]); vals.append(np.full(good.sum(), rmin - math.sqrt(a*a+b*b+c*c)))
    H = sp.coo_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))), shape=(M.ne, M.ne)).tocsr()
    return H, np.asarray(H.sum(1)).ravel()

# ------------------------------------------------------------------ optimize -------------------
def optimize(spec, quiet=False):
    t0 = time.time()
    h = float(spec["h"]); E0 = float(spec["material"]["E"]); nu = float(spec["material"]["nu"])
    M = Model(trimesh.load(spath(spec, spec["domain"]), force="mesh"), h)
    KE = hex_KE(nu)[0]*h
    keep, void, fixed_n, free, F, W, LN = load_cases(M, spec)
    vf = float(spec["volfrac"])
    if keep.mean() >= vf: raise SystemExit(f"the keep regions alone are {keep.mean():.0%} of the domain, at or over volfrac {vf:.0%}: raise volfrac or keep less")
    if not quiet:
        say(f"grid {M.n.tolist()} at {h} mm: {M.ne} elements, {M.ndof} dofs; keep {keep.mean():.0%} of the domain, "
            f"{fixed_n.sum()} fixed nodes, {len(spec['loads'])} load case(s)")
    H, Hs = density_filter(M, float(spec.get("rmin", 1.6)))
    pdir = spec.get("print_dir", "+z")
    am = DirAM(pdir, keep_needs_support=bool(spec.get("keep_needs_support", False))) if build_dir(pdir) else None
    keepG = M.to_grid(keep).astype(bool)
    penal = float(spec.get("penal", 3.0)); Emin = 1e-6*E0; move = float(spec.get("move", 0.15))
    x = np.where(keep, 1.0, vf); x[void] = 0
    def phys(xv):
        xt = (H @ xv)/Hs; xt[keep] = 1.0; xt[void] = 0
        return M.from_grid(am.forward(M.to_grid(xt), keepG)) if am else xt
    log = []
    for it in range(int(spec.get("iters", 50))):
        xp = phys(x)
        Ee = Emin + xp**penal*(E0-Emin)
        U = solve(assemble(M, Ee, KE), F, free, M.nc, tol=1e-6)
        ue = U[M.edof]
        ce = np.einsum("eil,ij,ejl->el", ue, KE, ue)
        c = float(np.sum(W*np.sum(Ee[:, None]*ce, 0)))
        dc = -penal*xp**(penal-1)*(E0-Emin)*(ce @ W)
        dv = np.ones(M.ne)
        if am:
            dc = M.from_grid(am.backward(M.to_grid(dc), keepG)); dv = M.from_grid(am.backward(M.to_grid(dv), keepG))
        dcx = H.T @ (dc/Hs); dvx = H.T @ (dv/Hs)
        dcx = np.minimum(dcx, -1e-12*abs(dcx).max()); dvx = np.maximum(dvx, 1e-9)
        l1, l2 = 1e-9, 1e9
        while (l2-l1)/(l1+l2) > 1e-4:
            lm = 0.5*(l1+l2)
            xn = np.clip(x*np.sqrt(-dcx/(dvx*lm)), np.maximum(0, x-move), np.minimum(1, x+move))
            xn[keep] = 1; xn[void] = 0
            if phys(xn).mean() > vf: l1 = lm
            else: l2 = lm
        change = float(np.abs(xn-x).max()); x = xn
        log.append(dict(it=it, c=c, vol=float(xp.mean()), change=change, t=round(time.time()-t0, 1)))
        if not quiet: say(f"it {it:3d}  compliance {c:.4g}  vol {xp.mean():.3f}  change {change:.3f}  {time.time()-t0:.0f} s")
        if it > 15 and change < 0.01: break
    xp = phys(x)
    return M, M.to_grid(xp), keepG, log

# ------------------------------------------------------------------ mask mesh ------------------
def mask_mesh(M, rho, level=0.5, sigma=0.5, up=2):
    """Solid where rho > level, carried outward past the domain so OpenSCAD's intersection keeps the exact
    outer faces of the part."""
    from skimage import measure
    _, ind = ndi.distance_transform_edt(~M.grid_active, return_indices=True)
    R = rho[tuple(ind)]
    R = np.pad(R, 2, mode="edge"); R = np.pad(R, 1)
    if up > 1: R = ndi.zoom(R, up, order=1, grid_mode=True, mode="nearest")
    if sigma: R = ndi.gaussian_filter(R, sigma*up)
    hh = M.h/up
    v, f, _, _ = measure.marching_cubes(R, level, spacing=(hh, hh, hh))
    v = v + (M.lo - 3*M.h + 0.5*hh)
    m = trimesh.Trimesh(v, f[:, ::-1], process=True)
    if m.volume < 0: m.invert()
    trimesh.repair.fix_normals(m)
    return m

# ------------------------------------------------------------------ FEA check ------------------
def fea(mesh, spec, h=None, label=""):
    h = float(h or spec["h"])
    M = Model(mesh, h)
    E0 = float(spec["material"]["E"]); nu = float(spec["material"]["nu"])
    KEu, D = hex_KE(nu); KE = KEu*h
    keep, void, fixed_n, free, F, W, LN = load_cases(M, spec)
    U = solve(assemble(M, np.full(M.ne, E0), KE), F, free, M.nc, tol=1e-8)
    B0 = Bmat(0, 0, 0, h); Dm = D*E0
    bd = build_dir(spec.get("print_dir", "+z"))
    lay = bd[0] if bd else 2                        # tension across layers = normal stress along the build axis
    touch = np.zeros(M.ne, bool)
    fl = fixed_n.copy()
    for ln in LN: fl |= ln
    touch = fl[M.enodes].any(1)                     # elements on a support or load: point loads give false peaks
    out = dict(label=label, h=h, elements=M.ne, volume_cm3=M.ne*h**3/1000, cases=[])
    for j, lc in enumerate(spec["loads"]):
        s = (U[M.edof, j] @ B0.T) @ Dm.T
        vm = np.sqrt(0.5*((s[:, 0]-s[:, 1])**2+(s[:, 1]-s[:, 2])**2+(s[:, 2]-s[:, 0])**2) + 3*(s[:, 3]**2+s[:, 4]**2+s[:, 5]**2))
        Uj = U[:, j].reshape(-1, 3); per = []
        for p in lc.get("parts") or [dict(region=lc.get("region"), force=lc.get("force"))]:
            f = np.array(p["force"], float); fn = f/np.linalg.norm(f)
            lp = region(p["region"], M.nc, spec["_base"]) & ~fixed_n
            d = float((Uj[lp] @ fn).mean()) if lp.any() else float("nan")
            per.append(dict(disp_mm=d, stiffness_N_per_mm=float(np.linalg.norm(f)/d) if d else float("inf")))
        sel = ~touch if (~touch).any() else np.ones(M.ne, bool)
        out["cases"].append(dict(name=lc.get("name", f"case {j}"), disp_mm=float(np.mean([q["disp_mm"] for q in per])),
                                 stiffness_N_per_mm=float(np.mean([q["stiffness_N_per_mm"] for q in per])),
                                 parts=per if len(per) > 1 else None,
                                 vm_max_MPa=float(vm[sel].max()), vm_p99_MPa=float(np.percentile(vm[sel], 99)),
                                 vm_p50_MPa=float(np.median(vm[sel])),
                                 layer_tension_max_MPa=float(max(0.0, s[sel, lay].max()))))
    return out

# ------------------------------------------------------------------ printability -------------------
def to_build_frame(mesh, d):
    """Copy of the mesh turned so the build direction d points up +z."""
    m = mesh.copy()
    v = dir_vec(d)
    if not np.allclose(v, [0, 0, 1]): m.apply_transform(trimesh.geometry.align_vectors(v, [0, 0, 1]))
    return m

def overhangs(m, thr=-0.72, top=8):
    """m in build frame. Faces steeper than 45 deg below horizontal, off the bed; patches by face adjacency."""
    from scipy.sparse.csgraph import connected_components
    n = m.face_normals; a = m.area_faces; zc = m.triangles_center[:, 2]; z0 = m.bounds[0, 2]
    bad = (n[:, 2] < thr) & (zc > z0 + 0.05)
    flat = (n[:, 2] < -0.98) & (zc > z0 + 0.05)
    idx = np.where(bad)[0]; patches = []
    if len(idx):
        pos = -np.ones(len(n), int); pos[idx] = np.arange(len(idx))
        fa = m.face_adjacency; fa = fa[bad[fa[:, 0]] & bad[fa[:, 1]]]
        G = sp.coo_matrix((np.ones(len(fa)), (pos[fa[:, 0]], pos[fa[:, 1]])), shape=(len(idx), len(idx)))
        k, lab = connected_components(G, directed=False)
        for c in range(k):
            f = idx[lab == c]; ar = a[f].sum(); ctr = (m.triangles_center[f]*a[f, None]).sum(0)/ar
            patches.append(dict(area_mm2=float(ar), centre=ctr.round(1).tolist(), flat=bool(n[f, 2].min() < -0.98)))
        patches.sort(key=lambda p: -p["area_mm2"])
    return float(a[bad].sum()), float(a[flat].sum()), patches[:top]

def islands(m, dz=0.2, reach=0.45):
    """m in build frame. Slices every dz and lists polygons with nothing under them (within `reach` mm)."""
    from shapely.ops import unary_union
    z0, z1 = m.bounds[0, 2], m.bounds[1, 2]
    zs = np.arange(z0 + dz/2, z1, dz)
    secs = m.section_multiplane(plane_origin=[0, 0, 0], plane_normal=[0, 0, 1], heights=list(zs))
    prev = None; out = []
    for z, s in zip(zs, secs):
        polys = list(s.polygons_full) if s is not None else []
        if prev is not None:
            below = unary_union(prev).buffer(reach) if prev else None
            for p in polys:
                if below is None or not p.intersects(below):
                    c = p.centroid; out.append(dict(z=float(z), area_mm2=float(p.area), at=[round(c.x, 1), round(c.y, 1)]))
        prev = polys
    return out

def _sec_polys(m, z):
    """Polygons of mesh m (build frame) cut at height z, as one shapely geometry list."""
    from shapely.ops import unary_union
    s = m.section(plane_origin=[0, 0, z], plane_normal=[0, 0, 1])
    if s is None: return []
    p = s.to_2D(to_2D=np.eye(4)) if hasattr(s, "to_2D") else s.to_planar(to_2D=np.eye(4))
    if isinstance(p, tuple): p = p[0]
    u = unary_union(list(p.polygons_full))
    return [g for g in ([u] if u.geom_type == "Polygon" else list(getattr(u, "geoms", []))) if g.area > 1e-6]

def shadow(m):
    """m in build frame. Its outline seen from above (union of every face's projection)."""
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    t = m.triangles[:, :, :2]
    a = 0.5*np.abs((t[:, 1, 0]-t[:, 0, 0])*(t[:, 2, 1]-t[:, 0, 1]) - (t[:, 2, 0]-t[:, 0, 0])*(t[:, 1, 1]-t[:, 0, 1]))
    return unary_union([Polygon(q).buffer(0.01) for q in t[a > 1e-6]]).buffer(-0.01)

def bed_patches(m, dz=0.1):
    """m in build frame. The separate areas where the part touches the bed (section dz above its lowest point)."""
    return sorted(_sec_polys(m, m.bounds[0, 2] + dz), key=lambda g: -g.area)

def bed_tie(m, domain=None, width=2.0, height=3.0, res=0.25, dz=0.1):
    """m (the finished part) and domain (the most material it may have) in build frame. When the part touches the
    bed in more than one place, joins every patch to the others with thin strips along the bed (a minimum spanning
    tree of shortest routes), routed inside the domain's bed outline (else under the part's shadow), so that the
    strips only fill space the full part had. Returns (tie mesh in build frame or None, report dict)."""
    from shapely.geometry import LineString
    from shapely.ops import unary_union
    from skimage.graph import MCP_Geometric
    from skimage.draw import polygon as rasterpoly
    z0 = m.bounds[0, 2]
    P = bed_patches(m, dz)
    rep = dict(patches=[round(g.area, 1) for g in P], ties=[], after=len(P))
    if len(P) < 2: return None, rep
    sh = unary_union([shadow(m)] + P)
    if domain is not None and abs(domain.bounds[0, 2] - z0) < 0.3:
        allowed = unary_union(_sec_polys(domain, z0 + dz) + P); rep["inside"] = "domain"
    else:
        allowed = sh; rep["inside"] = "shadow"
    region_all = unary_union([allowed, sh])
    lo = np.array(region_all.bounds[:2]) - 2*res; hi = np.array(region_all.bounds[2:]) + 2*res
    n = np.ceil((hi - lo)/res).astype(int) + 1
    def rast(g):
        G = np.zeros(n[::-1], bool)
        if g.is_empty: return G
        for q in ([g] if g.geom_type == "Polygon" else [q for q in g.geoms if q.geom_type == "Polygon"]):
            for ring, val in [(q.exterior, True)] + [(r, False) for r in q.interiors]:
                xy = (np.asarray(ring.coords)[:, :2] - lo)/res
                rr, cc = rasterpoly(xy[:, 1], xy[:, 0], G.shape); G[rr, cc] = val
        return G
    A = rast(allowed); core = rast(allowed.buffer(-width/2)); SH = rast(sh)
    # inside the allowed outline first; under the part's shadow (outside it) only where nothing else joins
    cost = np.where(core, 1.0, np.where(A, 6.0, np.where(SH, 40.0, np.inf)))
    cells = []
    for g in P:
        c = rast(g.buffer(-min(res, 0.05)) if g.buffer(-min(res, 0.05)).area > 0 else g)
        if not c.any():
            cx, cy = ((np.array(g.representative_point().coords[0]) - lo)/res).round().astype(int); c[cy, cx] = True
        cost[c] = 0.05; cells.append(np.argwhere(c))
    k = len(P); D = np.full((k, k), np.inf); ends = {}; mcps = []
    for i in range(k):
        mcp = MCP_Geometric(cost, fully_connected=True); cc, _ = mcp.find_costs([tuple(x) for x in cells[i]]); mcps.append(mcp)
        for j in range(k):
            if j == i: continue
            v = cc[cells[j][:, 0], cells[j][:, 1]]; a = int(np.argmin(v)); D[i, j] = v[a]; ends[(i, j)] = tuple(cells[j][a])
    parent = list(range(k))
    def root(a):
        while parent[a] != a: a = parent[a]
        return a
    edges = sorted((D[i, j], i, j) for i in range(k) for j in range(i+1, k) if np.isfinite(D[i, j]))
    strips = []
    for d, i, j in edges:
        if root(i) == root(j): continue
        parent[root(i)] = root(j)
        path = np.array(mcps[i].traceback(ends[(i, j)]), float)
        xy = path[:, ::-1]*res + lo
        line = LineString(xy) if len(xy) > 1 else LineString([xy[0], xy[0] + 0.01])
        strip = line.simplify(res).buffer(width/2, cap_style=2, join_style=2).buffer(0.25)   # 0.25 overlap into each patch
        strip = strip.intersection(region_all.buffer(0.01))
        strips.append(strip)
        out_len = float(line.difference(allowed.buffer(0.05)).length) if rep["inside"] == "domain" else 0.0
        rep["ties"].append(dict(between=[i, j], length_mm=round(float(line.length), 1), outside_mm=round(out_len, 1),
                                at=[round(c, 1) for c in line.interpolate(0.5, normalized=True).coords[0]]))
    if not strips: return None, rep
    # close slivers between a strip's side and a foot (they leave edges that 4 faces share after the union), but
    # keep the strips off each foot's own outline except 0.3 mm into it, so nothing above a foot is filled in
    feet = unary_union(P)
    st = unary_union(strips)
    tie = unary_union([st, feet]).buffer(0.15, join_style=2).buffer(-0.15, join_style=2)
    tie = tie.intersection(st.buffer(0.5, join_style=2)).difference(feet.buffer(-0.3)).intersection(region_all)
    rep["after"] = len([1 for g in ([unary_union(P + [tie])] if unary_union(P + [tie]).geom_type == "Polygon"
                                     else unary_union(P + [tie]).geoms)])
    if rep["inside"] == "domain":
        # Cut the strips to the full part in 2D, from its outline at a dozen heights up the strip: inside it they keep
        # 0.05 mm off its faces (no face of a strip lies on a face of the part, which would leave edges shared by more
        # than two faces) and off any hole or slot that opens within the strip height; across a gap the full part had
        # too, or under a part of it that starts above the bed, they run whole and 0.3 mm into the solid on each side.
        secs = [unary_union(_sec_polys(domain, z0 + hz)) for hz in np.linspace(0.05, height - 0.05, 12)]
        inside = secs[0]
        for q in secs[1:]: inside = inside.intersection(q)
        inner = tie.intersection(inside.buffer(-0.05, join_style=2))
        gap = tie.difference(inside.buffer(0.05, join_style=2))     # outside the full part at some height in the strip
        gap = unary_union([g for g in getattr(gap, "geoms", [gap]) if g.geom_type == "Polygon" and g.area > 0.3])
        outer = tie.intersection(gap.buffer(0.35, join_style=2)) if not gap.is_empty else gap
        tie = unary_union([inner, outer])
    tie = tie.buffer(-0.02, join_style=2).buffer(0.02, join_style=2)   # pieces that only touch at a corner part
    rep["tie_area_mm2"] = round(tie.area, 1)
    # keep the strip tops off any flat face of the part (a step 3 mm up is common): coplanar tops leave bad edges
    fz = m.triangles_center[np.abs(m.face_normals[:, 2]) > 0.999, 2] - z0
    for _ in range(20):
        if not (np.abs(fz - height) < 0.05).any(): break
        height += 0.1
    rep["height"] = round(height, 2)
    meshes = []
    for q in ([tie] if tie.geom_type == "Polygon" else [g for g in getattr(tie, "geoms", []) if g.geom_type == "Polygon"]):
        if q.area < 1e-3: continue
        # 0.02 mm up from the bed: a bottom face on the part's own bed face would leave edges shared by 4 faces
        # after the union (float32 STL coordinates are never exactly equal); the first layer still takes the strip
        e = trimesh.creation.extrude_polygon(q, height - 0.02); e.apply_translation([0, 0, z0 + 0.02]); meshes.append(e)
    if not meshes: return None, rep
    return (trimesh.util.concatenate(meshes) if len(meshes) > 1 else meshes[0]), rep

def from_build_mesh(m, d):
    """A build-frame mesh back to model coordinates."""
    m = m.copy(); v = dir_vec(d)
    if not np.allclose(v, [0, 0, 1]): m.apply_transform(np.linalg.inv(trimesh.geometry.align_vectors(v, [0, 0, 1])))
    return m

def from_build(pt_xy_z, d):
    """A point in the build frame back to model coordinates."""
    v = dir_vec(d)
    if np.allclose(v, [0, 0, 1]): return list(pt_xy_z)
    R = trimesh.geometry.align_vectors(v, [0, 0, 1])
    return (np.linalg.inv(R) @ np.r_[pt_xy_z, 1])[:3].round(1).tolist()

# ------------------------------------------------------------------ slicer ------------------------
def find_slicer():
    for c in ("prusa-slicer", "PrusaSlicer", "prusa-slicer-console", os.path.expanduser("~/.local/bin/prusa-slicer"),
              os.path.expanduser("~/.local/bin/PrusaSlicer.AppImage")):
        p = shutil.which(c) or (c if os.path.isfile(c) and os.access(c, os.X_OK) else None)
        if p: return p
    return None

def slice_one(stl, d, ini, perimeters, infill):
    exe = find_slicer()
    if not exe: return None
    m = to_build_frame(trimesh.load(stl, force="mesh"), d)
    tmp = tempfile.mkdtemp(prefix="topopt_slice_")
    src = os.path.join(tmp, "part.stl"); m.export(src); g = os.path.join(tmp, "part.gcode")
    cmd = [exe, "--export-gcode", "--load", ini, "--perimeters", str(perimeters), "--fill-density", f"{infill}%",
           "--center", "150,150", "-o", g, src]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=900, env=dict(os.environ, QT_QPA_PLATFORM="offscreen"))
    if r.returncode or not os.path.exists(g):
        return dict(error=(r.stderr or r.stdout).strip().splitlines()[-1:] or ["slicer failed"])
    txt = open(g, errors="replace").read()[-20000:]
    gr = re.search(r";\s*(?:total )?filament used \[g\]\s*=\s*([\d.]+)", txt)
    tm = re.search(r";\s*estimated printing time \(normal mode\)\s*=\s*([^\n]+)", txt)
    shutil.rmtree(tmp, ignore_errors=True)
    return dict(grams=float(gr.group(1)) if gr else None, time=tm.group(1).strip() if tm else None)

# ------------------------------------------------------------------ commands --------------------
def cmd_init(a):
    m = trimesh.load(a.domain, force="mesh")
    lo, hi = m.bounds; size = hi-lo
    say(f"{a.domain}: bounds {lo.round(2).tolist()} .. {hi.round(2).tolist()}, size {size.round(2).tolist()} mm, "
        f"volume {m.volume/1000:.1f} cm3, watertight {m.is_watertight}")
    if not m.is_watertight: say("  NOT WATERTIGHT: fix the model first; the voxel inside test needs a closed solid")
    h = float(np.clip(round((m.volume/30000)**(1/3)*2)/2, 0.5, 3.0))
    spec = {"domain": os.path.relpath(a.domain, os.path.dirname(os.path.abspath(a.out)) or "."),
            "out": os.path.splitext(os.path.basename(a.domain))[0] + "_opt",
            "h": h, "rmin": 1.6, "volfrac": 0.4, "iters": 50, "penal": 3.0,
            "material": {"E": 2500, "nu": 0.35, "note": "set E for your material (MPa)"},
            "print_dir": a.dir, "keep_needs_support": True,
            "keep": [{"type": "box", "min": lo.round(2).tolist(), "max": [hi[0], hi[1], lo[2]+2*h], "why": "EXAMPLE: replace"}],
            "void": [],
            "fixed": [{"type": "box", "min": lo.round(2).tolist(), "max": [lo[0]+h, hi[1], hi[2]], "why": "EXAMPLE: where the part is held"}],
            "loads": [{"name": "EXAMPLE", "region": [{"type": "box", "min": [hi[0]-h, lo[1], lo[2]], "max": hi.round(2).tolist()}],
                       "force": [0, 0, -100], "weight": 1.0}]}
    json.dump(spec, open(a.out, "w"), indent=1)
    n = np.ceil(size/h).astype(int)
    say(f"wrote {a.out} (h {h} mm: grid {n.tolist()}, about {int(m.volume/h**3)} elements). Replace the EXAMPLE regions.")

def cmd_run(a):
    spec = load_spec(a.spec)
    out = spath(spec, spec.get("out") or os.path.splitext(os.path.basename(a.spec))[0])
    M, rho, keepG, log = optimize(spec)
    np.save(out+"_rho.npy", rho)
    json.dump(dict(lo=M.lo.tolist(), h=M.h, n=M.n.tolist(), log=log), open(out+"_log.json", "w"), indent=1)
    m = mask_mesh(M, rho, level=float(spec.get("level", 0.5)))
    m.export(out+"_mask.stl")
    dom = M.grid_active; solid = (rho > 0.5) & dom
    say(f"done: {len(log)} iterations, {solid.sum()/dom.sum():.1%} of the domain solid at 0.5")
    if build_dir(spec.get("print_dir", "+z")):
        keepS = keepG & dom
        lost = keepS & ~solid
        bad = unsupported(solid | keepS, spec.get("print_dir", "+z")) & keepS
        for what, g in (("kept voxels came out below 0.5 (keep_needs_support found no way to hold them up)", lost),
                        ("kept voxels have nothing under them within 45 deg", bad)):
            if g.any():
                pts = M.lo + (np.argwhere(g)+0.5)*M.h
                say(f"  WARNING {g.sum()} {what}: around {pts.mean(0).round(1).tolist()}, z {pts[:, 2].min():.1f}..{pts[:, 2].max():.1f}. "
                    "Give that keep a 45 deg skirt or keel (cone/hull) down to material that is held up.")
    tie_line = ""
    bt = spec.get("bed_tie", True)
    if build_dir(spec.get("print_dir", "+z")) and bt is not False:
        bt = bt if isinstance(bt, dict) else {}
        need("manifold3d")
        dom = M.mesh
        approx = boolean(dom, m, "^")                       # the part as the mask cuts it (keep shapes as voxels)
        pd = spec.get("print_dir", "+z")
        tie, rep = bed_tie(to_build_frame(approx, pd), to_build_frame(dom, pd),
                           width=float(bt.get("width", 2.0)), height=float(bt.get("height", 3.0)))
        if tie is not None:
            from_build_mesh(tie, pd).export(out + "_tie.stl")
            gap = sum(t["outside_mm"] for t in rep["ties"])
            say(f"  bed: the part touches the bed in {len(rep['patches'])} separate places; {out}_tie.stl joins them with "
                f"{len(rep['ties'])} strip(s) {bt.get('width', 2.0)} mm wide and {bt.get('height', 3.0)} mm tall (the bed contact is then "
                f"{rep['after']} area(s))" + (f"; {gap:.1f} mm of strip crosses a gap the full part had too: check nothing sits there" if gap > 0.2 else ""))
            tie_line = f' import("{os.path.basename(out)}_tie.stl", convexity=4);'
        elif len(rep["patches"]) > 1:
            say(f"  bed: the part touches the bed in {len(rep['patches'])} places and no route inside the part joins them")
    say(f"mask {os.path.basename(out)}_mask.stl: watertight {m.is_watertight}. In OpenSCAD:")
    if tie_line:
        say(f'  union() {{ intersection() {{ part(); union() {{ import("{os.path.basename(out)}_mask.stl", convexity=10); keep(); }} }}{tie_line} }}')
        say("  (part() = the exact domain model; keep() = the same keep regions drawn exactly, if any. The tie is already cut to the"
            " domain; rerun `topopt.py bedtie final.stl --domain domain.stl` on the rendered part for the exact strips.)")
    else:
        say(f'  intersection() {{ part(); union() {{ import("{os.path.basename(out)}_mask.stl", convexity=10); keep(); }} }}')
        say("  (part() = the exact domain model; keep() = the same keep regions drawn exactly, if any.)")
    say(f"then: render it, `topopt.py check {os.path.basename(a.spec)} old.stl new.stl`, `topopt.py printable new.stl --dir {spec.get('print_dir', '+z')}`")

def cmd_check(a):
    spec = load_spec(a.spec); res = []
    for p in a.stl:
        t = time.time(); r = fea(trimesh.load(p, force="mesh"), spec, h=a.h, label=p); r["seconds"] = round(time.time()-t); res.append(r)
        say(f"{p}: {r['volume_cm3']:.1f} cm3 as voxels (h {r['h']})")
        for c in r["cases"]:
            say(f"  {c['name'][:28]:28s} {c['stiffness_N_per_mm']:10.0f} N/mm  disp {c['disp_mm']*1000:7.1f} um  "
                f"von Mises p99 {c['vm_p99_MPa']:5.2f} max {c['vm_max_MPa']:5.2f} MPa  layer tension {c['layer_tension_max_MPa']:5.2f} MPa")
    if len(res) > 1:
        say("ratio to the first:")
        for r in res[1:]:
            say(f"  {r['label']}: volume {r['volume_cm3']/res[0]['volume_cm3']:.0%}; stiffness " +
                ", ".join(f"{c['name'][:18]} {c['stiffness_N_per_mm']/c0['stiffness_N_per_mm']:.0%}" for c, c0 in zip(r["cases"], res[0]["cases"])))
    outp = os.path.splitext(a.spec)[0] + "_check.json"
    json.dump(res, open(outp, "w"), indent=1); say(f"-> {outp}")

def cmd_printable(a):
    for p in a.stl:
        m = to_build_frame(trimesh.load(p, force="mesh"), a.dir)
        tot, flat, pat = overhangs(m)
        isl = islands(m); bp = bed_patches(m)
        say(f"{p} (build {a.dir}): overhang past 45 deg {tot:.0f} mm2, flat ceilings {flat:.0f} mm2, "
            f"{len(isl)} island(s) starting in mid-air, volume {m.volume/1000:.1f} cm3")
        if len(bp) > 1:
            say(f"  BED: touches the bed in {len(bp)} separate places ({', '.join(f'{g.area:.0f}' for g in bp[:8])} mm2): "
                f"small feet can rock loose; join them with `topopt.py bedtie {os.path.basename(p)} --dir={a.dir}`")
        else:
            say(f"  bed contact: one area, {bp[0].area:.0f} mm2" if bp else "  bed contact: none found")
        for q in pat[:a.top]:
            if q["area_mm2"] < 1: break
            say(f"  overhang {q['area_mm2']:6.1f} mm2 {'flat ' if q['flat'] else 'slope'} at {from_build(q['centre'], a.dir)}")
        for q in isl[:a.top]:
            say(f"  ISLAND at build height {q['z']:.1f} mm, {q['area_mm2']:.1f} mm2, at {from_build(q['at'] + [q['z']], a.dir)}")

def cmd_bedtie(a):
    need("manifold3d")
    m = to_build_frame(trimesh.load(a.stl, force="mesh"), a.dir)
    dom = to_build_frame(trimesh.load(a.domain, force="mesh"), a.dir) if a.domain else None
    tie, rep = bed_tie(m, dom, width=a.width, height=a.height)
    say(f"{a.stl} (build {a.dir}): touches the bed in {len(rep['patches'])} place(s) {rep['patches'][:10]} mm2")
    if tie is None:
        say("  nothing to join" if len(rep["patches"]) < 2 else "  no route between the patches inside the allowed area")
        return 0
    out = a.out or os.path.splitext(a.stl)[0] + "_tie.stl"
    from_build_mesh(tie, a.dir).export(out)
    u = boolean(m, tie, "+"); u.merge_vertices()
    if not u.is_watertight:
        say("  WARNING: the part with the strips is not a clean solid (edges shared by more than 2 faces): check it in OpenSCAD")
    for t in rep["ties"]:
        say(f"  tie {t['length_mm']:5.1f} mm between patches {t['between'][0]} and {t['between'][1]}, middle at "
            f"{[round(c, 1) for c in from_build(t['at'] + [m.bounds[0, 2]], a.dir)]}" +
            (f"; {t['outside_mm']} mm of it crosses a gap the full part had too: check nothing sits there, or snip it off"
             if t.get("outside_mm", 0) > 0.2 else ""))
    say(f"  -> {out}: strips {a.width} mm wide, {rep.get('height', a.height)} mm tall from the bed, routed inside the "
        f"{'domain outline' if rep['inside'] == 'domain' else 'part shadow'}; the bed contact is then "
        f"{rep['after']} area(s), {rep['tie_area_mm2']} mm2 of strip.")
    say(f'  OpenSCAD: union() {{ part_opt(); import("{os.path.basename(out)}", convexity=4); }}')
    if rep["inside"] == "domain":
        say("  (the strips are already cut to the full part, so they keep its holes open; where they stay inside its outline they"
            " only fill space the full part had and can't foul a mating part. Snip them off after printing or leave them.)")
    else:
        say("  (no --domain given: the strips run under the part's shadow; check nothing mates there, or snip them off after printing)")
    return 0

def cmd_slice(a):
    if not find_slicer():
        say("PrusaSlicer not found (prusa-slicer on PATH). Install it (Debian/Ubuntu: `sudo apt install prusa-slicer`, "
            "or the AppImage as ~/.local/bin/prusa-slicer) to measure grams and time; meanwhile compare volumes.")
        return 3
    ini = a.ini or os.path.join(HERE, "topopt_slicer.ini")
    rows = []
    for p in a.stl:
        r = slice_one(p, a.dir, ini, a.perimeters, a.infill); rows.append(r)
        if r.get("error"): say(f"{p}: slicer failed: {r['error'][0]}"); continue
        say(f"{p}: {r['grams']} g, {r['time']}  ({a.perimeters} walls, {a.infill}% infill, {os.path.basename(ini)})")
    return 0

# ------------------------------------------------------------------ selftest ----------------------
def boolean(a, b, op="^"):
    """a AND (^) / OR (+) / MINUS (-) b with manifold3d (also the selftest's stand-in for OpenSCAD)."""
    if not len(a.faces) or not len(b.faces): return a if op in "+-" else trimesh.Trimesh()
    need("manifold3d"); import manifold3d as mf
    mk = lambda m: mf.Manifold(mf.Mesh(vert_properties=np.asarray(m.vertices, np.float32), tri_verts=np.asarray(m.faces, np.uint32)))
    r = {"^": lambda: mk(a) ^ mk(b), "+": lambda: mk(a) + mk(b), "-": lambda: mk(a) - mk(b)}[op]().to_mesh()
    return trimesh.Trimesh(np.asarray(r.vert_properties)[:, :3], np.asarray(r.tri_verts), process=True)

def selftest():
    res = []; d = tempfile.mkdtemp(prefix="topopt_selftest_"); t0 = time.time()
    rng = np.random.default_rng(1)
    # 1. AM filter gradients against finite differences, every build direction
    worst = 0.0
    for dr in DIRS:
        am = DirAM(dr); x = rng.uniform(0.05, 0.95, (5, 4, 6)); keep = np.zeros_like(x, bool); keep[1, 1, 2] = True
        w = rng.normal(size=x.shape)
        f = lambda v: float((am.forward(v, keep)*w).sum())
        am.forward(x, keep); g = am.backward(w.copy(), keep)
        for _ in range(6):
            i = tuple(rng.integers(0, s) for s in x.shape); e = 1e-6; xp = x.copy(); xm = x.copy(); xp[i] += e; xm[i] -= e
            fd = (f(xp)-f(xm))/(2*e); worst = max(worst, abs(fd-g[i])/max(1e-6, abs(fd)+abs(g[i])))
    res.append((f"AM filter gradients match finite differences in all 6 build directions (worst rel. error {worst:.1e})", worst < 1e-4))
    # 2. FEA: an axial bar against E*A/L
    trimesh.creation.box([40, 10, 10]).apply_translation([20, 5, 5]).export(os.path.join(d, "bar.stl"))
    bar = {"domain": "bar.stl", "h": 1.0, "volfrac": 0.5, "material": {"E": 3000, "nu": 0.0},
           "fixed": [{"type": "box", "min": [-1, -1, -1], "max": [0.01, 11, 11]}],
           "loads": [{"name": "pull", "region": [{"type": "box", "min": [39.99, -1, -1], "max": [41, 11, 11]}], "force": [100, 0, 0]}]}
    json.dump(bar, open(os.path.join(d, "bar.json"), "w"))
    r = fea(trimesh.load(os.path.join(d, "bar.stl")), load_spec(os.path.join(d, "bar.json")))
    k = r["cases"][0]["stiffness_N_per_mm"]; s = r["cases"][0]["vm_p50_MPa"]
    res.append((f"FEA: axial bar stiffness {k:.0f} N/mm vs E*A/L 7500, median stress {s:.3f} vs F/A 1.000 MPa", abs(k/7500-1) < 0.03 and abs(s-1) < 0.02))
    # 3. a small cantilever with a kept boss, printed +z and +x
    trimesh.creation.box([60, 10, 30]).apply_translation([30, 5, 15]).export(os.path.join(d, "cant.stl"))
    trimesh.creation.cylinder(radius=4, height=10, sections=32).apply_transform(
        trimesh.transformations.rotation_matrix(math.pi/2, [1, 0, 0])).apply_translation([55, 5, 25]).export(os.path.join(d, "boss.stl"))
    for dr in ("+z", "+x"):
        cant = {"domain": "cant.stl", "out": f"cant{dr[1]}", "h": 2.0, "rmin": 1.6, "volfrac": 0.35, "iters": 30,
                "material": {"E": 3000, "nu": 0.35}, "print_dir": dr, "keep_needs_support": dr == "+x",
                "keep": [{"type": "stl", "file": "boss.stl"}],
                "fixed": [{"type": "box", "min": [-1, -1, -1], "max": [0.01, 11, 31]}],
                "loads": [{"name": "down", "region": [{"type": "cyl", "axis": "y", "c": [55, 25], "r": [0, 4], "span": [-1, 11]}], "force": [0, 0, -200]},
                          {"name": "side", "region": [{"type": "cyl", "axis": "y", "c": [55, 25], "r": [0, 4], "span": [-1, 11]}], "force": [-100, 0, 0], "weight": 0.5}]}
        json.dump(cant, open(os.path.join(d, f"cant{dr[1]}.json"), "w"))
        spec = load_spec(os.path.join(d, f"cant{dr[1]}.json"))
        M, rho, keepG, log = optimize(spec, quiet=True)
        vol = M.from_grid(rho).mean()
        res.append((f"optimize {dr}: volume {vol:.3f} reaches the target 0.35, compliance fell {log[0]['c']/log[-1]['c']:.0f}x",
                    abs(vol-0.35) < 0.02 and log[-1]["c"] < log[0]["c"]/3))
        S = (rho > 0.5) & M.grid_active; bad = int(unsupported(S, dr).sum()); tot = int(S.sum())
        res.append((f"optimize {dr}: every solid voxel stands on its 45 deg cone ({bad} of {tot} do not)", bad <= 0.01*tot))
        kept = region(spec["keep"], M.ec, d)
        if not spec["keep_needs_support"]:
            res.append((f"optimize {dr}: kept boss stays solid (min density {M.from_grid(rho)[kept].min():.2f})", M.from_grid(rho)[kept].min() > 0.99))
        mm = mask_mesh(M, rho)
        cut = boolean(trimesh.load(os.path.join(d, "cant.stl")), mm)
        if dr == "+z":
            res.append((f"mask is one watertight solid (watertight {mm.is_watertight}, bodies {len(mm.split(only_watertight=False))})",
                        mm.is_watertight and len(mm.split(only_watertight=False)) == 1))
            full = mask_mesh(M, np.where(M.grid_active, 1.0, 0.0))
            inside = full.contains(trimesh.load(os.path.join(d, "cant.stl")).vertices*0.999 + 0.0005*np.array([60, 10, 30]))
            res.append((f"a fully solid density gives a mask that covers the whole domain ({inside.mean():.0%} of its corners)", inside.all()))
            r = fea(cut, spec); k = r["cases"][0]["stiffness_N_per_mm"]
            res.append((f"FEA of the optimized part runs: {k:.0f} N/mm downward, {cut.volume/18000:.0%} of the block", k > 0 and cut.volume < 0.5*18000))
    # 4. printability checks on known shapes
    t = boolean(trimesh.creation.box([10, 10, 10]).apply_translation([0, -5, 5]),
                trimesh.creation.box([30, 10, 2]).apply_translation([0, -5, 11]), "+")   # a T in x-z, 10 deep in y (-10..0)
    tot, flat, pat = overhangs(t)
    res.append((f"printable: a T shape has 200 mm2 of flat ceiling under its arms (got {flat:.0f}), no islands", abs(flat-200) < 1 and not islands(t)))
    fl = trimesh.util.concatenate([trimesh.creation.box([10, 10, 4]).apply_translation([0, 0, 2]),
                                   trimesh.creation.box([6, 6, 4]).apply_translation([20, 0, 8])])
    isl = islands(fl)
    res.append((f"printable: a block floating 6 mm up is an island (found {len(isl)} at z {isl[0]['z'] if isl else '-'})", len(isl) == 1 and abs(isl[0]["z"]-6.1) < 0.2))
    tz = to_build_frame(t, "-y"); top = tz.vertices[np.argmax(tz.vertices[:, 2])]
    res.append(("printable: build direction -y turns the part so -y points up", abs(tz.extents[2]-10) < 1e-6
                and abs(from_build(top, "-y")[1] + 10) < 1e-6))
    # 5. bed ties: an arch on two feet is joined along the bed, round a hole, and a floating block is left alone
    dom = boolean(trimesh.creation.box([40, 10, 14]).apply_translation([15, 0, 7]),
                  trimesh.creation.cylinder(radius=2, height=40, sections=32).apply_translation([15, 0, 0]), "-")
    arch = boolean(dom, boolean(trimesh.creation.box([6, 10, 14]).apply_translation([0, 0, 7]),
                                trimesh.creation.box([6, 10, 14]).apply_translation([30, 0, 7]), "+"), "^")
    arch = boolean(arch, boolean(dom, trimesh.creation.box([40, 10, 4]).apply_translation([15, 0, 12]), "^"), "+")
    tie, rep = bed_tie(arch, dom, width=2.0, height=3.0)
    hole = trimesh.creation.cylinder(radius=2, height=40, sections=32).apply_translation([15, 0, 0])
    ok = tie is not None and rep["after"] == 1 and len(rep["patches"]) == 2
    res.append((f"bedtie: two feet joined into one bed area ({len(rep['patches'])} -> {rep['after']}), strips "
                f"{tie.bounds[1, 2] if tie is not None else '-'} mm tall", ok and abs(tie.bounds[1, 2] - 3.0) < 1e-6 and tie.bounds[0, 2] >= -1e-6))
    res.append((f"bedtie: the strip goes round a hole in the full part (overlap {boolean(tie, hole, '^').volume if tie is not None else '-'} mm3)",
                tie is not None and boolean(tie, hole, "^").volume < 1e-3))
    fl2 = trimesh.util.concatenate([arch, trimesh.creation.box([4, 4, 4]).apply_translation([15, 20, 10])])
    res.append((f"bedtie: a block floating above the bed is not a bed patch ({len(bed_patches(fl2))} patches)", len(bed_patches(fl2)) == 2))
    one = trimesh.creation.box([10, 10, 10]).apply_translation([0, 0, 5])
    res.append(("bedtie: a part on one foot gets no strip", bed_tie(one, None)[0] is None))
    # 6. the slicer, when there is one
    if find_slicer():
        trimesh.creation.box([20, 20, 20]).apply_translation([0, 0, 10]).export(os.path.join(d, "cube.stl"))
        r = slice_one(os.path.join(d, "cube.stl"), "+z", os.path.join(HERE, "topopt_slicer.ini"), 3, 25)
        res.append((f"slice: PrusaSlicer reports grams and time for a 20 mm cube ({r})", bool(r and r.get("grams") and r.get("time"))))
    else:
        say("  (PrusaSlicer not installed: slice not tested)")
    ok = all(r[1] for r in res)
    for name, r in res: say(("  ok   " if r else "  FAIL ") + name)
    say(f"selftest: {'PASS' if ok else 'FAIL (outputs in ' + d + ')'} in {time.time()-t0:.0f} s")
    if ok: shutil.rmtree(d, ignore_errors=True)
    return 0 if ok else 1

# ------------------------------------------------------------------ main ----------------------------
def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["--selftest"]: return selftest()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = ap.add_subparsers(dest="cmd", required=True)
    p = s.add_parser("init"); p.add_argument("domain"); p.add_argument("--out", default="topopt_spec.json"); p.add_argument("--dir", default="+z")
    p = s.add_parser("run"); p.add_argument("spec")
    p = s.add_parser("check"); p.add_argument("spec"); p.add_argument("stl", nargs="+"); p.add_argument("--h", type=float)
    p = s.add_parser("printable"); p.add_argument("stl", nargs="+"); p.add_argument("--dir", default="+z"); p.add_argument("--top", type=int, default=6)
    p = s.add_parser("bedtie"); p.add_argument("stl"); p.add_argument("--domain"); p.add_argument("--dir", default="+z")
    p.add_argument("--width", type=float, default=2.0); p.add_argument("--height", type=float, default=3.0); p.add_argument("--out")
    p = s.add_parser("slice"); p.add_argument("stl", nargs="+"); p.add_argument("--dir", default="+z"); p.add_argument("--ini")
    p.add_argument("--perimeters", type=int, default=3); p.add_argument("--infill", type=int, default=25)
    a = ap.parse_args(argv)
    if getattr(a, "dir", None): build_dir(a.dir)
    return {"init": cmd_init, "run": cmd_run, "check": cmd_check, "printable": cmd_printable, "bedtie": cmd_bedtie, "slice": cmd_slice}[a.cmd](a) or 0

if __name__ == "__main__":
    sys.exit(main())
