#!/usr/bin/env python3
"""scan2cad.py - turn a 3D scan or mesh into a parametric solid: .scad + true STEP.

Usage:  python3 -I scan2cad.py COMMAND ...   (outputs go next to the input file)

Any MESH may be .stl/.obj/.ply/.off/.3mf or a .zip holding one (extracted beside the zip). A face-less PLY
(point cloud, e.g. Revopoint *fuse.ply) is refused with a request for the meshed export (*_mesh.ply).

  inspect   MESH                       stats, bodies, open/watertight, resolution, 6-view PNG;
                                       non-STL input -> MESH_full.stl; huge input -> light MESH_work.stl too
  align     MESH [--pca] [--flip]      turned part: revolution axis -> MESH_aligned.stl (axis = Z, wider end at z=0)
  align     MESH --face [--centre=X,Y] mating face: main outer flat face -> z=0 (+z away from the part),
                                       centred on the bore/shaft through it -> MESH_face.stl
  circles   MESH --z Z[,Z..]           circle fit per slice: hole patterns, PCD, gaps, EVEN/UNEVEN, mirror line
  holes     MESH [--depth 40] [--plate-spec T]   every hole opening at a face at z=0: centre, size steps
                                       (counterbore, dowel pocket), chamfer, visible depth; grouped by size
                                       -> MESH_holes.json/.csv (+ MESH_plate.json: starter spec for a T mm plate)
  rotate    MESH --deg D [--centre=X,Y] [--out F]   shift a centre to the origin, spin about Z
  profile   MESH [--wedges A,B..]      r-z profile PNG + flat faces + radii per z band (turned parts)
  outline   MESH --z ZA[,ZB] --to Z0,Z1 [--inner]   outline r(theta) about the origin from every loop at those
                                       heights; open/C-shaped sections bridged and reported; draft kept -> JSON
  shell     MESH [--pitch 3] [--clip-z Z]   watertight simplified copy (reference body for fit and clash checks)
  build     SPEC.json [--no-step] [--no-stl]   -> NAME.scad (+parts/drawing tables), NAME.stl, NAME.step, NAME_holes.csv
  deviation SCAN MODEL.stl [--bands z,z..] [--exclude-z A:B]   scan-to-model distance per z band
  --selftest                           synthetic scans (turned hub + flat bellhousing face); must end PASS

Needs trimesh, scipy, matplotlib, fast_simplification, rtree, networkx, scikit-image, shapely
(installed on first run); cadquery for STEP (installed on first build). Lengths in mm.
"""
import sys, os, json, math, argparse, subprocess, shutil, zipfile
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
MESH_EXT = (".stl", ".obj", ".ply", ".off", ".3mf", ".glb", ".gltf")
WORK_FACES = 600000

def need(*mods):
    import importlib.util
    pipname = {"skimage": "scikit-image"}
    miss = [m for m in mods if importlib.util.find_spec(m) is None]
    if miss:
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--break-system-packages"] + [pipname.get(m, m) for m in miss], check=False)
        importlib.invalidate_caches()

need("trimesh", "scipy", "matplotlib", "fast_simplification", "rtree", "networkx", "skimage", "shapely")
import trimesh
import matplotlib; matplotlib.use("Agg"); import matplotlib.pyplot as plt

def say(*a): print(*a, flush=True)
def nums(s): return [float(t) for t in s.replace(":", ",").split(",") if t.strip()]
def stem(p): return os.path.splitext(p)[0]

def resolve(p):
    """A .zip -> the largest mesh inside it, extracted (by base name only) into <zip>_unzipped/."""
    if not p.lower().endswith(".zip"): return p
    out = stem(p) + "_unzipped"; os.makedirs(out, exist_ok=True)
    with zipfile.ZipFile(p) as z:
        cand = [i for i in z.infolist() if not i.is_dir() and os.path.splitext(i.filename)[1].lower() in MESH_EXT]
        if not cand: raise SystemExit(f"no mesh file ({', '.join(MESH_EXT)}) in {p}")
        i = max(cand, key=lambda i: i.file_size); dst = os.path.join(out, os.path.basename(i.filename))
        if not (os.path.exists(dst) and os.path.getsize(dst) == i.file_size):
            with z.open(i) as src, open(dst, "wb") as f: shutil.copyfileobj(src, f, 1 << 20)
        others = [os.path.basename(x.filename) for x in z.infolist() if x is not i and not x.is_dir()]
    say(f"zip: using {os.path.basename(dst)} ({i.file_size/1e6:.0f} MB) -> {dst}" + (f"; also in zip: {', '.join(others)}" if others else ""))
    return dst

def load(p):
    q = resolve(p)
    # STL stores loose triangles and needs its vertices merged; indexed formats (OBJ, PLY, ...) don't, and skipping
    # the merge keeps a 9M-triangle scan inside a few GB of memory
    m = trimesh.load(q, force="mesh", process=q.lower().endswith(".stl"))
    if m is None or len(getattr(m, "faces", ())) == 0:
        raise SystemExit(f"POINT CLOUD, NOT A MESH: {os.path.basename(q)} has points but no faces - nothing to measure.\n"
                         "Ask for the meshed export instead. Revopoint (Revo Scan / MIRACO): run Mesh after Fuse and export "
                         "the meshed model - the file is usually *_mesh.ply, while *fuse.ply is only the fused point cloud. "
                         "Other scanners: export the mesh/STL step, not the point cloud.")
    return m

def fit_circle(p):
    A = np.c_[2*p[:, 0], 2*p[:, 1], np.ones(len(p))]
    x = np.linalg.lstsq(A, (p**2).sum(1), rcond=None)[0]
    r = math.sqrt(max(x[2] + x[0]**2 + x[1]**2, 0))
    return x[0], x[1], r, float((np.hypot(p[:, 0]-x[0], p[:, 1]-x[1]) - r).std())

def loops(m, z):
    s = m.section([0, 0, 1], [0, 0, z])
    return [] if s is None else [e[:, :2] for e in s.discrete]

def crop_z(m, z0, z1):
    """Faces that reach into z0..z1 (by their vertices: long triangles down a bore wall must stay)."""
    tz = m.vertices[m.faces][:, :, 2]; k = np.where((tz.max(1) > z0) & (tz.min(1) < z1))[0]
    return m.submesh([k], append=True) if len(k) < len(m.faces) else m

def views(m, out, title=""):
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection
    if len(m.faces) > 80000:
        import fast_simplification
        v, f = fast_simplification.simplify(np.asarray(m.vertices, np.float32), np.asarray(m.faces, np.int64), 1 - 80000/len(m.faces))
        m = trimesh.Trimesh(v, f, process=False)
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

def fit_mid(cls, size):
    """ISO 286 middle of band from the skill's lib/fits.json (same numbers as fits.scad)."""
    rows = json.load(open(os.path.join(os.path.dirname(HERE), "lib", "fits.json")))["classes"].get(cls) or []
    for a, b, up, lo in rows:
        if a < size <= b: return size + (up + lo)/2000.0
    raise SystemExit(f"no ISO 286 data for {cls} at {size} mm")

# ------------------------------------------------------------------ turned parts ---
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

def frame_from_z(z):
    """Rows x, y, z: z given, y = 'up' (+Z, or +Y when z is nearly vertical) laid in the plane."""
    z = z/np.linalg.norm(z); up = np.array([0, 0, 1.]) if abs(z[2]) < 0.9 else np.array([0, 1., 0])
    y = up - z*(up @ z); y /= np.linalg.norm(y)
    return np.array([np.cross(y, z), y, z])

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

