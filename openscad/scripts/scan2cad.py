#!/usr/bin/env python3
"""scan2cad.py - turn a 3D scan or mesh into a parametric solid: .scad + true STEP.

Usage:  python3 -I scan2cad.py COMMAND ...   (outputs go next to the input file)

  inspect   MESH                       stats, bodies, open/watertight, resolution, 6-view PNG
  align     MESH [--pca] [--flip]      fit the revolution axis -> MESH_aligned.stl (axis = Z, wider end at z=0)
  circles   MESH --z Z[,Z..]           circle fit per slice: holes, PCD, gaps, spacings, EVEN/UNEVEN, mirror line
  rotate    MESH --deg D [--centre=X,Y] [--out F]   shift a centre to the origin, spin about Z
  profile   MESH [--wedges A,B..]      r-z profile PNG + flat faces + radii per z band
  outline   MESH --z ZA,ZB --to Z0,Z1  non-round flange outline r(theta), draft extrapolated -> JSON
  build     SPEC.json [--no-step] [--no-stl]   -> NAME.scad, NAME.stl (render.sh), NAME.step (CadQuery)
  deviation SCAN MODEL.stl [--bands z,z..] [--exclude-z A:B]   scan-to-model distance per z band
  --selftest                           synthetic tilted scan with planted features; must end PASS

Needs trimesh, scipy, matplotlib, fast_simplification, rtree, networkx (installed on first run);
cadquery for STEP (installed on first build). Lengths in mm.
"""
import sys, os, json, math, argparse, subprocess, shutil
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))

def need(*mods):
    import importlib.util
    miss = [m for m in mods if importlib.util.find_spec(m) is None]
    if miss:
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--break-system-packages"] + miss, check=False)
        importlib.invalidate_caches()

need("trimesh", "scipy", "matplotlib", "fast_simplification", "rtree", "networkx")
import trimesh
import matplotlib; matplotlib.use("Agg"); import matplotlib.pyplot as plt

def say(*a): print(*a, flush=True)
def load(p): return trimesh.load(p, force="mesh")
def nums(s): return [float(t) for t in s.split(",")]

def fit_circle(p):
    A = np.c_[2*p[:, 0], 2*p[:, 1], np.ones(len(p))]
    x = np.linalg.lstsq(A, (p**2).sum(1), rcond=None)[0]
    r = math.sqrt(max(x[2] + x[0]**2 + x[1]**2, 0))
    return x[0], x[1], r, float((np.hypot(p[:, 0]-x[0], p[:, 1]-x[1]) - r).std())

def loops(m, z):
    s = m.section([0, 0, 1], [0, 0, z])
    return [] if s is None else [e[:, :2] for e in s.discrete]

def views(m, out, title=""):
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection
    if len(m.faces) > 80000: m = m.simplify_quadric_decimation(face_count=80000)
    v, f = m.vertices, m.faces
    L = np.array([.4, -.6, .7]); L /= np.linalg.norm(L)
    sh = np.clip(m.face_normals @ L, 0, 1)*.75 + .2
    fig = plt.figure(figsize=(14, 9)); c = m.bounds.mean(0); r = m.extents.max()/2
    for i, (el, az, t) in enumerate([(25, -60, "iso"), (0, -90, "front (-Y)"), (90, -90, "top"),
                                     (0, 0, "right (+X)"), (-90, -90, "bottom"), (25, 120, "iso back")]):
        ax = fig.add_subplot(2, 3, i+1, projection="3d")
        ax.add_collection3d(Poly3DCollection(v[f], facecolors=plt.cm.gray(sh), edgecolor="none"))
        ax.set_xlim(c[0]-r, c[0]+r); ax.set_ylim(c[1]-r, c[1]+r); ax.set_zlim(c[2]-r, c[2]+r)
        ax.view_init(el, az); ax.set_title(t); ax.set_box_aspect((1, 1, 1))
    fig.suptitle(title); plt.tight_layout(); plt.savefig(out, dpi=65); plt.close()

def stem(p): return os.path.splitext(p)[0]

# ------------------------------------------------------------------ core ---------
def fit_axis(m, pca=False):
    """Revolution axis: every surface normal line meets the axis, n . (a x (p - c)) = 0."""
    from scipy.optimize import least_squares
    rng = np.random.default_rng(0)
    idx = rng.choice(len(m.faces), min(200000, len(m.faces)), replace=False)
    p, n, w = m.triangles_center[idx], m.face_normals[idx], m.area_faces[idx]
    c0 = (p*w[:, None]).sum(0)/w.sum()
    n = n*np.sqrt(w/np.median(w))[:, None]   # area-weighted: noisy slivers count little
    _, V = np.linalg.eigh(np.cov((p - c0).T, aweights=w))
    if pca: return V[:, 0], c0, None
    def unit(th, ph): return np.array([math.sin(th)*math.cos(ph), math.sin(th)*math.sin(ph), math.cos(th)])
    best = None
    for k in range(3):  # start from each principal direction, keep the best fit
        a0 = V[:, k]
        x0 = [math.acos(np.clip(a0[2], -1, 1)), math.atan2(a0[1], a0[0]), *c0]
        res = lambda x: np.einsum("ij,ij->i", n, np.cross(unit(x[0], x[1]), p - x[2:5]))
        r = least_squares(res, x0, loss="soft_l1", f_scale=0.5)
        score = float(np.median(abs(r.fun)))
        if best is None or score < best[0]: best = (score, r.x)
    x = best[1]
    for tol in (2.0, 0.7, 0.4):  # refit on surfaces that are truly turned (drops flats' sides, ears, holes)
        r0 = np.abs(np.einsum("ij,ij->i", n, np.cross(unit(x[0], x[1]), p - x[2:5])))
        k = r0 < tol
        if k.sum() < 500: break
        pk, nk = p[k], n[k]
        x = least_squares(lambda x: np.einsum("ij,ij->i", nk, np.cross(unit(x[0], x[1]), pk - x[2:5])), x, loss="soft_l1", f_scale=0.2).x
    r0 = np.abs(np.einsum("ij,ij->i", m.face_normals[idx], np.cross(unit(x[0], x[1]), p - x[2:5])))
    o = np.argsort(r0); cw = np.cumsum(w[o])/w.sum()
    return unit(x[0], x[1]), x[2:5], float(r0[o][np.searchsorted(cw, 0.5)])   # area-weighted median

def big_end_down(m):
    """True when the wider end is already at z=0."""
    v = m.vertices; z = v[:, 2]; r = np.hypot(v[:, 0], v[:, 1]); h = np.ptp(z)
    return r[z < z.min() + 0.08*h].max() >= r[z > z.max() - 0.08*h].max()

def to_axis_frame(m, ax, c, flip=False):
    z = ax/np.linalg.norm(ax) * (-1 if flip else 1)
    x = np.cross([0, 0, 1], z) if abs(z[2]) < .99 else np.array([1., 0, 0])
    x /= np.linalg.norm(x); R = np.array([x, np.cross(z, x), z])
    v = (m.vertices - c) @ R.T; zmin = v[:, 2].min(); v[:, 2] -= zmin
    return trimesh.Trimesh(v, m.faces, process=False), R, float(zmin)

def rotate_mesh(m, deg, centre=None):
    t = math.radians(deg); M = np.array([[math.cos(t), -math.sin(t), 0], [math.sin(t), math.cos(t), 0], [0, 0, 1]])
    v = m.vertices.copy()
    if centre is not None: v[:, :2] -= np.asarray(centre)
    return trimesh.Trimesh(v @ M.T, m.faces, process=False)

def find_centre(m, zs, minpts=60):
    cand = []
    for z in zs:
        for e in loops(m, z):
            if len(e) < minpts: continue
            cx, cy, r, sd = fit_circle(e)
            if math.hypot(cx, cy) < 2 and sd < 0.05*r: cand.append((sd/r, cx, cy, z, 2*r))
    return min(cand) if cand else None

def circ_phase(ang, base):
    """Common phase of angles that repeat every `base` degrees (wrap-safe), in [0, base)."""
    t = np.radians(np.asarray(ang)*360/base)
    return float((math.degrees(math.atan2(np.sin(t).mean(), np.cos(t).mean()))*base/360) % base)

def analyse_pattern(holes):
    """holes: list of (x, y, r) relative to the centre -> dict describing the pattern."""
    h = sorted(holes, key=lambda t: math.atan2(t[1], t[0])); P = np.array([t[:2] for t in h]); n = len(P)
    ang = np.degrees(np.arctan2(P[:, 1], P[:, 0])); d = np.hypot(P[:, 0], P[:, 1])
    gaps = np.diff(np.r_[ang, ang[0]+360])
    out = dict(n=n, centres=P.round(3).tolist(), dia=[round(2*t[2], 3) for t in h], angles=ang.round(2).tolist(),
               pcd=float(2*d.mean()), pcd_min=float(2*d.min()), pcd_max=float(2*d.max()), gaps=gaps.round(2).tolist(),
               spacing=[round(float(np.linalg.norm(P[i]-P[(i+1) % n])), 3) for i in range(n)])
    base = 360/round(360/gaps.min()); mult = gaps/base
    if np.ptp(gaps) < 1.0:
        out.update(kind="EVEN", count=n, phase=circ_phase(ang, 360/n))
    elif np.all(abs(mult - np.round(mult)) < 0.03) and round(360/base) <= 24:
        N = int(round(360/base)); ph = circ_phase(ang, base); have = set((np.round((ang - ph)/base) % N).astype(int))
        out.update(kind="EVEN_MISSING", count=N, phase=ph,
                   missing=[float(round(((ph + k*base + 180) % 360) - 180, 2)) for k in range(N) if k not in have])
    else:
        out.update(kind="UNEVEN", count=n)
    best = None
    for t in np.arange(0, 180, 0.05):  # mirror line that maps the pattern onto itself best
        u = np.array([math.cos(math.radians(t)), math.sin(math.radians(t))]); Q = 2*(P@u)[:, None]*u - P
        err = max(np.min(np.linalg.norm(P - q, axis=1)) for q in Q)
        if best is None or err < best[0]: best = (err, t)
    out.update(mirror_deg=float(best[1]), mirror_err=float(best[0]))
    return out