# ------------------------------------------------------------------ mating faces ---
def fit_face(m, n_sample=600000):
    """Main outer flat face: big planar area with (almost) nothing of the part beyond it."""
    rng = np.random.default_rng(0)
    idx = rng.choice(len(m.faces), min(n_sample, len(m.faces)), replace=False)
    p, n, a = m.triangles_center[idx], m.face_normals[idx], m.area_faces[idx]
    ico = trimesh.creation.icosphere(3).vertices
    lab = np.concatenate([np.argmax(n[i:i+100000] @ ico.T, 1) for i in range(0, len(n), 100000)])
    dir_area = np.bincount(lab, weights=a, minlength=len(ico))
    cands = []
    for k in np.argsort(-dir_area)[:12]:
        sel = (n @ ico[k]) > 0.97
        if not sel.any(): continue
        d = (n[sel]*a[sel, None]).sum(0); d /= np.linalg.norm(d)
        sel = (n @ d) > 0.985; t = p[sel] @ d; w = a[sel]
        h, e = np.histogram(t, bins=np.arange(t.min()-0.5, t.max()+0.75, 0.25), weights=w)
        for b in np.argsort(-h)[:4]:
            if h[b] < 0.03*w.sum(): break
            band = abs(t - (e[b]+0.125)) < 0.75
            t0 = float(np.median(t[band])); area = float(w[band].sum())
            beyond = float(a[(p @ d) > t0 + 1.0].sum()/a.sum())
            cands.append((area, beyond, d, t0))
    good = [c for c in cands if c[1] < 0.01]
    pick = max(good or cands, key=lambda c: c[0])
    if not good: say("WARNING: no flat face has the part entirely behind it; using the largest flat face")
    _, beyond, d, t0 = pick
    sel = ((n @ d) > 0.985) & (abs(p @ d - t0) < 2)
    P, W = p[sel], a[sel]
    for _ in range(4):   # least-squares plane, trimming outliers
        c = (P*W[:, None]).sum(0)/W.sum(); _, _, vt = np.linalg.svd((P - c)*np.sqrt(W)[:, None], full_matrices=False)
        nn = vt[2] if vt[2] @ d > 0 else -vt[2]
        r = (P - c) @ nn; keep = abs(r) < max(0.3, 3*np.median(abs(r)))
        P, W = P[keep], W[keep]
    r = (P - c) @ nn
    return dict(normal=nn, point=c, flat_p2=float(np.percentile(r, 2)), flat_p98=float(np.percentile(r, 98)),
                area=float(W.sum()*len(m.faces)/len(idx)), beyond=beyond)

def bore_candidates(mf, face_xy, depth=40.0):
    """Round loops stacked under the face (bores, shafts): [(n_slices, cx, cy, [dias], dist to face centroid)]."""
    sub = crop_z(mf, -depth - 2, 1)
    stacks = []
    for z in np.arange(-2, -depth - 0.1, -2.0):
        for e in loops(sub, z):
            if len(e) < 30: continue
            cx, cy, r, sd = fit_circle(e)
            if r < 2 or sd > 0.04*r + 0.05: continue
            for s in stacks:
                if math.hypot(s[1] - cx, s[2] - cy) < 1.0: s[0] += 1; s[3].append(2*r); s[4].append((cx, cy, 2*r)); break
            else: stacks.append([1, cx, cy, [2*r], [(cx, cy, 2*r)]])
    out = []
    for s in stacks:
        if s[0] < 4: continue
        L = np.array(s[4]); big = L[L[:, 2] >= 0.8*L[:, 2].max()]   # centre from the biggest circles: best fits
        cx, cy = big[:, 0].mean(), big[:, 1].mean()
        out.append((s[0], float(cx), float(cy), s[3], math.hypot(cx - face_xy[0], cy - face_xy[1])))
    return sorted(out, key=lambda s: s[4])

def face_frame(m, centre=None):
    f = fit_face(m); R = frame_from_z(f["normal"])
    mf = trimesh.Trimesh((m.vertices - f["point"]) @ R.T, m.faces, process=False)
    zc = mf.triangles_center[:, 2]; k = (abs(zc) < 0.5) & (mf.face_normals[:, 2] > 0.985)
    w = mf.area_faces[k]; fxy = (mf.triangles_center[k, :2]*w[:, None]).sum(0)/w.sum()
    cands = bore_candidates(mf, fxy)
    if centre is not None: C = np.asarray(centre, float); how = "given"
    elif cands: C = np.array(cands[0][1:3]); how = "auto"
    else: C = fxy; how = "face centroid (no bore found)"
    mf.vertices[:, :2] -= C
    return mf, dict(R=R, point=f["point"], centre=C, how=how, face=f, cands=cands, face_xy=fxy)

def track_holes(mf, depth=40.0, rmax=20.0, step=0.5):
    """Holes opening at the face z=0: per hole the diameter at each depth -> centre, steps, chamfer, visible depth."""
    sub = crop_z(mf, -depth - 1, 1)
    zs = np.arange(-0.5, -depth - 1e-6, -step)
    per = []
    for z in zs:
        L = []
        for e in loops(sub, z):
            if len(e) < 20: continue
            cx, cy, r, sd = fit_circle(e)
            if r < rmax and sd < 0.04*r + 0.05: L.append((cx, cy, 2*r))
        per.append(L)
    seeds = []
    for L in per[:8]:   # loops in the first 4 mm start holes
        for cx, cy, d in L:
            if not any(math.hypot(s[0] - cx, s[1] - cy) < 1.0 for s in seeds): seeds.append((cx, cy, d))
    holes = []
    for sx, sy, sd0 in seeds:
        prof, prev, miss = [], None, 0
        for z, L in zip(zs, per):
            hit = [h for h in L if math.hypot(h[0] - sx, h[1] - sy) < 1.2 and h[2] < max(sd0, prev or 0)*1.4 + 0.5]
            if hit:
                h = min(hit, key=lambda h: abs(h[2] - (prev or h[2]))); prof.append((z, *h)); prev = h[2]; miss = 0
            elif prof:
                miss += 1
                if miss*step > 1.5: break
        if len(prof) >= 3: holes.append(describe_hole(np.array(prof), step))
    out = []   # one entry per hole: drop duplicates (concentric rings of the same feature)
    for h in sorted(holes, key=lambda h: -h["n"]):
        if not any(math.hypot(h["x"] - o["x"], h["y"] - o["y"]) < 1.5 for o in out): out.append(h)
    return out

def describe_hole(P, step):
    z, x, y, d = P.T
    i = 0   # top chamfer: diameter still falling steadily
    while i + 1 < len(d) and d[i] - d[i+1] > 0.1 and -z[i] < 3.0: i += 1
    segs, cur = [], [i]
    for j in range(i + 1, len(d)):
        if abs(d[j] - np.median(d[cur])) > 0.6: segs.append(cur); cur = [j]
        else: cur.append(j)
    segs.append(cur)
    min_n = max(2, int(math.ceil(1.5/step)))   # a section shorter than 1.5 mm between two others is a taper, not a step
    segs = [sg for k, sg in enumerate(segs) if len(sg) >= min_n or (k == 0 and len(sg) >= 2) or (k == len(segs) - 1 and len(sg) >= 2)] \
           or [list(range(i, len(d)))]
    S = [dict(d=round(float(np.median(d[s])), 2), z_top=round(float(z[s[0]] + step/2), 2), z_bot=round(float(z[s[-1]] - step/2), 2)) for s in segs]
    first = [j for j in segs[0] if z[segs[0][0]] - z[j] <= 8.0]   # centre where it mates: top 8 mm of the first section
    allj = [j for sg in segs for j in sg]
    tilt = 0.0
    if len(allj) >= 6 and np.ptp(z[allj]) > 4:   # does the axis lean? centre drift per mm of depth
        bx, by = np.polyfit(z[allj], x[allj], 1)[0], np.polyfit(z[allj], y[allj], 1)[0]
        tilt = math.degrees(math.atan(math.hypot(bx, by)))
    return dict(x=float(np.mean(x[first])), y=float(np.mean(y[first])), d=S[0]["d"], segs=S, tilt=round(tilt, 2),
                chamfer=round(float(d[0]), 2) if i > 0 else None, chamfer_depth=round(float(-z[i]), 2) if i > 0 else 0.0,
                depth=round(float(-z[-1] + step/2), 2), n=len(d), xs=round(float(np.std(x[first])), 3))

def hole_text(h):
    s = " then ".join(f"Ø{g['d']:.2f}" + (f" ↧{g['z_top'] - g['z_bot']:.1f}" if k < len(h["segs"]) - 1 else "") for k, g in enumerate(h["segs"]))
    return s + f"  (visible to {h['depth']:.1f})" + (f", top chamfer Ø{h['chamfer']:.1f}" if h["chamfer"] else "") + \
        (f", axis leans {h['tilt']:.2f} deg" if h.get("tilt", 0) >= 0.5 else "")