def measure_circles(m, zs, centre=None, minpts=60):
    C = np.zeros(2) if centre is None else np.asarray(centre)
    res = []
    for z in zs:
        rows, holes = [], []
        for e in loops(m, z):
            if len(e) < minpts: continue
            cx, cy, r, sd = fit_circle(e); cx -= C[0]; cy -= C[1]
            rnd = sd < 0.05*r + 0.05; d = math.hypot(cx, cy)
            rows.append(dict(x=cx, y=cy, dist=d, ang=math.degrees(math.atan2(cy, cx)), dia=2*r, sd=sd, round=rnd))
            if rnd and d > 2: holes.append((cx, cy, r))
        res.append(dict(z=z, loops=rows, pattern=analyse_pattern(holes) if len(holes) >= 2 else None))
    return res

def measure_outline(m, za, zb, t0, t1, step=1.0):
    from scipy.ndimage import median_filter
    g = np.arange(-180, 180, step)
    def rr(z):
        L = [e for e in loops(m, z) if len(e) > 50]
        if not L: raise SystemExit(f"no section at z={z}: the scan is open there, try another height")
        e = max(L, key=lambda e: np.ptp(e[:, 0])*np.ptp(e[:, 1]))
        th = np.degrees(np.arctan2(e[:, 1], e[:, 0])); r = np.hypot(e[:, 0], e[:, 1]); o = np.argsort(th)
        return median_filter(np.interp(g, th[o], r[o], period=360), 5, mode="wrap")
    ra, rb = rr(za), rr(zb); k = (rb - ra)/(zb - za)
    return dict(z0=t0, z1=t1, step=step, start=-180, r0=np.round(ra + k*(t0 - za), 3).tolist(),
                r1=np.round(ra + k*(t1 - za), 3).tolist(), draft=float(np.mean(rb - ra)/(zb - za)), rmin=float(ra.min()), rmax=float(ra.max()))

def deviation(scan, mdl, n=150000, exclude=(), seed=1):
    v = scan.vertices; p = v[np.random.default_rng(seed).choice(len(v), min(n, len(v)), replace=False)]
    for z0, z1 in exclude: p = p[(p[:, 2] < z0) | (p[:, 2] > z1)]
    _, d, _ = trimesh.proximity.closest_point(mdl, p)
    return p, d

# ------------------------------------------------------------------ build --------
def expand_profile(prof, arc_n=12):
    """[r,z] | {"arc":[mid,end]} | {"spline":[pts]} -> polyline for OpenSCAD."""
    pts = []
    for it in prof:
        if isinstance(it, dict) and "arc" in it:
            p0 = np.array(pts[-1], float); p1, p2 = np.array(it["arc"][0], float), np.array(it["arc"][1], float)
            A = 2*np.array([p1-p0, p2-p0]); c = np.linalg.solve(A, [p1@p1-p0@p0, p2@p2-p0@p0]); R = np.linalg.norm(p0-c)
            a0, a1, a2 = [math.atan2(q[1]-c[1], q[0]-c[0]) for q in (p0, p1, p2)]
            sw = (a2 - a0) % (2*math.pi)
            if not (a1 - a0) % (2*math.pi) < sw: sw -= 2*math.pi
            pts += [[c[0]+R*math.cos(a0+sw*i/arc_n), c[1]+R*math.sin(a0+sw*i/arc_n)] for i in range(1, arc_n+1)]
        elif isinstance(it, dict) and "spline" in it:
            from scipy.interpolate import CubicSpline
            P = np.array([pts[-1]] + it["spline"], float); s = np.r_[0, np.cumsum(np.linalg.norm(np.diff(P, axis=0), axis=1))]
            pts += [list(q) for q in CubicSpline(s, P)(np.linspace(0, s[-1], 6*len(P)))[1:]]
        else: pts.append([float(it[0]), float(it[1])])
    return pts

def hole_centres(h):
    if "at" in h: return [tuple(p) for p in h["at"]]
    return [(h["pcd"]/2*math.cos(math.radians(h.get("phase", 0)+k*360/h["n"])),
             h["pcd"]/2*math.sin(math.radians(h.get("phase", 0)+k*360/h["n"]))) for k in range(h["n"])]

def lofts_of(S, root):
    out = []
    for lo in S.get("lofts", []):
        o = dict(json.load(open(os.path.join(root, lo["file"])))) if "file" in lo else dict(lo)
        o["label"] = lo.get("label", "outline"); o["spline_every_deg"] = lo.get("spline_every_deg", 2); out.append(o)
    return out

def write_scad(S, root, path):
    f = lambda v: "%.3f" % v
    L = [f"// {S['name']} - generated by scan2cad.py build; edit the spec and rebuild, or edit here.",
         "// Origin on the turning axis, z = 0 at the bottom face. Units mm.", f"$fn = {S.get('fn', 128)};", "",
         "// revolved profile [r,z] (arcs and splines sampled)",
         "profile = [" + ",".join(f"[{f(p[0])},{f(p[1])}]" for p in expand_profile(S["profile"])) + "];"]
    lofts = lofts_of(S, root)
    for i, o in enumerate(lofts):
        L += [f"// loft {i}: {o['label']} - radius every {o['step']} deg from {o['start']} deg, at z0 and z1",
              f"loft{i}_z0 = {o['z0']}; loft{i}_z1 = {o['z1']};",
              f"loft{i}_r0 = [" + ",".join(f(x) for x in o["r0"]) + "];", f"loft{i}_r1 = [" + ",".join(f(x) for x in o["r1"]) + "];"]
    for i, h in enumerate(S.get("holes", [])):
        L += [f"// holes {i}: {h.get('label', '')}",
              f"holes{i}_d = {h['d']}; holes{i}_z0 = {h['z0']}; holes{i}_z1 = {h['z1']};" +
              (f" holes{i}_csk = [{h['csk'][0]},{h['csk'][1]}];  // top chamfer [dia, depth]" if "csk" in h else ""),
              f"holes{i}_at = [" + ",".join(f"[{f(x)},{f(y)}]" for x, y in hole_centres(h)) + "];"]
    L += ["", "module lofted(r0,r1,z0,z1,a0){ n=len(r0); st=360/n;",
          "  pb=[for(i=[0:n-1]) [r0[i]*cos(a0+i*st),r0[i]*sin(a0+i*st),z0]];",
          "  pt=[for(i=[0:n-1]) [r1[i]*cos(a0+i*st),r1[i]*sin(a0+i*st),z1]];",
          "  polyhedron(concat(pb,pt), concat([[for(i=[0:n-1]) i]],[[for(i=[n-1:-1:0]) n+i]],",
          "    [for(i=[0:n-1]) let(j=(i+1)%n) [i,n+i,n+j,j]])); }", "",
          "difference(){", "  union(){", "    rotate_extrude() polygon(profile);"]
    L += [f"    lofted(loft{i}_r0,loft{i}_r1,loft{i}_z0,loft{i}_z1,{o['start']});" for i, o in enumerate(lofts)]
    L.append("  }")
    for i, h in enumerate(S.get("holes", [])):
        L.append(f"  for(p=holes{i}_at) translate([p[0],p[1],holes{i}_z0]) cylinder(d=holes{i}_d,h=holes{i}_z1-holes{i}_z0,$fn=64);")
        if "csk" in h:
            L.append(f"  for(p=holes{i}_at) translate([p[0],p[1],holes{i}_z1-holes{i}_csk[1]]) "
                     f"cylinder(d1=holes{i}_d,d2=holes{i}_csk[0]+0.2,h=holes{i}_csk[1]+0.1,$fn=64);")
    L.append("}")
    open(path, "w").write("\n".join(L) + "\n")

def write_step(S, root, path):
    need("cadquery"); import cadquery as cq
    prof = S["profile"]; wp = cq.Workplane("XZ").moveTo(*prof[0])
    for it in prof[1:]:
        if isinstance(it, dict) and "arc" in it: wp = wp.threePointArc(tuple(it["arc"][0]), tuple(it["arc"][1]))
        elif isinstance(it, dict) and "spline" in it: wp = wp.spline([tuple(p) for p in it["spline"]], includeCurrent=True)
        else: wp = wp.lineTo(*it)
    body = wp.close().revolve(360, (0, 0, 0), (0, 1, 0))
    for o in lofts_of(S, root):
        sub = max(1, int(round(o["spline_every_deg"]/o["step"])))
        def ring(rr, z):
            return [cq.Vector(rr[i]*math.cos(math.radians(o["start"]+i*o["step"])),
                              rr[i]*math.sin(math.radians(o["start"]+i*o["step"])), z) for i in range(0, len(rr), sub)]
        w0 = cq.Wire.assembleEdges([cq.Edge.makeSpline(ring(o["r0"], o["z0"]), periodic=True)])
        w1 = cq.Wire.assembleEdges([cq.Edge.makeSpline(ring(o["r1"], o["z1"]), periodic=True)])
        body = body.union(cq.Workplane().add(cq.Solid.makeLoft([w0, w1], True)))
    for h in S.get("holes", []):
        for x, y in hole_centres(h):
            body = body.cut(cq.Workplane().add(cq.Solid.makeCylinder(h["d"]/2, h["z1"]-h["z0"], cq.Vector(x, y, h["z0"]))))
            if "csk" in h:
                body = body.cut(cq.Workplane().add(cq.Solid.makeCone(h["d"]/2, (h["csk"][0]+0.2)/2, h["csk"][1]+0.1,
                                                                     cq.Vector(x, y, h["z1"]-h["csk"][1]))))
    s = body.val(); bb = s.BoundingBox(); nsol = len(body.solids().vals())
    cq.exporters.export(body, path)
    cq.exporters.export(body, stem(path) + "_step.stl", tolerance=0.02, angularTolerance=0.1)
    return dict(valid=s.isValid(), solids=nsol, vol=s.Volume(), bbox=(bb.xlen, bb.ylen, bb.zlen))