def hole_sig(h):
    """(first diameter, pocket (step down > 1.2 mm): (depth, next dia) or None, shallow?)"""
    S = h["segs"]
    pocket = (S[0]["z_top"] - S[0]["z_bot"], S[1]["d"]) if len(S) > 1 and S[0]["d"] - S[1]["d"] > 1.2 else None
    return S[0]["d"], pocket, h["depth"] < 4

def group_holes(H, tol=0.4):
    groups = []
    for h in sorted(H, key=lambda h: h["d"]):
        d, pk, sh = hole_sig(h)
        for g in groups:
            if g["shallow"] == sh and max(g["ds"] + [d]) - min(g["ds"] + [d]) < tol and (g["pocket"] is None) == (pk is None) and \
               (pk is None or (abs(g["pocket"][0] - pk[0]) < 1.5 and abs(g["pocket"][1] - pk[1]) < tol)):
                g["holes"].append(h); g["ds"].append(d); break
        else: groups.append(dict(holes=[h], ds=[d], pocket=pk, shallow=sh))
    for k, g in enumerate(groups):
        ds = g.pop("ds"); pk = g["pocket"]
        kind = (f"stepped: Ø{np.mean(ds):.2f} pocket/counterbore ↧{pk[0]:.1f} then Ø{pk[1]:.2f}" if pk else
                "shallow - dimple, or too deep/narrow for the scanner" if g["shallow"] else "plain")
        g.update(id=k+1, count=len(g["holes"]), d_mean=round(float(np.mean(ds)), 2), d_min=min(ds), d_max=max(ds), kind=kind,
                 depth_min=min(h["depth"] for h in g["holes"]), depth_max=max(h["depth"] for h in g["holes"]))
        for h in g["holes"]: h["group"] = k + 1
    return groups

def radial_outline(m, z, step=0.5, rmin=None):
    """Outline about the origin from every loop at height z: max and min radius per angle bin (NaN = no material)."""
    pts = []
    for e in loops(m, z):
        if len(e) < 4: continue
        a, b = e[:-1], e[1:]; L = np.hypot(*(b - a).T); k = np.maximum(1, (L/0.3).astype(int))
        for (p0, p1, kk) in zip(a, b, k): pts.append(p0 + (p1 - p0)*np.linspace(0, 1, kk, endpoint=False)[:, None])
    if not pts: raise SystemExit(f"no section at z={z}: try another height")
    P = np.vstack(pts); r = np.hypot(*P.T); th = np.degrees(np.arctan2(P[:, 1], P[:, 0]))
    if rmin is None: rmin = 0.35*np.percentile(r, 99)
    keep = r > rmin; r, th = r[keep], th[keep]
    nb = int(round(360/step)); b = ((th + 180)/step).astype(int) % nb
    rmax = np.full(nb, np.nan); rlo = np.full(nb, np.nan)
    np.fmax.at(rmax, b, r); np.fmin.at(rlo, b, r)
    return rmax, rlo

def gap_ranges(mask, step, start=-180):
    """Contiguous True runs of a circular mask -> [(deg_from, deg_to)]."""
    n = len(mask)
    if mask.all(): return [(start, start + 360)]
    if not mask.any(): return []
    s0 = int(np.argmin(mask)); out, run = [], None   # start on an empty bin so wrap-around runs stay whole
    for k in range(n + 1):
        j = (s0 + k) % n
        if k < n and mask[j]:
            if run is None: run = j
        elif run is not None:
            a0 = start + run*step; a1 = start + ((j - 1) % n + 1)*step
            out.append((a0, a1 if a1 > a0 else a1 + 360)); run = None
    return out

def measure_outline(m, za, zb, t0, t1, step=1.0, rmin=None, inner=False):
    from scipy.ndimage import median_filter
    def fill(a):
        i = np.arange(len(a)); ok = ~np.isnan(a)
        return np.interp(i, i[ok], a[ok], period=len(a)) if ok.any() else a
    ra, la = radial_outline(m, za, step, rmin)
    rb, lb = (radial_outline(m, zb, step, rmin) if zb != za else (ra, la))
    gap = np.isnan(ra) & np.isnan(rb); both = ~np.isnan(ra) & ~np.isnan(rb)
    k = np.where(both, (rb - ra)/(zb - za), 0.0) if zb != za else np.zeros_like(ra)
    base = np.where(np.isnan(ra), rb, ra); zbase = np.where(np.isnan(ra), zb, za)
    r0 = median_filter(fill(base + k*(t0 - zbase)), 3, mode="wrap"); r1 = median_filter(fill(base + k*(t1 - zbase)), 3, mode="wrap")
    differ = both & (abs(ra - rb) > 3.0)
    out = dict(z0=t0, z1=t1, step=step, start=-180, r0=np.round(r0, 3).tolist(), r1=np.round(r1, 3).tolist(),
               draft=float(np.nanmean(np.where(both, rb - ra, np.nan))/(zb - za)) if zb != za and both.any() else 0.0,
               rmin=float(np.nanmin(base)), rmax=float(np.nanmax(base)),
               bridged=[(round(a, 1), round(b, 1)) for a, b in gap_ranges(gap, step)],
               differs=[(round(a, 1), round(b, 1)) for a, b in gap_ranges(differ, step)])
    if inner:
        li = np.where(np.isnan(la), lb, np.where(np.isnan(lb), la, np.fmax(la, lb)))   # face ring: inner edge present at both heights
        out["r_inner"] = np.round(median_filter(fill(li), 3, mode="wrap"), 3).tolist()
        out["inner_min"] = float(np.nanmin(li)) if not np.isnan(li).all() else None
    return out

def make_shell(m, pitch=3.0, clip_z=None, n_pts=2500000):
    """Watertight simplified copy: rasterise the surface, close small gaps, fill enclosed space, remesh."""
    from scipy import ndimage
    from skimage import measure
    pts, _ = trimesh.sample.sample_surface(m, n_pts, seed=0)
    lo = pts.min(0) - 3*pitch; idx = np.floor((pts - lo)/pitch).astype(int)
    G = np.zeros(idx.max(0) + 4, bool); G[tuple(idx.T)] = True
    G = ndimage.binary_closing(G, iterations=1); G = ndimage.binary_fill_holes(G)
    vs, fs, _, _ = measure.marching_cubes(np.pad(G, 1).astype(np.float32), 0.5)
    s = trimesh.Trimesh((vs - 1)*pitch + lo, fs); s.merge_vertices()
    trimesh.smoothing.filter_taubin(s, iterations=8)
    if clip_z is not None:
        s = s.slice_plane([0, 0, clip_z], [0, 0, -1], cap=True); s.merge_vertices(); s.remove_unreferenced_vertices()
    if s.volume < 0: s.invert()
    return s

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

def plate_outline(pl, root):
    """-> (points [[x,y]], radial?) from "file.json" | {"r":[..],"step","start"} | outline JSON (r0/r1) | {"polygon":[[x,y],..]}."""
    o = pl["outline"]
    if isinstance(o, str): o = json.load(open(os.path.join(root, o)))
    if "polygon" in o: return [list(map(float, p)) for p in o["polygon"]], False
    r = np.array(o["r"] if "r" in o else np.fmax(o["r0"], o["r1"]), float) + pl.get("offset", 0.0)
    a = np.radians(o.get("start", -180) + np.arange(len(r))*o["step"])
    return np.c_[r*np.cos(a), r*np.sin(a)].tolist(), True

def hole_d(h): return fit_mid(h["fit"], h["d"]) if h.get("fit") else h["d"]
def pocket_d(p): return fit_mid(p["fit"], p["d"]) if p.get("fit") else p["d"]
def pocket_span(h):
    """(z_bottom, height) of a pocket cylinder: from its face ('z0'/'z1' = hole ends minus the 1 mm overshoot, or 'z'), with 1 mm overshoot."""
    p = h["pocket"]; side = p.get("side", "z1")
    face = p.get("z", h["z1"] - 1 if side == "z1" else h["z0"] + 1)
    return (face - p["depth"], p["depth"] + 1) if side == "z1" else (face - 1, p["depth"] + 1)

def z_extent(S):
    zs = [z for pl in S.get("plates", []) for z in (pl["z0"], pl["z1"])]
    if S.get("profile"): zs += [p[1] for p in expand_profile(S["profile"])]
    return (min(zs), max(zs)) if zs else (0.0, 0.0)