def build(spec, stl=True, step=True):
    S = json.load(open(spec)); root = os.path.dirname(os.path.abspath(spec)); base = os.path.join(root, S["name"])
    write_scad(S, root, base + ".scad"); say("scad ->", base + ".scad")
    out = dict(scad=base + ".scad")
    if stl:
        r = subprocess.run(["bash", os.path.join(HERE, "render.sh"), base + ".scad", "--no-png"], capture_output=True, text=True)
        lines = [l for l in (r.stdout + r.stderr).splitlines() if any(k in l for k in ("bbox", "ERROR", "WATERTIGHT", "MANIFOLD", "STL"))]
        for l in lines: say(l)
        out["stl"] = base + ".stl" if r.returncode == 0 else None
    if step:
        st = write_step(S, root, base + ".step"); out["step"] = base + ".step"; out["step_info"] = st
        say(f"STEP -> {base}.step  valid {st['valid']}  solids {st['solids']}  vol {st['vol']:.0f} mm3  "
            f"bbox {st['bbox'][0]:.2f} x {st['bbox'][1]:.2f} x {st['bbox'][2]:.2f}  (+ {S['name']}_step.stl to check)")
        if not st["valid"] or st["solids"] != 1: say("STEP PROBLEM: expected one valid solid")
    return out

# ------------------------------------------------------------------ commands -----
def cmd_inspect(a):
    m = load(a.mesh)
    say(f"faces {len(m.faces)}  verts {len(m.vertices)}  watertight {m.is_watertight}")
    say("bounds", m.bounds.round(2).tolist(), " extents", m.extents.round(2).tolist())
    e = m.edges_unique_length; say(f"edge length median {np.median(e):.3f} mm (smallest reliable feature ~{2*np.median(e):.2f} mm)")
    bodies = sorted(m.split(only_watertight=False), key=lambda b: -len(b.faces))
    say(f"bodies {len(bodies)} (listing those over 1% of faces):")
    for i, b in enumerate(bodies):
        if len(b.faces) < 0.01*len(m.faces): break
        say(f"  #{i} faces {len(b.faces)} centre {b.vertices.mean(0).round(1).tolist()} extents {b.extents.round(1).tolist()}")
    if not m.is_watertight:
        say("OPEN MESH = partial scan: surfaces the scanner never saw must be measured by the user or assumed - ask.")
    out = stem(a.mesh) + "_views.png"; views(m, out, os.path.basename(a.mesh)); say("views ->", out)

def cmd_align(a):
    m = load(a.mesh); ax, c, score = fit_axis(m, a.pca)
    m2, R, zmin = to_axis_frame(m, ax, c)
    if big_end_down(m2) == a.flip: ax = -ax; m2, R, zmin = to_axis_frame(m, ax, c)   # wider end at z=0 unless --flip
    out = stem(a.mesh) + "_aligned.stl"; m2.export(out)
    json.dump({"R": R.tolist(), "c": list(map(float, c)), "zshift": -zmin}, open(stem(a.mesh) + "_xform.json", "w"), indent=1)
    say("PCA alignment (thinnest direction = Z)" if a.pca else
        f"revolution axis, median residual {score:.3f} ({'good' if score < 1 else 'poor: maybe not a turned part, try --pca'})")
    say("axis", np.round(ax, 5).tolist(), "through", np.round(c, 3).tolist())
    say("aligned ->", out, " bounds", m2.bounds.round(2).tolist(), " (wider end at z=0; --flip for the other end)")
    views(m2, stem(out) + "_views.png", "aligned"); say("views ->", stem(out) + "_views.png")

def cmd_rotate(a):
    m = rotate_mesh(load(a.mesh), a.deg, nums(a.centre) if a.centre else None)
    out = a.out or a.mesh; m.export(out); say(f"rotated {a.deg} deg" + (f" about centre {a.centre}" if a.centre else "") + " ->", out)

def cmd_circles(a):
    m = load(a.mesh); zs = nums(a.z); C = nums(a.centre) if a.centre else None
    if C is None:
        c = find_centre(m, zs, a.minpts)
        if c: C = c[1:3]; say(f"pattern centre: round loop dia {c[4]:.2f} at z={c[3]} -> ({C[0]:.3f},{C[1]:.3f})  "
                              f"[rotate --centre={C[0]:.3f},{C[1]:.3f}]")
        else: say("no round bore/OD through the origin at these heights: positions relative to the fitted axis")
    for s in measure_circles(m, zs, C, a.minpts):
        say(f"\n== z={s['z']}: {len(s['loops'])} loops")
        for l in s["loops"]:
            say(f"  centre ({l['x']:8.3f},{l['y']:8.3f})  dist {l['dist']:7.3f}  ang {l['ang']:8.2f}  dia {l['dia']:7.3f}  "
                f"fit-sd {l['sd']:.3f} {'ROUND' if l['round'] else 'non-round'}")
        p = s["pattern"]
        if not p: continue
        say(f"  pattern of {p['n']}: PCD {p['pcd']:.3f} (min {p['pcd_min']:.3f} max {p['pcd_max']:.3f})")
        say("  angular gaps", p["gaps"]); say("  spacing to next", p["spacing"])
        if p["kind"] == "EVEN": say(f"  EVEN pattern of {p['count']}, phase {p['phase']:.2f} deg")
        elif p["kind"] == "EVEN_MISSING":
            say(f"  EVEN pattern of {p['count']} with {p['count']-p['n']} not cut at this z (near {p['missing']} deg), "
                f"phase {p['phase']:.2f} deg - check another z")
        else: say("  UNEVEN pattern - put every measured centre in the spec; never assume square or even")
        say(f"  mirror line {p['mirror_deg']:.2f} deg (worst mismatch {p['mirror_err']:.3f} mm) -> rotate --deg {-p['mirror_deg']:.2f} puts it on X")

def cmd_profile(a):
    m = load(a.mesh); v = m.vertices
    r = np.hypot(v[:, 0], v[:, 1]); z = v[:, 2]; ang = np.degrees(np.arctan2(v[:, 1], v[:, 0]))
    wedges = nums(a.wedges); keep = np.zeros(len(v), bool)
    fig, axp = plt.subplots(figsize=(12, max(4, 12*max(z.max(), 1)/max(r.max(), 1)*0.9)))
    for wd in wedges:
        k = abs(((ang - wd + 180) % 360) - 180) < a.width; keep |= k
        axp.plot(r[k], z[k], ".", ms=1, label=f"{wd:g} deg")
    st = 2 if max(r.max(), z.max()) < 120 else 5
    axp.set_aspect("equal"); axp.grid(alpha=.4); axp.legend(fontsize=7); axp.tick_params(labelsize=6)
    axp.set_xticks(np.arange(0, r.max()+st, st)); axp.set_yticks(np.arange(0, z.max()+st, st))
    out = stem(a.mesh) + "_profile.png"; plt.tight_layout(); plt.savefig(out, dpi=70); plt.close()
    say("r-z profile ->", out, f"(wedges {wedges} +-{a.width} deg: keep them between holes and ears)")
    hist, edges = np.histogram(z[keep], bins=np.arange(0, z.max()+0.1, 0.1)); done = []
    say("flat faces:")
    for i in np.argsort(-hist)[:40]:
        if hist[i] < 0.004*keep.sum() or any(abs(edges[i]-q) < 0.6 for q in done): continue
        done.append(edges[i]); sel = keep & (z >= edges[i]-.15) & (z < edges[i+1]+.15)
        say(f"  z={np.median(z[sel]):7.2f}  r {np.percentile(r[sel], 2):6.2f} .. {np.percentile(r[sel], 98):6.2f}")
    say("radii per z band (several = several surfaces at that height: a step, a groove):")
    for zz in np.arange(np.ceil(z.min()), z.max(), a.dz):
        sel = keep & (abs(z - zz) < 0.25)
        if sel.sum() < 20: continue
        rs = np.sort(r[sel]); groups = np.split(rs, np.where(np.diff(rs) > 1.0)[0]+1)
        say(f"  z={zz:6.1f}  r=" + "  ".join(f"{np.median(g):.2f}" for g in groups if len(g) > 5))

def cmd_outline(a):
    za, zb = nums(a.z); t0, t1 = nums(a.to)
    o = measure_outline(load(a.mesh), za, zb, t0, t1, a.step)
    out = a.out or stem(a.mesh) + "_outline.json"
    json.dump({k: o[k] for k in ("z0", "z1", "step", "start", "r0", "r1")}, open(out, "w"))
    say(f"outline r {o['rmin']:.2f}..{o['rmax']:.2f}; side draft {o['draft']:+.4f} mm/mm (kept); z {t0}..{t1}")
    say("outline ->", out, "(a 'lofts' entry in the build spec)")

def cmd_build(a): build(a.spec, stl=not a.no_stl, step=not a.no_step)