def write_scad(S, root, path):
    f = lambda v: "%.3f" % v
    name = S["name"]; zlo, zhi = z_extent(S)
    L = [f"// {name} - generated by scan2cad.py build from {os.path.basename(path)[:-5]}.json; edit the spec and rebuild, or edit here.",
         "// Origin on the reference axis, z = 0 on the reference face. Units mm.", "include <fits.scad>", "",
         'part = "all";', f"$fn = {S.get('fn', 128)};", ""]
    if S.get("profile"):
        L += ["// revolved profile [r,z] (arcs and splines sampled)",
              "profile = [" + ",".join(f"[{f(p[0])},{f(p[1])}]" for p in expand_profile(S["profile"])) + "];"]
    lofts = lofts_of(S, root)
    for i, o in enumerate(lofts):
        L += [f"// loft {i}: {o['label']} - radius every {o['step']} deg from {o['start']} deg, at z0 and z1",
              f"loft{i}_z0 = {o['z0']}; loft{i}_z1 = {o['z1']};",
              f"loft{i}_r0 = [" + ",".join(f(x) for x in o["r0"]) + "];", f"loft{i}_r1 = [" + ",".join(f(x) for x in o["r1"]) + "];"]
    for i, pl in enumerate(S.get("plates", [])):
        pts, _ = plate_outline(pl, root)
        L += [f"// plate {i}: {pl.get('label', 'plate')}" + (f" (outline offset {pl['offset']:+g})" if pl.get("offset") else ""),
              f"plate{i}_z0 = {pl['z0']}; plate{i}_z1 = {pl['z1']};",
              f"plate{i}_pts = [" + ",".join(f"[{f(x)},{f(y)}]" for x, y in pts) + "];"]
    for i, h in enumerate(S.get("holes", [])):
        dtxt = f'fit_mid("{h["fit"]}", {h["d"]})' if h.get("fit") else str(h["d"])
        L += [f"// holes {i}: {h.get('label', '')}" + (f"  [{h['tap']} tapped; d = tap drill]" if h.get("tap") else ""),
              f"holes{i}_d = {dtxt}; holes{i}_z0 = {h['z0']}; holes{i}_z1 = {h['z1']};" +
              (f" holes{i}_csk = [{h['csk'][0]},{h['csk'][1]}];  // top chamfer [dia, depth]" if "csk" in h else ""),
              f"holes{i}_at = [" + ",".join(f"[{f(x)},{f(y)}]" for x, y in hole_centres(h)) + "];"]
        if h.get("pocket"):
            p = h["pocket"]; pd = f'fit_mid("{p["fit"]}", {p["d"]})' if p.get("fit") else str(p["d"])
            zb, hh = pocket_span(h)
            L.append(f"holes{i}_pocket = [{pd}, {zb}, {hh}];  // [dia, z bottom, height]: {p['depth']} deep from the {p.get('side', 'z1')} face")
    # tables for asm.py (drawings, bundles)
    sh = S.get("sheet", {})
    L += ["", f'parts = [["{name}", "{S.get("label", name)}", "{sh.get("mat", "")}"]];']
    rows = []
    if sh:
        kv = [f'"{k}={v}"' for k, v in sh.items() if k != "notes"]
        if sh.get("notes"): kv.append('"notes=' + ";".join(sh["notes"] if isinstance(sh["notes"], list) else [sh["notes"]]) + '"')
        rows.append(f'["sheet", "{name}", ' + ", ".join(kv) + "]")
    seen = set()
    for h in S.get("holes", []):
        thru = h["z0"] <= zlo and h["z1"] >= zhi
        if h.get("tap") and ("t", h["d"]) not in seen:
            rows.append(f'["hole", "{name}", {h["d"]}, "{h["tap"]}-6H {"THRU" if thru else "↧%g" % (h["z1"] - h["z0"] - 1)}"]'); seen.add(("t", h["d"]))
        elif h.get("fit") and ("f", h["d"]) not in seen:
            rows.append(f'["hole", "{name}", {h["d"]}, "{h["fit"]}"]'); seen.add(("f", h["d"]))
        p = h.get("pocket")
        if p and p.get("fit") and ("f", p["d"]) not in seen:
            rows.append(f'["hole", "{name}", {p["d"]}, "{p["fit"]}"]'); seen.add(("f", p["d"]))
    L.append(("drawing = [\n  " + ",\n  ".join(rows) + "\n];") if rows else "drawing = [];")
    L += ['module pick(n){ if (part == "all" || part == n) children(); }', "",
          "module lofted(r0,r1,z0,z1,a0){ n=len(r0); st=360/n;",
          "  pb=[for(i=[0:n-1]) [r0[i]*cos(a0+i*st),r0[i]*sin(a0+i*st),z0]];",
          "  pt=[for(i=[0:n-1]) [r1[i]*cos(a0+i*st),r1[i]*sin(a0+i*st),z1]];",
          "  polyhedron(concat(pb,pt), concat([[for(i=[0:n-1]) i]],[[for(i=[n-1:-1:0]) n+i]],",
          "    [for(i=[0:n-1]) let(j=(i+1)%n) [i,n+i,n+j,j]])); }", "",
          f'pick("{name}") difference(){{', "  union(){"]
    if S.get("profile"): L.append("    rotate_extrude() polygon(profile);")
    L += [f"    lofted(loft{i}_r0,loft{i}_r1,loft{i}_z0,loft{i}_z1,{o['start']});" for i, o in enumerate(lofts)]
    L += [f"    translate([0,0,plate{i}_z0]) linear_extrude(plate{i}_z1-plate{i}_z0) polygon(plate{i}_pts);" for i in range(len(S.get("plates", [])))]
    L.append("  }")
    for i, h in enumerate(S.get("holes", [])):
        L.append(f"  for(p=holes{i}_at) translate([p[0],p[1],holes{i}_z0]) cylinder(d=holes{i}_d,h=holes{i}_z1-holes{i}_z0,$fn=64);")
        if "csk" in h:
            L.append(f"  for(p=holes{i}_at) translate([p[0],p[1],holes{i}_z1-holes{i}_csk[1]]) "
                     f"cylinder(d1=holes{i}_d,d2=holes{i}_csk[0]+0.2,h=holes{i}_csk[1]+0.1,$fn=64);")
        if h.get("pocket"):
            L.append(f"  for(p=holes{i}_at) translate([p[0],p[1],holes{i}_pocket[1]]) cylinder(d=holes{i}_pocket[0],h=holes{i}_pocket[2],$fn=64);")
    L.append("}")
    open(path, "w").write("\n".join(L) + "\n")

def write_holes_csv(S, path):
    rows = ["id,label,x,y,dist,angle_deg,dia_modelled,feature"]
    k = 0
    for h in S.get("holes", []):
        feat = (f"{h['tap']}-6H (drill {h['d']})" if h.get("tap") else f"Ø{h['d']}" + (f" {h['fit']}" if h.get("fit") else ""))
        if h.get("pocket"):
            p = h["pocket"]; feat += f" + Ø{p['d']}" + (f" {p['fit']}" if p.get("fit") else "") + f" x {p['depth']} deep from {p.get('side', 'z1')} face"
        for x, y in hole_centres(h):
            k += 1
            rows.append(f"H{k},{h.get('label', '').replace(',', ';')},{x:.3f},{y:.3f},{math.hypot(x, y):.3f},"
                        f"{math.degrees(math.atan2(y, x)):.2f},{hole_d(h):.3f},{feat}")
    open(path, "w").write("\n".join(rows) + "\n")
    return k