def cmd_deviation(a):
    scan, mdl = load(a.scan), load(a.model)
    if not mdl.is_watertight: say("WARNING: model is not watertight")
    ex = [tuple(nums(e.replace(":", ","))) for e in (a.exclude_z or [])]
    p, d = deviation(scan, mdl, a.n, ex); z = p[:, 2]
    edges = nums(a.bands) if a.bands else list(np.linspace(z.min(), z.max(), 7))
    say(f"{'band':>16} {'n':>7} {'median':>7} {'95%':>7} {'max':>7}")
    say(f"{'ALL':>16} {len(d):7d} {np.median(d):7.3f} {np.percentile(d, 95):7.3f} {d.max():7.2f}")
    for z0, z1 in zip(edges[:-1], edges[1:]):
        k = (z >= z0) & (z < z1)
        if k.sum(): say(f"{f'z {z0:.1f}-{z1:.1f}':>16} {k.sum():7d} {np.median(d[k]):7.3f} {np.percentile(d[k], 95):7.3f} {d[k].max():7.2f}")
    if (d > a.tol).any():
        say(f"{int((d > a.tol).sum())} points over {a.tol} mm; worst spots (a missed feature, or scan noise):")
        seen = []
        for i in np.argsort(-d)[:600]:
            if all(np.linalg.norm(p[i]-q) > 5 for q in seen):
                seen.append(p[i]); say(f"   ({p[i][0]:7.2f},{p[i][1]:7.2f},{p[i][2]:7.2f})  {d[i]:.2f} mm  r={math.hypot(p[i][0], p[i][1]):.2f}")
            if len(seen) >= 8: break

# ------------------------------------------------------------------ selftest -----
def selftest():
    """Build a known part, tilt/offset/noise it like a scan, and recover it."""
    import tempfile
    d = tempfile.mkdtemp(); res = []
    th = np.arange(-180, 180, 1.0)
    sq = lambda R, e: (np.abs(np.cos(np.radians(th)))**e + np.abs(np.sin(np.radians(th)))**e)**(-1/e)*R
    ears = 46*np.ones_like(th)
    true_mount = [[-27.0, -38.0], [33.0, -33.0], [33.0, 33.0], [-27.0, 38.0]]   # uneven: 76 / 66 / 60.2 / 60.2
    truth = {"name": "truth", "fn": 96,
             "profile": [[0, 0], [60, 0], [60, 4], [55, 9], [35, 9], [37, 40], [30, 40], {"arc": [[27.6, 41], [26.6, 43.4]]},
                         [26, 60], [0, 60]],
             "lofts": [{"label": "flange", "z0": 30, "z1": 38, "step": 1.0, "start": -180,
                        "r0": np.minimum(sq(44, 6), ears + 10).round(3).tolist(), "r1": np.minimum(sq(44, 6), ears + 10).round(3).tolist()}],
             "holes": [{"d": 9, "z0": 29, "z1": 39, "at": true_mount},
                       {"d": 12, "z0": -1, "z1": 10, "pcd": 100, "n": 5, "phase": 10}]}
    json.dump(truth, open(os.path.join(d, "truth.json"), "w"))
    out = build(os.path.join(d, "truth.json"), stl=True, step=False)
    if not out.get("stl"): say("selftest: FAIL (could not render the reference part - run setup.sh)"); return 1
    m = load(out["stl"]); m = m.subdivide_to_size(max_edge=3.0)
    # scan-like: tilt 35 deg about a skew axis, offset, 0.01 mm noise, bottom face left open
    ang = math.radians(35); ax = np.array([0.3, 1, 0.2]); ax /= np.linalg.norm(ax)
    Rm = trimesh.transformations.rotation_matrix(ang, ax)[:3, :3]
    keepf = ~((m.triangles_center[:, 2] < 0.01) & (m.face_normals[:, 2] < -0.9))   # unseen bottom
    scan = trimesh.Trimesh(m.vertices @ Rm.T + [12, -7, 30] + np.random.default_rng(3).normal(0, 0.01, m.vertices.shape),
                           m.faces[keepf], process=True)
    a_fit, c_fit, score = fit_axis(scan)
    tilt = math.degrees(math.acos(min(1, abs(a_fit @ (Rm @ [0, 0, 1])))))
    res.append((f"align: axis recovered within 0.1 deg ({tilt:.3f}), residual {score:.3f} < 1", tilt < 0.1 and score < 1))
    al, _, _ = to_axis_frame(scan, a_fit, c_fit)
    if not big_end_down(al): al, _, _ = to_axis_frame(scan, a_fit, c_fit, flip=True)
    c = find_centre(al, [50])
    res.append(("circles: centre found from the plain round bore", c is not None))
    C = c[1:3] if c else (0, 0)
    s = measure_circles(al, [34, 5], C)
    pm, ps = s[0]["pattern"], s[1]["pattern"]
    sp = sorted(pm["spacing"]) if pm else []
    res.append((f"circles: 4-hole pattern UNEVEN with spacings 60.2/60.2/66/76 (got {sp})",
                bool(pm) and pm["kind"] == "UNEVEN" and np.allclose(sp, [60.208, 60.208, 66, 76], atol=0.15)))
    res.append(("circles: 5-hole pattern EVEN on PCD 100", bool(ps) and ps["kind"] == "EVEN" and abs(ps["pcd"] - 100) < 0.15))
    res.append((f"circles: mirror line found (mismatch {pm['mirror_err'] if pm else -1:.3f} mm)", bool(pm) and pm["mirror_err"] < 0.15))
    pat = analyse_pattern([(x, y, 3) for x, y in hole_centres({"pcd": 100, "n": 5, "phase": 10})[:4]])
    res.append(("circles: a 5-pattern with one hole hidden reads EVEN_MISSING near -62 deg",
                pat["kind"] == "EVEN_MISSING" and pat["count"] == 5 and abs(pat["missing"][0] + 62) < 0.5))
    fin = rotate_mesh(al, -pm["mirror_deg"] if pm else 0, C)
    o = measure_outline(fin, 32, 36, 30, 38)
    res.append((f"outline: flange radius range {o['rmin']:.2f}..{o['rmax']:.2f} vs 44..{sq(44, 6).max():.2f}",
                abs(o["rmin"] - 44) < 0.3 and abs(o["rmax"] - min(sq(44, 6).max(), 56)) < 0.4))
    # rebuild from recovered numbers and compare
    sm = measure_circles(fin, [34], (0, 0))[0]["pattern"]
    if not (pm and ps and sm):
        for name, r in res: say(("  ok   " if r else "  FAIL ") + name)
        say(f"selftest: FAIL (patterns not found; outputs in {d})"); return 1
    rec = dict(truth); rec["name"] = "recovered"
    rec["lofts"] = [dict(o, label="flange")]
    rec["holes"] = [{"d": 9, "z0": 29, "z1": 39, "at": sm["centres"]}, truth["holes"][1]]
    rec["holes"][1] = dict(truth["holes"][1], phase=ps["phase"] - (pm["mirror_deg"] if pm else 0))
    json.dump(rec, open(os.path.join(d, "recovered.json"), "w"))
    import importlib.util
    step_ok = importlib.util.find_spec("cadquery") is not None
    out2 = build(os.path.join(d, "recovered.json"), stl=True, step=bool(step_ok))
    _, dev = deviation(fin, load(out2["stl"]), n=40000)
    res.append((f"deviation: recovered model within 0.08 mm median of the scan (got {np.median(dev):.3f})", np.median(dev) < 0.08))
    if step_ok:
        si = out2["step_info"]; _, dv2 = deviation(fin, load(os.path.join(d, "recovered_step.stl")), n=20000)
        res.append((f"step: one valid solid, matches scan ({np.median(dv2):.3f} median)", si["valid"] and si["solids"] == 1 and np.median(dv2) < 0.08))
    else: say("(cadquery not installed: STEP check skipped)")
    ok = all(r[1] for r in res)
    for name, r in res: say(("  ok   " if r else "  FAIL ") + name)
    say("selftest: " + ("PASS" if ok else f"FAIL (outputs in {d})"))
    return 0 if ok else 1