def write_step(S, root, path):
    need("cadquery"); import cadquery as cq
    body = None
    def add(b):
        nonlocal body
        body = b if body is None else body.union(b)
    if S.get("profile"):
        prof = S["profile"]; wp = cq.Workplane("XZ").moveTo(*prof[0])
        for it in prof[1:]:
            if isinstance(it, dict) and "arc" in it: wp = wp.threePointArc(tuple(it["arc"][0]), tuple(it["arc"][1]))
            elif isinstance(it, dict) and "spline" in it: wp = wp.spline([tuple(p) for p in it["spline"]], includeCurrent=True)
            else: wp = wp.lineTo(*it)
        add(wp.close().revolve(360, (0, 0, 0), (0, 1, 0)))
    for o in lofts_of(S, root):
        sub = max(1, int(round(o["spline_every_deg"]/o["step"])))
        def ring(rr, z):
            return [cq.Vector(rr[i]*math.cos(math.radians(o["start"]+i*o["step"])),
                              rr[i]*math.sin(math.radians(o["start"]+i*o["step"])), z) for i in range(0, len(rr), sub)]
        w0 = cq.Wire.assembleEdges([cq.Edge.makeSpline(ring(o["r0"], o["z0"]), periodic=True)])
        w1 = cq.Wire.assembleEdges([cq.Edge.makeSpline(ring(o["r1"], o["z1"]), periodic=True)])
        add(cq.Workplane().add(cq.Solid.makeLoft([w0, w1], True)))
    for pl in S.get("plates", []):
        pts, radial = plate_outline(pl, root)
        wp = cq.Workplane("XY", origin=(0, 0, pl["z0"]))
        wp = wp.spline([tuple(p) for p in pts], periodic=True).close() if radial else wp.polyline([tuple(p) for p in pts]).close()
        add(wp.extrude(pl["z1"] - pl["z0"]))
    for h in S.get("holes", []):
        for x, y in hole_centres(h):
            body = body.cut(cq.Workplane().add(cq.Solid.makeCylinder(hole_d(h)/2, h["z1"]-h["z0"], cq.Vector(x, y, h["z0"]))))
            if "csk" in h:
                body = body.cut(cq.Workplane().add(cq.Solid.makeCone(hole_d(h)/2, (h["csk"][0]+0.2)/2, h["csk"][1]+0.1,
                                                                     cq.Vector(x, y, h["z1"]-h["csk"][1]))))
            if h.get("pocket"):
                zb, hh = pocket_span(h)
                body = body.cut(cq.Workplane().add(cq.Solid.makeCylinder(pocket_d(h["pocket"])/2, hh, cq.Vector(x, y, zb))))
    s = body.val(); bb = s.BoundingBox(); nsol = len(body.solids().vals())
    cq.exporters.export(body, path)
    cq.exporters.export(body, stem(path) + "_step.stl", tolerance=0.02, angularTolerance=0.1)
    return dict(valid=s.isValid(), solids=nsol, vol=s.Volume(), bbox=(bb.xlen, bb.ylen, bb.zlen))

def build(spec, stl=True, step=True):
    S = json.load(open(spec)); root = os.path.dirname(os.path.abspath(spec)); base = os.path.join(root, S["name"])
    if not (S.get("profile") or S.get("plates") or S.get("lofts")): raise SystemExit("spec needs a profile, lofts or plates")
    write_scad(S, root, base + ".scad"); say("scad ->", base + ".scad", "(parts + drawing tables: asm.py --drawings works on it)")
    if S.get("holes"): say(f"hole table -> {base}_holes.csv ({write_holes_csv(S, base + '_holes.csv')} holes, from the origin)")
    out = dict(scad=base + ".scad")
    if stl:
        r = subprocess.run(["bash", os.path.join(HERE, "render.sh"), base + ".scad", "--no-png"], capture_output=True, text=True)
        for l in (r.stdout + r.stderr).splitlines():
            if any(k in l for k in ("bbox", "ERROR", "WATERTIGHT", "MANIFOLD", "STL")): say(l)
        out["stl"] = base + ".stl" if r.returncode == 0 else None
    if step:
        st = write_step(S, root, base + ".step"); out["step"] = base + ".step"; out["step_info"] = st
        say(f"STEP -> {base}.step  valid {st['valid']}  solids {st['solids']}  vol {st['vol']:.0f} mm3  "
            f"bbox {st['bbox'][0]:.2f} x {st['bbox'][1]:.2f} x {st['bbox'][2]:.2f}  (+ {S['name']}_step.stl to check)")
        if not st["valid"] or st["solids"] != 1: say("STEP PROBLEM: expected one valid solid")
    return out

# ------------------------------------------------------------------ commands -----
def cmd_inspect(a):
    import gc
    src = resolve(a.mesh); m = load(src); nf = len(m.faces); big = nf > 1.5e6
    say(f"faces {nf}  verts {len(m.vertices)}" + ("" if big else f"  watertight {m.is_watertight}"))
    say("bounds", m.bounds.round(2).tolist(), " extents", m.extents.round(2).tolist())
    f = m.faces[np.random.default_rng(0).choice(nf, min(nf, 200000), replace=False)]
    e = np.linalg.norm(m.vertices[f] - m.vertices[np.roll(f, 1, axis=1)], axis=2).ravel()
    say(f"edge length median {np.median(e):.3f} mm (smallest reliable feature ~{2*np.median(e):.2f} mm)")
    if not src.lower().endswith(".stl"):
        m.export(stem(src) + "_full.stl"); say("full detail ->", stem(src) + "_full.stl (measure on this)")
    work = m
    if big:
        import fast_simplification
        v, fc = fast_simplification.simplify(m.vertices.astype(np.float32), m.faces.astype(np.int64), 1 - WORK_FACES/nf)
        del m, f, e; gc.collect()
        work = trimesh.Trimesh(v, fc); work.export(stem(src) + "_work.stl")
        say(f"light copy ({len(work.faces)} faces) -> {stem(src)}_work.stl (views and quick looks; measure on full detail)")
        say(f"watertight (light copy) {work.is_watertight}")
        m = work
    bodies = sorted(work.split(only_watertight=False), key=lambda b: -len(b.faces))
    say(f"bodies {len(bodies)} (listing those over 1% of faces):")
    for i, b in enumerate(bodies):
        if len(b.faces) < 0.01*len(work.faces): break
        say(f"  #{i} faces {len(b.faces)} centre {b.vertices.mean(0).round(1).tolist()} extents {b.extents.round(1).tolist()}")
    if not m.is_watertight:
        say("OPEN MESH = partial scan: surfaces the scanner never saw must be measured by the user or assumed - ask.")
    out = stem(src) + "_views.png"; views(work, out, os.path.basename(src)); say("views ->", out)
    say("next: turned part -> align MESH; flat mating face (bellhousing, flange, manifold) -> align MESH --face")

def cmd_align(a):
    import gc
    src = resolve(a.mesh); m = load(src)
    if a.face:
        mf, info = face_frame(m, nums(a.centre) if a.centre else None)
        del m; gc.collect()
        out = stem(src) + "_face.stl"; mf.export(out); f = info["face"]
        json.dump({"R": info["R"].tolist(), "point": list(map(float, info["point"])), "centre_xy": list(map(float, info["centre"]))},
                  open(stem(src) + "_face_xform.json", "w"), indent=1)
        say(f"face: normal {np.round(f['normal'], 5).tolist()}  area ~{f['area']:.0f} mm2  flat {f['flat_p2']:+.3f}..{f['flat_p98']:+.3f} mm  "
            f"(part beyond it: {100*f['beyond']:.2f}% of surface)")
        say(f"face centroid ({info['face_xy'][0]:.2f},{info['face_xy'][1]:.2f}); bore/shaft stacks under the face (nearest first):")
        for n, cx, cy, ds, dist in info["cands"][:6]:
            say(f"  ({cx:8.2f},{cy:8.2f})  {n:2d} slices  dia {min(ds):.2f}..{max(ds):.2f}  {dist:6.1f} mm from face centroid")
        say(f"origin: {info['how']} -> ({info['centre'][0]:.3f},{info['centre'][1]:.3f})" +
            ("   [another centre: align --face --centre=X,Y with a line above]" if info["cands"] else ""))
        say("aligned ->", out, " z=0 = face, +z away from the part, +y = up as scanned; bounds", mf.bounds.round(1).tolist())
        views(mf, stem(out) + "_views.png", "face frame"); say("views ->", stem(out) + "_views.png")
        say("next: holes MESH_face.stl; outline MESH_face.stl --z -1,-6 --to 0,0 --inner")
        return
    ax, c, score = fit_axis(m, a.pca)
    m2, R, zmin = to_axis_frame(m, ax, c)
    if big_end_down(m2) == a.flip: ax = -ax; m2, R, zmin = to_axis_frame(m, ax, c)   # wider end at z=0 unless --flip
    del m; gc.collect()
    out = stem(src) + "_aligned.stl"; m2.export(out)
    json.dump({"R": R.tolist(), "c": list(map(float, c)), "zshift": -zmin}, open(stem(src) + "_xform.json", "w"), indent=1)
    say("PCA alignment (thinnest direction = Z)" if a.pca else
        f"revolution axis, median residual {score:.3f} ({'good' if score < 1 else 'poor: maybe not a turned part - try --face or --pca'})")
    say("axis", np.round(ax, 5).tolist(), "through", np.round(c, 3).tolist())
    say("aligned ->", out, " bounds", m2.bounds.round(2).tolist(), " (wider end at z=0; --flip for the other end)")
    views(m2, stem(out) + "_views.png", "aligned"); say("views ->", stem(out) + "_views.png")

def cmd_rotate(a):
    m = rotate_mesh(load(a.mesh), a.deg, nums(a.centre) if a.centre else None)
    out = a.out or resolve(a.mesh); m.export(out); say(f"rotated {a.deg} deg" + (f" about centre {a.centre}" if a.centre else "") + " ->", out)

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
        if max(p["dia"]) - min(p["dia"]) > 1.5:
            say("  NOTE: holes of several sizes - use `holes`, which groups them; the pattern lines below lump them together")
        say(f"  pattern of {p['n']}: PCD {p['pcd']:.3f} (min {p['pcd_min']:.3f} max {p['pcd_max']:.3f})")
        say("  angular gaps", p["gaps"]); say("  spacing to next", p["spacing"])
        if p["kind"] == "EVEN": say(f"  EVEN pattern of {p['count']}, phase {p['phase']:.2f} deg")
        elif p["kind"] == "EVEN_MISSING":
            say(f"  EVEN pattern of {p['count']} with {p['count']-p['n']} not cut at this z (near {p['missing']} deg), "
                f"phase {p['phase']:.2f} deg - check another z")
        else: say("  UNEVEN pattern - put every measured centre in the spec; never assume square or even")
        say(f"  mirror line {p['mirror_deg']:.2f} deg (worst mismatch {p['mirror_err']:.3f} mm) -> rotate --deg {-p['mirror_deg']:.2f} puts it on X")

def cmd_holes(a):
    src = resolve(a.mesh); m = load(src)
    H = track_holes(m, a.depth, a.rmax)
    centre = [h for h in H if math.hypot(h["x"], h["y"]) < 2.0]; H = [h for h in H if math.hypot(h["x"], h["y"]) >= 2.0]
    G = group_holes(H)
    for c in centre: say(f"on the origin (bore/shaft): {hole_text(c)}")
    say(f"{len(H)} holes in {len(G)} groups (z=0 = face; depths are what the scanner saw - a through hole may read short):")
    for g in sorted(G, key=lambda g: -g["count"]):
        say(f"\n  group {g['id']}: {g['count']}x  {g['kind']}  dia {g['d_min']:.2f}..{g['d_max']:.2f}  e.g. {hole_text(g['holes'][0])}")
        if g["count"] >= 3:
            p = analyse_pattern([(h["x"], h["y"], h["d"]/2) for h in g["holes"]])
            say(f"    pattern: PCD {p['pcd']:.2f} ({p['pcd_min']:.2f}..{p['pcd_max']:.2f})  {p['kind']}" +
                (f" of {p['count']} phase {p['phase']:.2f}" if p["kind"] != "UNEVEN" else "") +
                f"  mirror line {p['mirror_deg']:.2f} deg (mismatch {p['mirror_err']:.2f})")
        for h in sorted(g["holes"], key=lambda h: math.atan2(h["y"], h["x"])):
            say(f"    ({h['x']:8.3f},{h['y']:8.3f})  r {math.hypot(h['x'], h['y']):7.2f}  ang {math.degrees(math.atan2(h['y'], h['x'])):7.1f}  {hole_text(h)}")
    js = stem(src) + "_holes.json"
    json.dump(dict(centre=centre, holes=H, groups=[{k: v for k, v in g.items() if k != "holes"} for g in G]), open(js, "w"), indent=1)
    rows = ["group,x,y,r,angle_deg,dia,steps,visible_depth,chamfer"]
    for h in sorted(H, key=lambda h: (h["group"], math.atan2(h["y"], h["x"]))):
        rows.append(f"{h['group']},{h['x']:.3f},{h['y']:.3f},{math.hypot(h['x'], h['y']):.3f},{math.degrees(math.atan2(h['y'], h['x'])):.2f},"
                    f"{h['d']:.2f},{' then '.join('%.2f x %.1f' % (s['d'], s['z_top'] - s['z_bot']) for s in h['segs'])},{h['depth']:.1f},{h['chamfer'] or ''}")
    open(stem(src) + "_holes.csv", "w").write("\n".join(rows) + "\n")
    say(f"\n-> {js}, {stem(src)}_holes.csv   (spec: one holes entry per group; stepped = pocket/counterbore)")
    if a.plate_spec:
        t = a.plate_spec; outl = stem(src) + "_outline.json"
        spec = {"name": os.path.basename(stem(src)) + "_plate", "fn": 96,
                "sheet": {"mat": "EN AW-6061-T6", "finish": "As machined", "qty": 1, "origin": "0,0,0",
                          "notes": ["View from the side away from the scanned part", "Coordinates from the origin (bore/shaft axis)"]},
                "plates": [{"label": "plate", "z0": 0, "z1": t, "offset": 0,
                            "outline": os.path.basename(outl) if os.path.exists(outl) else "RUN outline ... --inner FIRST"}],
                "holes": []}
        for g in sorted(G, key=lambda g: -g["count"]):
            if g["shallow"]: continue
            e = {"label": f"group {g['id']}: {g['count']}x {g['kind']} (measured Ø{g['d_min']:.2f}..{g['d_max']:.2f}) - SET d (tap drill/clearance), tap or fit",
                 "d": round(g["d_mean"], 2), "z0": -1, "z1": t + 1, "at": [[round(h["x"], 3), round(h["y"], 3)] for h in g["holes"]]}
            if g["pocket"]: e["pocket"] = {"d": round(g["d_mean"], 2), "depth": round(g["pocket"][0], 1), "side": "z0"}
            spec["holes"].append(e)
        sp_ = stem(src) + "_plate.json"; json.dump(spec, open(sp_, "w"), indent=1)
        say(f"starter plate spec -> {sp_}: plate {t} mm on the face (z0 = mating side), one holes entry per group; "
            "edit d/tap/fit/pocket, add a centre bore, then build it")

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
    out = stem(resolve(a.mesh)) + "_profile.png"; plt.tight_layout(); plt.savefig(out, dpi=70); plt.close()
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
    zz = nums(a.z); za, zb = zz[0], zz[-1]; t0, t1 = nums(a.to)
    o = measure_outline(load(a.mesh), za, zb, t0, t1, a.step, a.rmin, a.inner)
    out = a.out or stem(resolve(a.mesh)) + "_outline.json"
    json.dump({k: o[k] for k in ("z0", "z1", "step", "start", "r0", "r1", "r_inner", "bridged") if k in o}, open(out, "w"))
    say(f"outline r {o['rmin']:.2f}..{o['rmax']:.2f}; side draft {o['draft']:+.4f} mm/mm (kept); z {t0}..{t1}")
    if o["bridged"]: say("  BRIDGED (no material at either height, outline interpolated across):", ", ".join(f"{a_:g}..{b_:g} deg" for a_, b_ in o["bridged"]))
    if o["differs"]: say("  outline differs >3 mm between the two heights (notch or step at one height):", ", ".join(f"{a_:g}..{b_:g} deg" for a_, b_ in o["differs"]))
    if a.inner and o.get("inner_min"): say(f"  inner edge of the face ring: min r {o['inner_min']:.2f} (largest clear opening Ø{2*o['inner_min']:.1f})")
    say("  (radial outline: assumes every ray from the origin crosses the outer edge once)")
    say("outline ->", out, "(a 'lofts' entry, or a plate's 'outline', in the build spec)")

def cmd_shell(a):
    src = resolve(a.mesh); s = make_shell(load(src), a.pitch, a.clip_z)
    out = stem(src) + "_shell.stl"; s.export(out)
    say(f"shell: watertight {s.is_watertight}  faces {len(s.faces)}  volume {s.volume/1e6:.2f} L  bounds {s.bounds.round(1).tolist()}")
    say("->", out, "(reference body for an assembly: import() it as a hw_ part; detail ~ pitch)")