# ------------------------------------------------------------------ main ---------
def main(argv=None):
    if argv is None: argv = sys.argv[1:]
    if argv[:1] == ["--selftest"]: sys.exit(selftest())
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("inspect"); p.add_argument("mesh")
    p = sp.add_parser("align"); p.add_argument("mesh"); p.add_argument("--pca", action="store_true"); p.add_argument("--flip", action="store_true")
    p = sp.add_parser("circles"); p.add_argument("mesh"); p.add_argument("--z", required=True); p.add_argument("--centre"); p.add_argument("--minpts", type=int, default=60)
    p = sp.add_parser("rotate"); p.add_argument("mesh"); p.add_argument("--deg", type=float, required=True); p.add_argument("--centre"); p.add_argument("--out")
    p = sp.add_parser("profile"); p.add_argument("mesh"); p.add_argument("--wedges", default="-160,-100,-20,20,100,160")
    p.add_argument("--width", type=float, default=0.6); p.add_argument("--dz", type=float, default=2.0)
    p = sp.add_parser("outline"); p.add_argument("mesh"); p.add_argument("--z", required=True); p.add_argument("--to", required=True)
    p.add_argument("--step", type=float, default=1.0); p.add_argument("--out")
    p = sp.add_parser("build"); p.add_argument("spec"); p.add_argument("--no-step", action="store_true"); p.add_argument("--no-stl", action="store_true")
    p = sp.add_parser("deviation"); p.add_argument("scan"); p.add_argument("model"); p.add_argument("--bands"); p.add_argument("--exclude-z", action="append")
    p.add_argument("--n", type=int, default=150000); p.add_argument("--tol", type=float, default=0.6)
    a = ap.parse_args(argv); globals()["cmd_" + a.cmd](a)

if __name__ == "__main__": main()