def cmd_build(a): build(a.spec, stl=not a.no_stl, step=not a.no_step)

def cmd_deviation(a):
    scan, mdl = load(a.scan), load(a.model)
    if not mdl.is_watertight: say("WARNING: model is not watertight")
    ex = [tuple(nums(e)) for e in (a.exclude_z or [])]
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
def scanlike(m, ang_deg, axis, offset, noise, seed=3, drop=None):
    ax = np.asarray(axis, float); ax /= np.linalg.norm(ax)
    Rm = trimesh.transformations.rotation_matrix(math.radians(ang_deg), ax)[:3, :3]
    keep = np.ones(len(m.faces), bool) if drop is None else ~drop(m)
    v = m.vertices @ Rm.T + offset + np.random.default_rng(seed).normal(0, noise, m.vertices.shape)
    return trimesh.Trimesh(v, m.faces[keep], process=True), Rm

def selftest_turned(d, res):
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
    if not out.get("stl"): res.append(("turned: reference part renders (run setup.sh)", False)); return
    m = load(out["stl"]).subdivide_to_size(max_edge=3.0)
    scan, Rm = scanlike(m, 35, [0.3, 1, 0.2], [12, -7, 30], 0.01,
                        drop=lambda m: (m.triangles_center[:, 2] < 0.01) & (m.face_normals[:, 2] < -0.9))
    a_fit, c_fit, score = fit_axis(scan)
    tilt = math.degrees(math.acos(min(1, abs(a_fit @ (Rm @ [0, 0, 1])))))
    res.append((f"turned align: axis recovered within 0.1 deg ({tilt:.3f}), residual {score:.3f} < 1", tilt < 0.1 and score < 1))
    al, _, _ = to_axis_frame(scan, a_fit, c_fit)
    if not big_end_down(al): al, _, _ = to_axis_frame(scan, a_fit, c_fit, flip=True)
    c = find_centre(al, [50]); C = c[1:3] if c else (0, 0)
    s = measure_circles(al, [34, 5], C); pm, ps = s[0]["pattern"], s[1]["pattern"]
    sp = sorted(pm["spacing"]) if pm else []
    res.append((f"turned circles: 4-hole UNEVEN 60.2/60.2/66/76 (got {sp}), 5-hole EVEN PCD 100",
                bool(pm and ps) and pm["kind"] == "UNEVEN" and np.allclose(sp, [60.208, 60.208, 66, 76], atol=0.15)
                and ps["kind"] == "EVEN" and abs(ps["pcd"] - 100) < 0.15))
    pat = analyse_pattern([(x, y, 3) for x, y in hole_centres({"pcd": 100, "n": 5, "phase": 10})[:4]])
    res.append(("turned circles: a 5-pattern with one hole hidden reads EVEN_MISSING near -62 deg",
                pat["kind"] == "EVEN_MISSING" and pat["count"] == 5 and abs(pat["missing"][0] + 62) < 0.5))
    if not (pm and ps): return
    fin = rotate_mesh(al, -pm["mirror_deg"], C)
    o = measure_outline(fin, 32, 36, 30, 38)
    res.append((f"turned outline: flange r {o['rmin']:.2f}..{o['rmax']:.2f} vs 44..55.44, nothing bridged",
                abs(o["rmin"] - 44) < 0.3 and abs(o["rmax"] - 55.44) < 0.4 and not o["bridged"]))
    sm = measure_circles(fin, [34], (0, 0))[0]["pattern"]
    rec = dict(truth, name="recovered", lofts=[dict(o, label="flange")])
    rec["holes"] = [{"d": 9, "z0": 29, "z1": 39, "at": sm["centres"]}, dict(truth["holes"][1], phase=ps["phase"] - pm["mirror_deg"])]
    json.dump(rec, open(os.path.join(d, "recovered.json"), "w"))
    import importlib.util
    step_ok = importlib.util.find_spec("cadquery") is not None
    out2 = build(os.path.join(d, "recovered.json"), stl=True, step=step_ok)
    _, dev = deviation(fin, load(out2["stl"]), n=40000)
    res.append((f"turned deviation: rebuilt model within 0.08 mm median of the scan (got {np.median(dev):.3f})", np.median(dev) < 0.08))
    if step_ok:
        si = out2["step_info"]; _, dv2 = deviation(fin, load(os.path.join(d, "recovered_step.stl")), n=20000)
        res.append((f"turned step: one valid solid, matches scan ({np.median(dv2):.3f} median)", si["valid"] and si["solids"] == 1 and np.median(dv2) < 0.08))

def selftest_face(d, res):
    """A bellhousing-like face: irregular flange ring with a slot, mixed holes, a shaft under the face."""
    th = np.arange(-180, 180, 0.5)
    r_out = 200 + 15*np.cos(np.radians(3*th + 20)) + 5*np.sin(np.radians(5*th))   # 180..220, irregular
    r_out[(th > 172) & (th < 178)] = 120            # a slot right through the ring (clutch-fork window)
    pol = lambda r, angs: [[round(r*math.cos(math.radians(a)), 3), round(r*math.sin(math.radians(a)), 3)] for a in angs]
    bolts = pol(165, [150, 112, 58, 17, -38, -108])  # uneven
    dowels = pol(166, [81, -152])
    small = pol(171, [-14, 97, -79])
    truth = {"name": "bell", "fn": 64,
             "profile": [[0, -60], [45, -60], [45, -30], [11.15, -30], [11.15, -2], [0, -2]],      # shaft Ø22.3 ending 2 mm under the face
             "plates": [{"label": "flange", "z0": -20, "z1": 0, "outline": {"r": r_out.round(3).tolist(), "step": 0.5, "start": -180}}],
             "holes": [{"d": 290, "z0": -21, "z1": 1, "at": [[0, 0]]},
                       {"d": 11.9, "z0": -21, "z1": 1, "at": bolts},
                       {"d": 11.0, "z0": -21, "z1": 1, "at": dowels, "pocket": {"d": 15.0, "depth": 9.5, "side": "z1"}},
                       {"d": 6.0, "z0": -21, "z1": 1, "at": small}]}
    json.dump(truth, open(os.path.join(d, "bell.json"), "w"))
    out = build(os.path.join(d, "bell.json"), stl=True, step=False)
    if not out.get("stl"): res.append(("face: reference part renders", False)); return
    m = load(out["stl"]).subdivide_to_size(max_edge=6.0)
    off = np.array([250, -40, 400.0])
    scan, Rm = scanlike(m, 28, [1, -0.4, 0.3], off, 0.01, seed=5, drop=lambda m: m.triangles_center[:, 2] < -58)
    mf, info = face_frame(scan)
    tilt = math.degrees(math.acos(min(1, info["face"]["normal"] @ (Rm @ [0, 0, 1]))))
    ctrue = (off - info["point"]) @ info["R"].T            # the true shaft axis (model origin) in the face frame
    cerr = math.hypot(ctrue[0] - info["centre"][0], ctrue[1] - info["centre"][1])
    res.append((f"face align: normal within 0.05 deg ({tilt:.3f}), origin on the shaft within 0.05 mm ({cerr:.3f}), found automatically",
                tilt < 0.05 and cerr < 0.05 and abs(ctrue[2]) < 0.05 and info["how"] == "auto"))
    H = [h for h in track_holes(mf, 30) if math.hypot(h["x"], h["y"]) >= 2]; G = group_holes(H)
    byd = {round(g["d_mean"]): g for g in G}
    st = byd.get(15)
    ok_groups = len(G) == 3 and set(byd) == {12, 15, 6} and byd[12]["count"] == 6 and byd[15]["count"] == 2 and byd[6]["count"] == 3
    step_ok = bool(st) and all(len(h["segs"]) == 2 and abs(h["segs"][0]["d"] - 15) < 0.15 and abs(h["segs"][1]["d"] - 11) < 0.15
                               and abs((h["segs"][0]["z_top"] - h["segs"][0]["z_bot"]) - 9.5) < 0.8 for h in st["holes"])
    res.append((f"holes: 3 size groups (6x Ø11.9, 2x stepped Ø15 ↧9.5 -> Ø11, 3x Ø6); got {[(g['count'], g['d_mean'], len(g['holes'][0]['segs'])) for g in G]}",
                ok_groups and step_ok))
    A = (info["R"] @ Rm)[:2, :2]   # model xy -> face-frame xy
    T = np.array(bolts + dowels + small, float) @ A.T + ctrue[:2] - info["centre"]
    M = np.array([[h["x"], h["y"]] for h in H]) if H else np.zeros((0, 2))
    err = max(np.min(np.linalg.norm(M - t, axis=1)) for t in T) if len(M) else 99
    res.append((f"holes: every centre within 0.05 mm of the truth ({err:.3f})", err < 0.05))
    o = measure_outline(mf, -1, -6, 0, 0, 0.5, inner=True)
    v = A @ [math.cos(math.radians(175)), math.sin(math.radians(175))]; slot = math.degrees(math.atan2(v[1], v[0]))
    hit = [b for b in o["bridged"] if b[0] - 3 <= slot <= b[1] + 3 or b[0] - 3 <= slot + 360 <= b[1] + 3]
    res.append((f"outline: slot at {slot:.1f} deg reported bridged ({o['bridged']}); inner opening r {o.get('inner_min') or 0:.2f} vs 145",
                len(hit) == 1 and len(o["bridged"]) == 1 and bool(o.get("inner_min")) and abs(o["inner_min"] - 145) < 0.5))
    if not (st and 12 in byd): return
    plate = {"name": "plate", "fn": 64, "sheet": {"mat": "EN AW-6061-T6", "origin": "0,0,0"},
             "plates": [{"label": "plate", "z0": 0, "z1": 12.7, "outline": o}],
             "holes": [{"d": 8.5, "tap": "M10x1.5", "z0": -1, "z1": 13.7, "at": [[h["x"], h["y"]] for h in byd[12]["holes"]]},
                       {"d": 8.5, "tap": "M10x1.5", "z0": -1, "z1": 13.7, "at": [[h["x"], h["y"]] for h in st["holes"]],
                        "pocket": {"d": 15, "fit": "H7", "depth": 6, "side": "z0"}},
                       {"d": 160, "z0": -1, "z1": 13.7, "at": [[0, 0]]}]}
    json.dump(plate, open(os.path.join(d, "plate.json"), "w"))
    import importlib.util
    has_cq = importlib.util.find_spec("cadquery") is not None
    po = build(os.path.join(d, "plate.json"), stl=True, step=has_cq)
    pm = load(po["stl"]) if po.get("stl") else None
    csvp = os.path.join(d, "plate_holes.csv"); csv = open(csvp).read() if os.path.exists(csvp) else ""
    scad = open(po["scad"]).read(); holes_ok = False
    if pm is not None:
        want = byd[12]["holes"] + st["holes"]
        cs = [c for c in (fit_circle(e) for e in loops(pm, 9) if len(e) > 20) if c[2] < 6]
        holes_ok = len(cs) == 8 and max(min(math.hypot(c[0] - h["x"], c[1] - h["y"]) for h in want) for c in cs) < 0.02
        pk = [fit_circle(e) for e in loops(pm, 3) if len(e) > 20]
        holes_ok = holes_ok and sum(1 for c in pk if abs(2*c[2] - fit_mid("H7", 15)) < 0.05) == 2
    res.append(("build plate: watertight, 8 tapped holes on the measured centres, 2 H7 pockets on the z0 face, hole table + drawing rows",
                bool(pm is not None and pm.is_watertight) and holes_ok and csv.count("\nH") == 9
                and '"M10x1.5-6H THRU"' in scad and '"H7"' in scad and "origin=0,0,0" in scad))
    if has_cq:
        si = po["step_info"]; res.append(("build plate STEP: one valid solid", si["valid"] and si["solids"] == 1))
    sh = make_shell(scan, pitch=4.0)
    res.append((f"shell: watertight simplified copy ({len(sh.faces)} faces)", sh.is_watertight and sh.volume > 0))
    # zip input + the holes command end to end with a starter plate spec
    import io, contextlib
    fs = os.path.join(d, "bellscan.obj"); scan.export(fs)
    with zipfile.ZipFile(os.path.join(d, "bellscan.zip"), "w") as z: z.write(fs, "scan/bellscan.obj"); z.writestr("license.txt", "test")
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        main(["align", os.path.join(d, "bellscan.zip"), "--face"])
        fstl = os.path.join(d, "bellscan_unzipped", "bellscan_face.stl")
        main(["holes", fstl, "--depth", "30", "--plate-spec", "12.7"])
    txt = buf.getvalue(); spj = os.path.join(d, "bellscan_unzipped", "bellscan_face_plate.json")
    sp = json.load(open(spj)) if os.path.exists(spj) else {}
    hs = sp.get("holes", [])
    res.append(("zip in -> align --face -> holes --plate-spec: starter spec with 3 hole groups, the dowels as a 9.5 pocket",
                "zip: using bellscan.obj" in txt and "origin: auto" in txt and len(hs) == 3 and sum(len(h["at"]) for h in hs) == 11
                and sum(1 for h in hs if h.get("pocket") and abs(h["pocket"]["depth"] - 9.5) < 0.8) == 1))

def selftest_point_cloud(d, res):
    # a scanner's fused point cloud (PLY with vertices + normals, no faces) is refused with a clear ask, not a crash
    p = os.path.join(d, "scan_fuse.ply")
    pts = np.random.default_rng(5).normal(size=(500, 3)).astype("<f4"); nrm = pts / np.linalg.norm(pts, axis=1, keepdims=True)
    with open(p, "wb") as f:
        f.write(b"ply\nformat binary_little_endian 1.0\ncomment created by revopoint 3D\nelement vertex 500\n"
                + b"".join(b"property float %s\n" % k for k in (b"x", b"y", b"z", b"nx", b"ny", b"nz")) + b"end_header\n")
        f.write(np.hstack([pts, nrm.astype("<f4")]).tobytes())
    try: load(p); msg = ""
    except SystemExit as e: msg = str(e)
    res.append(("point-cloud PLY refused with a request for the meshed export", "POINT CLOUD, NOT A MESH" in msg and "_mesh.ply" in msg))

def selftest():
    import tempfile
    d = tempfile.mkdtemp(); res = []
    selftest_point_cloud(d, res)
    selftest_turned(d, res)
    selftest_face(d, res)
    ok = bool(res) and all(r[1] for r in res)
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
    p.add_argument("--face", action="store_true"); p.add_argument("--centre")
    p = sp.add_parser("circles"); p.add_argument("mesh"); p.add_argument("--z", required=True); p.add_argument("--centre"); p.add_argument("--minpts", type=int, default=60)
    p = sp.add_parser("holes"); p.add_argument("mesh"); p.add_argument("--depth", type=float, default=40.0); p.add_argument("--rmax", type=float, default=20.0)
    p.add_argument("--plate-spec", type=float, metavar="THICKNESS", help="also write a starter build spec for a plate this thick on the face")
    p = sp.add_parser("rotate"); p.add_argument("mesh"); p.add_argument("--deg", type=float, required=True); p.add_argument("--centre"); p.add_argument("--out")
    p = sp.add_parser("profile"); p.add_argument("mesh"); p.add_argument("--wedges", default="-160,-100,-20,20,100,160")
    p.add_argument("--width", type=float, default=0.6); p.add_argument("--dz", type=float, default=2.0)
    p = sp.add_parser("outline"); p.add_argument("mesh"); p.add_argument("--z", required=True); p.add_argument("--to", required=True)
    p.add_argument("--step", type=float, default=1.0); p.add_argument("--rmin", type=float); p.add_argument("--inner", action="store_true"); p.add_argument("--out")
    p = sp.add_parser("shell"); p.add_argument("mesh"); p.add_argument("--pitch", type=float, default=3.0); p.add_argument("--clip-z", type=float)
    p = sp.add_parser("build"); p.add_argument("spec"); p.add_argument("--no-step", action="store_true"); p.add_argument("--no-stl", action="store_true")
    p = sp.add_parser("deviation"); p.add_argument("scan"); p.add_argument("model"); p.add_argument("--bands"); p.add_argument("--exclude-z", action="append")
    p.add_argument("--n", type=int, default=150000); p.add_argument("--tol", type=float, default=0.6)
    a = ap.parse_args(argv); globals()["cmd_" + a.cmd](a)

if __name__ == "__main__": main()
