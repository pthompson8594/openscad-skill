#!/usr/bin/env python3
"""asm.py model.scad [flags]  - export, check and package a multi-part OpenSCAD model.

Reads the `parts` table (and optional `checks`, `travel`, `report`, `variants`,
`bends` tables) from model.scad, exports every part (parallel, cached per part by
its CSG tree), prints one line per part that changed, then runs the asked checks.
  --only a,b       export/check just these parts (cache stays correct)
  --all            print every part line, not only changed ones
  --clash [--clear MM]  every pair: overlap regions (mm3, depth, where); gaps under MM
  --check          evaluate the `checks` table (also runs with --clash/--travel)
  --travel [G[:MM]]     move each `travel` group (or G by +-MM) to its extremes and test
  --section PLANE  2D section of the whole assembly, e.g. y=0, z=12, x=5,rz=30 (repeatable)
  --walls [MM]     thinnest wall per printed part; share of surface under MM (default 1.2)
  --print          print set -> <model>_print/: oriented STLs named by label, 3MF per plate,
                   overhang report
  --variant A,B    only these values of the `variants` table
  --holes [GAP]    holes in sheets within GAP mm (default 1) that overlap but miss
  --cut            flat sheets -> <model>_cut/*.dxf + cutlist.csv
  --step           flat sheets -> <model>_step/*.step (true solids, re-imported and checked)
  --bundle         zip model + print + cut + step + viewer as <model>_<rev>.zip
  --html [--title T]    markup viewer, model inside -> <model>.html (send it; marks stay on screen)
  --review         markup viewer as a folder to publish -> <model>_review/ (marks save to the page; Claude reads them)
  --selftest       planted faults; every check must catch its fault
Table rows: ["id","Label","note",[ex,ey,ez],"#colour","group=G","print=x180","plate=P","mat=PETG"]
(only id is required).
"""
import argparse, base64, hashlib, itertools, json, math, os, re, shutil, struct, subprocess, sys, zipfile
from concurrent.futures import ThreadPoolExecutor

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
OSCAD = os.path.join(HERE, "oscad.sh")


PINS = {"meshoptimizer": "meshoptimizer>=0.24,<2", "matplotlib": "matplotlib>=3.6,<4", "ezdxf": "ezdxf>=1.1,<2", "numpy": "numpy>=1.24,<3", "manifold3d": "manifold3d>=3.0,<4", "scipy": "scipy>=1.10,<2", "pillow": "pillow>=10.1,<13", "cadquery": "cadquery>=2.4,<3"}


def need(mod, pipname=None, quiet=False):
    """import a module, installing it with pip if missing (system, then per-user); quiet: no message when that fails"""
    try:
        return __import__(mod)
    except ImportError:
        pass
    import importlib, site
    err = ""
    for extra in ([], ["--user"], ["--break-system-packages"], ["--user", "--break-system-packages"]):
        r = subprocess.run([sys.executable, "-m", "pip", "install", "-q", PINS.get(pipname or mod, pipname or mod)] + extra, capture_output=True, text=True, cwd=os.path.dirname(os.path.abspath(__file__)))
        if r.returncode == 0:
            break
        err = (r.stderr.strip().splitlines() or [""])[-1]
    try:
        site.addsitedir(site.getusersitepackages())
    except Exception:
        pass
    importlib.invalidate_caches()
    try:
        return __import__(mod)
    except ImportError:
        if not quiet:
            sys.stderr.write("could not install %s with pip: %s\n" % (pipname or mod, err))
        return None


np = need("numpy") or sys.exit("asm.py: needs numpy (pip install numpy)")

STEEL = ["#5f6f80", "#74879a", "#8a9bb0", "#a7b4c2", "#4b5a6b", "#9fb0c2", "#c98a2b", "#d9dee4"]
HW = ["#3f7d5a", "#b5533c", "#b98a3e", "#3b4047", "#2f5f8f", "#3f7fb5", "#6a6f78", "#7a5c8f"]
TAGS = ("group", "move", "print", "plate", "mat", "flex", "qty", "pieces", "bought", "known", "show")
KNOWN = ("nonmanifold", "open", "pieces")   # faults a part may be tagged known= for
HWLIKE = re.compile(r"^hw[a-z0-9]?[_.-]", re.I)   # with not hw_: hwf_x, hw-x, HW_x look bought but are not
SHARED = [os.environ.get("OPENSCAD_SKILL_CACHE") or os.path.expanduser("~/.cache/openscad-skill/parts")]
SHARED_MAX = 2 * 1024 ** 3   # bytes kept in the shared part cache; oldest used go first
SHARED_HITS = [0]
PIECES_SAME = []
USERLIBS = [os.path.expanduser("~/.local/share/OpenSCAD/libraries"), os.path.expanduser("~/Documents/OpenSCAD/libraries")]
PFX = [""]
FAULTS = {"render": 0, "found": 0}
IGNORE = set()
META = {}
TREE = {}   # travel: moving group -> the group it rides on (on=)


BRIEF = [False]
QUIET = re.compile(r"^(\S+: [0-9.]+ x [0-9.]+ x [0-9.]+ \| vol|unchanged: |   \d+: [0-9.]+ mm3, depth |   \.\.\. \d+ more$|gap \S+ ~ |   closest without overlap|   nothing within|"
                   r"   same as |   same shape, only moved|   gap \S+ ~ |   \S+: [xyzuv]\[|   overhang .*: \.\.\.|bom: |print: \d+ files)")


RUNLOG = []


def say(*a):
    line = " ".join(str(x) for x in a)
    RUNLOG.append(PFX[0] + line)
    if BRIEF[0] and QUIET.match(line):
        return
    print(PFX[0] + line)


# ---------------------------------------------------------------- engine ----
def scad_env(native=False):
    e = dict(os.environ)
    e["OPENSCADPATH"] = os.path.join(os.path.dirname(HERE), "lib") + os.pathsep + e.get("OPENSCADPATH", "")
    if native:
        e["OSCAD_ENGINE"] = "native"
    return e


TIMEOUT = int(os.environ.get("OSCAD_TIMEOUT", "900"))


def run_scad(args, native=False):
    try:
        return subprocess.run(["bash", OSCAD] + args, capture_output=True, text=True, env=scad_env(native), timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(args, 124, "", "ERROR: OpenSCAD took longer than %d s and was stopped (set OSCAD_TIMEOUT to allow more)" % TIMEOUT)


_ENG = {}


def engine():
    if "id" not in _ENG:
        r = subprocess.run(["bash", OSCAD, "--which"], capture_output=True, text=True, env=scad_env())
        _ENG["id"] = r.stdout.strip() or "none"
        _ENG["native"] = bool(re.search(r"native|PNG previews: /", _ENG["id"]))
    return _ENG["id"]


def defargs(defs):
    out = []
    for k, v in defs:
        out += ["-D", "%s=%s" % (k, json.dumps(v) if isinstance(v, (str, bool, list)) or v is None else repr(v))]
    return out


def warnings_of(stderr):
    seen, out = set(), []
    for l in stderr.splitlines():
        if re.match(r"^(WARNING|ERROR|DEPRECATED)", l):
            l = re.sub(r"\s+", " ", l.strip())[:200]
            if l not in seen:
                seen.add(l)
                out.append(l)
    return out


def deps(scad, seen=None):
    """files the model reads: itself, include/use (recursive), literal import()/surface()"""
    seen = set() if seen is None else seen
    p = os.path.abspath(scad)
    if p in seen or not os.path.isfile(p):
        return seen
    seen.add(p)
    if not p.endswith(".scad"):
        return seen
    t = open(p, errors="replace").read()
    t = re.sub(r"/\*.*?\*/", "", t, flags=re.S)
    t = re.sub(r"//[^\n]*", "", t)
    lits = re.findall(r'\b(?:import|surface)\s*\(\s*(?:file\s*=\s*)?"([^"]+)"', t)
    t = re.sub(r'"(?:\\.|[^"\\])*"', '""', t)
    d = os.path.dirname(p)
    libs = [d] + [x for x in scad_env()["OPENSCADPATH"].split(os.pathsep) if x] + USERLIBS
    for name in re.findall(r"\b(?:include|use)\s*<([^>]+)>", t):
        for b in libs:
            q = os.path.join(b, name)
            if os.path.isfile(q):
                deps(q, seen)
                break
    for name in lits:
        q = os.path.join(d, name)
        if os.path.isfile(q):
            seen.add(os.path.abspath(q))
    return seen


def hash_files(files, extra=""):
    h = hashlib.sha1(extra.encode())
    for f in sorted(files):
        h.update(f.encode())
        h.update(open(f, "rb").read())
    return h.hexdigest()


# ----------------------------------------------------------- tables ----------
TABLES = ["parts", "bends", "k_factor", "checks", "travel", "report", "variants", "variant", "drawing"]


def scad_to_json(s):
    out = []
    for i, chunk in enumerate(re.split(r'("(?:\\.|[^"\\])*")', s)):
        if i % 2:
            out.append(chunk)
        else:
            chunk = re.sub(r"\bundef\b", "null", chunk)
            chunk = re.sub(r"-?\binf\b|\bnan\b", "null", chunk)
            out.append(chunk)
    return json.loads("".join(out))


def evaluate(scad, defs, cachedir):
    key = hash_files(deps(scad), engine() + json.dumps(defs))
    cf = os.path.join(cachedir, ".tables.json")
    if os.path.exists(cf):
        c = json.load(open(cf))
        if c.get("key") == key and c["t"].get("parts"):
            return c["t"]
    d = os.path.dirname(os.path.abspath(scad))
    if re.search(r"[<>\n\r]", os.path.basename(scad)):
        sys.exit("asm.py: rename the model file - its name may not contain < > or line breaks")
    w = os.path.join(d, ".asm_eval_%d.scad" % os.getpid())
    e = w[:-5] + ".echo"
    try:
        open(w, "w").write("include <%s>\n" % os.path.basename(scad) + "".join(
            'echo(ASM_%s=is_undef(%s)?"__undef__":%s);\n' % (n, n, n) for n in TABLES))
        r = run_scad(["-o", e] + defargs([("part", "__none__")] + defs) + [w])
        txt = (open(e).read() if os.path.exists(e) else "") + "\n" + r.stdout + "\n" + r.stderr
    finally:
        for f in (w, e):
            if os.path.exists(f):
                os.remove(f)
    clash_ = []
    for name, l1, l2, l3 in re.findall(r"WARNING: [\"']?(\w+)[\"']? was assigned on line (\d+)(?: of [\"'][^\"'\n]*[\"'])? but was overwritten(?: on line (\d+)| in file [^\n]*?, line (\d+))?", txt):
        if name in TABLES:
            l2 = l2 or l3
            clash_.append("`%s` is assigned twice (line %s%s): asm.py reads it as the %s table, and OpenSCAD keeps only one value for the whole file" % (
                name, l1, " and %s" % l2 if l2 else "", name))
    if clash_:
        sys.exit("asm.py: name clash - rename your own variable:\n  " + "\n  ".join(clash_))
    missing = sorted(set(re.findall(r"WARNING: Can't open (?:include file|library) '([^']+)'", txt)))
    if missing:
        hint = " - run scripts/get_bosl2.sh (or scripts/setup.sh) once" if any(m.startswith("BOSL2/") for m in missing) else \
            " - put the file beside the model or in an OpenSCAD library folder"
        sys.exit("asm.py: the model includes files that can't be found, so parts would render empty or wrong:\n  " +
                 "\n  ".join(missing[:8]) + ("\n  ... %d more" % (len(missing) - 8) if len(missing) > 8 else "") + "\n" + hint.lstrip(" -"))
    t = {}
    for n in TABLES:
        m = re.search(r"ECHO: ASM_%s = (.*)" % n, txt)
        v = None
        if m:
            try:
                v = scad_to_json(m.group(1).strip())
            except Exception:
                v = None
        t[n] = None if v == "__undef__" else v
    if not isinstance(t["parts"], list):
        errs = [l for l in txt.splitlines() if l.startswith("ERROR") or l.startswith("WARNING: Can't open")]
        if errs:
            sys.exit("asm.py: model failed to evaluate:\n" + "\n".join(errs[:5]))
        if "ECHO: ASM_parts" in txt:
            sys.exit("asm.py: the parts table could not be read - keep ids, labels and notes to plain text (no quotes, backslashes or line breaks)")
        sys.exit("asm.py: no `parts = [ ... ];` table found")
    if not t["parts"]:
        sys.exit("asm.py: the parts table is empty")
    t["_warn"] = [re.sub(r" in file \S*?([^/\s]+), line", r" in \1, line", x) for x in warnings_of(txt)]
    os.makedirs(cachedir, exist_ok=True)
    json.dump({"key": key, "t": t}, open(cf, "w"))
    return t


ID_OK = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9_.-]{0,62}[A-Za-z0-9_-])?$")
BIDI = re.compile("[\u200e\u200f\u202a-\u202e\u2066-\u2069\x00-\x1f\x7f]")
COLOR_OK = re.compile(r"^#[0-9A-Fa-f]{3,8}$")


def parse_parts(rows):
    out, bad = [], []
    for r in rows:
        r = [r] if isinstance(r, str) else r
        if not r or not isinstance(r[0], str) or not ID_OK.match(r[0]) or ".." in r[0]:
            bad.append(repr(r[0] if r else r))
            continue
        p = {"id": r[0], "label": r[0].replace("hw_", "").replace("_", " ").capitalize(), "note": "", "ex": None, "color": None, "tags": {}}
        strs = []
        for x in r[1:]:
            if isinstance(x, str):
                m = re.match(r"^(%s)=(.*)$" % "|".join(TAGS), x)
                if m:
                    p["tags"][m.group(1)] = m.group(2).strip()
                elif x.startswith("#"):
                    p["color"] = x if COLOR_OK.match(x) else None
                else:
                    strs.append(x)
            elif isinstance(x, list):
                p["ex"] = x
        if strs:
            p["label"] = strs[0]
        if len(strs) > 1:
            p["note"] = strs[1]
        bt = p["tags"].get("bought", "").lower()
        p["hw"] = p["id"].startswith("hw_") or bt in ("1", "true", "yes")
        if not p["hw"] and not bt and HWLIKE.match(p["id"]):
            say("%s: id looks like bought hardware but does not start with hw_, so it is treated as MADE (printed, cut, in the BOM as made, "
                "PIECES-checked) - rename it hw_..., or tag it bought=1 (bought=0 silences this)" % p["id"])
        kn = {x.strip().lower() for x in p["tags"].get("known", "").split(",") if x.strip()}
        if kn - set(KNOWN):
            say("%s: known=%s not understood - use %s" % (p["id"], ",".join(sorted(kn - set(KNOWN))), "|".join(KNOWN)))
        p["known"] = kn & set(KNOWN)
        p["label"], p["note"] = BIDI.sub("", p["label"])[:120], BIDI.sub("", p["note"])[:300]
        p["group"] = p["tags"].get("group", p["id"])
        p["move"] = p["tags"].get("move", p["group"])   # what it rides on; group= stays free for the viewer and pull-apart
        fx = p["tags"].get("flex", "")
        p["flex_all"] = fx.lower() in ("1", "true", "yes", "all")
        p["flex_with"] = set() if p["flex_all"] or not fx else {x.strip() for x in fx.split(",") if x.strip()}
        try:
            p["qty"] = max(1, int(p["tags"].get("qty", "1")))
        except ValueError:
            p["qty"] = 1
        try:
            p["pieces"] = max(1, int(p["tags"]["pieces"])) if "pieces" in p["tags"] else None
        except ValueError:
            p["pieces"] = None
        out.append(p)
    if bad:
        sys.exit("asm.py: part ids must be letters, digits, '_', '-' or '.', start with a letter or digit, and be at most 64 characters (they become file names): " + ", ".join(bad))
    return out


# ------------------------------------------------------------ meshes ---------
def read_stl(path):
    d = open(path, "rb").read()
    n = struct.unpack("<I", d[80:84])[0]
    a = np.frombuffer(d, dtype=np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]), count=n, offset=84)
    return a["v"].astype(np.float64)


def write_stl(path, tri):
    tri = np.asarray(tri, dtype=np.float64)
    n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    ln = np.linalg.norm(n, axis=1, keepdims=True)
    n = n / np.where(ln == 0, 1, ln)
    rec = np.zeros(len(tri), dtype=np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]))
    rec["n"], rec["v"] = n, tri
    with open(path, "wb") as f:
        f.write(b"asm.py".ljust(80, b" ") + struct.pack("<I", len(tri)) + rec.tobytes())


def weld(tri, dec=4):
    v, inv = np.unique(tri.reshape(-1, 3).round(dec), axis=0, return_inverse=True)
    f = inv.reshape(-1, 3)
    return v, f


def edge_faults(tri):
    """(open edges, edges shared by more than two faces) on the welded mesh"""
    v, f = weld(tri)
    f = f[(f[:, 0] != f[:, 1]) & (f[:, 1] != f[:, 2]) & (f[:, 0] != f[:, 2])]
    if not len(f):
        return 0, 0
    e = np.sort(np.concatenate([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]]), axis=1)
    _, cnt = np.unique(e, axis=0, return_counts=True)
    return int((cnt % 2 == 1).sum()), int((cnt > 2).sum())


def open_edges(tri):
    return edge_faults(tri)[0]


def stats(tri):
    op, nm = edge_faults(tri)
    lo, hi = tri.reshape(-1, 3).min(0), tri.reshape(-1, 3).max(0)
    vol = float(np.einsum("ij,ij->i", tri[:, 0], np.cross(tri[:, 1], tri[:, 2])).sum() / 6)
    return {"lo": lo.round(3).tolist(), "hi": hi.round(3).tolist(), "vol": round(abs(vol), 1), "tris": len(tri),
            "hash": hashlib.sha1(tri.astype(np.float32).tobytes()).hexdigest()[:16], "open": op, "nonman": nm}


_M3 = {}


def m3():
    if "m" not in _M3:
        _M3["m"] = need("manifold3d")
    return _M3["m"]


def manifold(p):
    if "man" not in p:
        M = m3()
        p["man"] = None
        if M is not None and p.get("tri") is not None:
            v, f = weld(p["tri"])
            f = f[(f[:, 0] != f[:, 1]) & (f[:, 1] != f[:, 2]) & (f[:, 0] != f[:, 2])]
            mesh = M.Mesh(vert_properties=v.astype(np.float32), tri_verts=f.astype(np.uint32))
            mesh.merge()
            man = M.Manifold(mesh)
            p["man"] = None if man.is_empty() else man
    return p["man"]


# ------------------------------------------------------------ export ---------
def part_warnings(w, model_warn):
    key = lambda x: re.sub(r" in (file )?.*", "", re.sub(r" of [\"'][^\"']*[\"']", "", x)).replace("'", '"')
    mw = {key(x) for x in model_warn}
    return [x for x in w if key(x) not in mw]


def _shared(c):
    return os.path.join(SHARED[0], c[:2], c) if c and SHARED[0] else None


def shared_get(c, dest, flat):
    """copy a part rendered under any model file name (same CSG tree, same engine) from the shared cache"""
    b = _shared(c)
    if not b or not os.path.isfile(b + ".stl") or (flat and not os.path.isfile(b + ".flat.stl")):
        return None
    try:
        w = json.load(open(b + ".json")).get("warn", [])
        for src, dst in [(b + ".stl", dest)] + ([(b + ".flat.stl", dest[:-4] + ".flat.stl")] if flat else []):
            tmp = dst + ".sh.tmp"
            shutil.copyfile(src, tmp)
            os.replace(tmp, dst)
            os.utime(src)
        return w
    except Exception:
        return None


def shared_put(c, src, flat, warn):
    b = _shared(c)
    if not b:
        return
    try:
        os.makedirs(os.path.dirname(b), exist_ok=True)
        for s, ext in [(src, ".stl")] + ([(src[:-4] + ".flat.stl", ".flat.stl")] if flat else []):
            tmp = "%s%s.%d.tmp" % (b, ext, os.getpid())
            shutil.copyfile(s, tmp)
            os.replace(tmp, b + ext)
        json.dump({"warn": warn}, open(b + ".json", "w"))
    except Exception:
        pass


def shared_prune():
    root = SHARED[0]
    if not root or not os.path.isdir(root):
        return
    fs = []
    for dp, _, names in os.walk(root):
        for n in names:
            q = os.path.join(dp, n)
            try:
                st = os.stat(q)
                fs.append((st.st_mtime, st.st_size, q))
            except OSError:
                pass
    total = sum(f[1] for f in fs)
    for _, size, q in sorted(fs):
        if total <= SHARED_MAX:
            break
        try:
            os.remove(q)
            total -= size
        except OSError:
            pass


def had_error(w):
    """the engine reported an error yet still wrote a file: a piece of the part is missing"""
    return any(x.lstrip().startswith("ERROR") for x in w or [])


def export(scad, parts, outdir, defs, model_warn=()):
    os.makedirs(outdir, exist_ok=True)
    kf = os.path.join(outdir, ".keys.json")
    keys = json.load(open(kf)) if os.path.exists(kf) else {}
    if os.path.exists(os.path.join(outdir, ".key")):
        os.remove(os.path.join(outdir, ".key"))
    eng = engine()
    dep = hash_files(deps(scad), eng + json.dumps(defs))
    native = "native" in eng or "PNG previews: /" in eng
    workers = max(1, min(8, os.cpu_count() or 2))

    def csg_key(p):
        f = os.path.join(outdir, ".%s.csg" % p["id"])
        da = defargs([("part", p["id"])] + defs)
        r = run_scad(["-o", f] + da + [scad], native=native)
        if (r.returncode or not os.path.exists(f)) and native:
            r = run_scad(["-o", f] + da + [scad])
        if r.returncode or not os.path.exists(f):
            if os.path.exists(f):
                os.remove(f)
            return None
        txt = open(f, errors="replace").read()
        os.remove(f)
        files = set()
        for name in re.findall(r"(?:import|surface)\(\s*file\s*=\s*\"([^\"]+)\"", txt):
            q = name if os.path.isabs(name) else os.path.join(os.path.dirname(os.path.abspath(scad)), name)
            if os.path.isfile(q):
                files.add(q)
        return hash_files(files, eng + "\n" + txt + json.dumps(p.get("bends") or []))

    stl = lambda p: os.path.join(outdir, p["id"] + ".stl")
    todo = []
    for p in parts:
        k = keys.get(p["id"], {})
        p["warn"] = part_warnings(k.get("warn", []), model_warn)
        if had_error(k.get("warn")):   # saved by a version that kept incomplete parts
            k = {}
            keys.pop(p["id"], None)
        if k.get("dep") == dep and os.path.exists(stl(p)):
            b = _shared(k.get("csg"))
            if b and not os.path.isfile(b + ".stl"):   # cached here before the shared cache existed: share it
                shared_put(k["csg"], stl(p), bool(p.get("bends")), k.get("warn", []))
            continue
        todo.append(p)
    with ThreadPoolExecutor(max_workers=workers) as ex:
        ck = list(ex.map(csg_key, todo))
    render = []
    for p, c in zip(todo, ck):
        k = keys.get(p["id"], {})
        if c and k.get("csg") == c and os.path.exists(stl(p)):
            k["dep"] = dep
            keys[p["id"]] = k
            b = _shared(c)
            if b and not os.path.isfile(b + ".stl"):
                shared_put(c, stl(p), bool(p.get("bends")), k.get("warn", []))
            continue
        w = shared_get(c, stl(p), bool(p.get("bends")))
        if w is not None and not had_error(w):
            SHARED_HITS[0] += 1
            p["warn"] = part_warnings(w, model_warn)
            keys[p["id"]] = {"dep": dep, "csg": c, "warn": w}
        else:
            p["_csg"] = c
            render.append(p)

    def one(p):
        f = stl(p)
        tmp = os.path.join(outdir, ".%s.tmp.stl" % p["id"])
        da = defargs([("part", p["id"])] + defs)
        r = run_scad(["-o", tmp, "--export-format", "binstl"] + da + [scad])
        w = warnings_of(r.stderr)
        if had_error(w) and not r.returncode:   # the engine drew the part but dropped a piece: now and then a one-off, so try once more
            r = run_scad(["-o", tmp, "--export-format", "binstl"] + da + [scad])
            w = warnings_of(r.stderr)
        if p.get("bends"):
            ft = tmp[:-8] + ".flat.tmp.stl"
            r2 = run_scad(["-o", ft, "--export-format", "binstl"] + da + ["-D", "flat=true", scad])
            if os.path.exists(ft):
                os.replace(ft, f[:-4] + ".flat.stl")
            w += [x for x in warnings_of(r2.stderr) if x not in w]
        if r.returncode or not os.path.exists(tmp):
            for g in (tmp, f):
                if os.path.exists(g):
                    os.remove(g)
            errs = [l for l in w if l.startswith("ERROR")] or (r.stderr.strip().splitlines() or ["failed"])[-1:]
            return p, errs[0][:200], w
        os.replace(tmp, f)
        return p, None, w

    with ThreadPoolExecutor(max_workers=workers) as ex:
        res = list(ex.map(one, render))
    for p, err, w in res:
        w = part_warnings(w, model_warn)
        p["err"], p["warn"] = err, w
        if err:
            keys.pop(p["id"], None)
        else:
            keys[p["id"]] = {"dep": dep, "csg": p.get("_csg"), "warn": w}
            if had_error(w):
                keys.pop(p["id"], None)   # incomplete: never reuse it
            else:
                shared_put(p.get("_csg"), stl(p), bool(p.get("bends")), w)
    json.dump(keys, open(kf, "w"))
    if render:
        shared_prune()
    return len(render)


def load(scad, parts, outdir, defs=(), model_warn=()):
    n = export(scad, parts, outdir, list(defs), model_warn)
    for p in parts:
        p["stl"] = os.path.join(outdir, p["id"] + ".stl")
        p.setdefault("err", None)
        p["tri"] = read_stl(p["stl"]) if os.path.exists(p["stl"]) and os.path.getsize(p["stl"]) > 84 else None
        if p["tri"] is not None and len(p["tri"]) == 0:
            p["tri"] = None
        if p["tri"] is not None:
            p["st"] = stats(p["tri"])
    return n


def report(parts, outdir, show_all, rendered):
    nf = os.path.join(outdir, ".numbers.json")
    prev = json.load(open(nf)) if os.path.exists(nf) else {}
    cur = dict(prev) if len(parts) < len(prev) else {}
    same = 0
    for p in parts:
        for w in p.get("warn") or []:
            say("%s says: %s" % (p["id"], w))
        if p.get("tri") is None:
            say("%s: EMPTY or failed (%s)" % (p["id"], p.get("err") or "no geometry"))
            FAULTS["render"] += 1
            continue
        s = p["st"]
        cur[p["id"]] = s
        kn = p.get("known", set())
        if s["open"]:
            if "open" in kn:
                say("%s: not watertight (%d open edges, known=open)" % (p["id"], s["open"]))
            else:
                FAULTS["render"] += 1
                say("%s: NOT WATERTIGHT (%d open edges) - usually a cutter face tangent to a surface; offset it" % (p["id"], s["open"]))
        elif s["nonman"]:
            if "nonmanifold" in kn:
                say("%s: non-manifold (%d edges, known=nonmanifold)" % (p["id"], s["nonman"]))
            else:
                FAULTS["render"] += 1
                say("%s: NON-MANIFOLD (%d edges shared by more than 2 faces) - solids touching along an edge; overlap or separate them" % (p["id"], s["nonman"]))
        o = prev.get(p["id"])
        if not p["hw"]:
            s["pieces"] = o["pieces"] if o and o.get("hash") == s["hash"] and "pieces" in o else piece_count(p)
            piece_note(p, s["pieces"], o.get("pieces") if o else None)
        size = " x ".join("%.1f" % (s["hi"][k] - s["lo"][k]) for k in range(3))
        sz = o and o["lo"] == s["lo"] and o["hi"] == s["hi"] and abs(o["vol"] - s["vol"]) < 0.5
        if o and not show_all and o.get("hash") == s["hash"]:
            same += 1
            continue
        d = " (new)" if not o else (" (unchanged)" if o.get("hash") == s["hash"] else " (same size, shape changed)" if sz else " (dvol %+.0f)" % (s["vol"] - o["vol"]))
        say("%s: %s | vol %.0f%s | x[%.1f,%.1f] y[%.1f,%.1f] z[%.1f,%.1f]" % (p["id"], size, s["vol"], d, s["lo"][0], s["hi"][0], s["lo"][1], s["hi"][1], s["lo"][2], s["hi"][2]))
    if same:
        say("unchanged: %d parts (identical geometry)" % same)
    if PIECES_SAME:
        say("PIECES, unchanged since the last run: %s - tag each pieces=N if that is right" % ", ".join("%s %d" % x for x in PIECES_SAME[:12])
            + (" ... %d more" % (len(PIECES_SAME) - 12) if len(PIECES_SAME) > 12 else ""))
        del PIECES_SAME[:]
    sh = " (%d from the shared cache)" % SHARED_HITS[0] if SHARED_HITS[0] else ""
    SHARED_HITS[0] = 0
    say("parts: %d rendered, %d from cache%s | engine: %s" % (rendered, len(parts) - rendered, sh, engine().split(";")[0]))
    json.dump(cur, open(nf, "w"))


def piece_count(p):
    """separate solids in a part (touching solids count as one)"""
    man = manifold(p)
    if man is not None:
        return max(1, len(man.decompose()))
    return max(1, len(components(p["tri"])))


def piece_note(p, n, was):
    want = p.get("pieces")
    if want is not None and n != want:
        FAULTS["found"] += 1
        say("%s: PIECES %d separate pieces, but pieces=%d says %d%s - a cut may have gone right through it, or two bodies no longer meet" % (
            p["id"], n, want, want, " (was %d)" % was if was and was != n else ""))
    elif want is None and n > 1:
        if "pieces" in p.get("known", set()):
            return
        FAULTS["found"] += 1
        if BRIEF[0] and was == n:
            PIECES_SAME.append((p["id"], n))
            return
        say("%s: PIECES %d separate pieces%s - check no cut has gone right through it; if it really is several pieces, tag it pieces=%d" % (
            p["id"], n, " (was %d)" % was if was and was != n else "", n))
    elif was and was != n:
        say("%s: now %d piece%s (was %d)" % (p["id"], n, "" if n == 1 else "s", was))


def fmt(v):
    if isinstance(v, (int, float)):
        return "%g" % round(v, 3)
    if isinstance(v, list):
        return "[" + ",".join(fmt(x) for x in v) + "]"
    return str(v)


def dims_report(rows, outdir):
    if not rows:
        return
    nf = os.path.join(outdir, ".report.json")
    prev = json.load(open(nf)) if os.path.exists(nf) else {}
    out, cur = [], {}
    for r in rows:
        if not isinstance(r, list) or len(r) < 2:
            continue
        name, v = str(r[0]), r[1]
        if v is None:
            out.append("%s undef (is it defined below the report table? put tables after the values they use)" % name)
            continue
        cur[name] = v
        o = prev.get(name)
        ch = ""
        if o is not None and o != v:
            ch = " (%+g)" % round(v - o, 3) if isinstance(v, (int, float)) and isinstance(o, (int, float)) else " (was %s)" % fmt(o)
        out.append("%s %s%s" % (name, fmt(v), ch))
    say("report: " + " | ".join(out))
    json.dump(cur, open(nf, "w"))


# ------------------------------------------------------------ clash ----------
def regions(I):
    out = []
    for r in I.decompose():
        v = r.volume()
        if v < 0.01:
            continue
        bb = r.bounding_box()
        ext = [bb[3] - bb[0], bb[4] - bb[1], bb[5] - bb[2]]
        a = r.surface_area()
        ts = 2 * v / a if a else 0
        t = ts if ts < 0.25 * min(ext) else min(ext)
        out.append({"vol": v, "bb": bb, "depth": t})
    return sorted(out, key=lambda x: -x["vol"])


def where(bb):
    return "x[%.1f,%.1f] y[%.1f,%.1f] z[%.1f,%.1f]" % (bb[0], bb[3], bb[1], bb[4], bb[2], bb[5])


def bbox_far(A, B, pad):
    a, b = A.bounding_box(), B.bounding_box()
    return any(a[k] > b[k + 3] + pad or b[k] > a[k + 3] + pad for k in range(3))


def overlap_lines(na, nb, I):
    vol = I.volume()
    rs = regions(I)
    if len(rs) <= 1:
        r = rs[0] if rs else {"depth": 0, "bb": I.bounding_box()}
        return ["OVERLAP %s x %s: %.1f mm3, depth ~%.2f mm at %s" % (na, nb, vol, r["depth"], where(r["bb"]))]
    dp = max(rs, key=lambda r: r["depth"])
    out = ["OVERLAP %s x %s: %.1f mm3 in %d places, deepest ~%.2f mm at %s" % (na, nb, vol, len(rs), dp["depth"], where(dp["bb"]))]
    for i, r in enumerate(rs[:6]):
        out.append("   %d: %.1f mm3, depth ~%.2f mm at %s" % (i + 1, r["vol"], r["depth"], where(r["bb"])))
    if len(rs) > 6:
        out.append("   ... %d more" % (len(rs) - 6))
    return out


def clash(parts, clear):
    if m3() is None:
        say("clash: could not install manifold3d (pip install manifold3d), skipped")
        return
    ms = []
    for p in parts:
        if p.get("tri") is None:
            continue
        if manifold(p) is None:
            say("clash: %s is not a closed solid, skipped" % p["id"])
            continue
        ms.append(p)
    pad = max(clear, 0) + 0.01
    hits = near = touch = pairs = flexed = 0
    for a, b in itertools.combinations(ms, 2):
        A, B = a["man"], b["man"]
        if bbox_far(A, B, pad):
            continue
        if flex_pair(a, b):
            flexed += 1
            continue
        pairs += 1
        I = A ^ B
        if I.volume() > 0.05:
            hits += 1
            FAULTS["found"] += 1
            for l in overlap_lines(a["id"], b["id"], I):
                say(l)
            continue
        g = A.min_gap(B, pad)
        if g < 1e-4:
            touch += 1
        elif clear > 0 and g < clear:
            near += 1
            say("gap %s ~ %s: %.2f mm" % (a["id"], b["id"], g))
    say("clash: %d overlapping, %d under %.2g mm, %d touching, %d pairs tested%s" % (hits, near, max(clear, 0), touch, pairs,
        ", %d flex contacts allowed" % flexed if flexed else ""))


def flex_pair(a, b):
    """contact between a and b is allowed because one of them flexes into the other"""
    return any(x["flex_with"] & {y["id"], y["group"]} for x, y in ((a, b), (b, a)))


def members(parts, name, group=False):
    """checks: a part id wins over a group of the same name; travel: the whole group"""
    ok = [p for p in parts if manifold(p) is not None]
    ids = [p for p in ok if p["id"] == name]
    grp = [p for p in ok if p["group"] == name]
    return (grp or ids) if group else (ids or grp)


def union(ms):
    out = ms[0]
    for m in ms[1:]:
        out = out + m
    return out


def gap_metric(A, B, want):
    """signed distance: >0 clearance, <0 penetration depth (deepest overlap region)"""
    I = A ^ B
    if I.volume() > 0.05:
        rs = regions(I)
        return -(max(r["depth"] for r in rs) if rs else 0.0)
    search = max(2.0, abs(want) * 2 + 1)
    return A.min_gap(B, search)


OPS = (">=", ">", "<=", "<", "==", "touch", "clear", "overlap")


def check_rows(rows):
    out, bad = [], []
    for r in rows or []:
        if isinstance(r, list) and len(r) >= 4 and r[3] is None and r[2] in OPS[:5]:
            say("CHECK ? %s ~ %s: value is undef - define it above the checks table" % (r[0], r[1]))
            FAULTS["found"] += 1
            continue
        if not isinstance(r, list) or len(r) < 3 or r[2] not in OPS or (r[2] in OPS[:5] and (len(r) < 4 or not isinstance(r[3], (int, float)))):
            bad.append(r)
            continue
        c = {"a": r[0], "b": r[1], "op": r[2], "val": r[3] if len(r) > 3 and isinstance(r[3], (int, float)) else 0.0,
             "tol": 0.05 if r[2] == "==" else 0.01, "travel": "travel" in r[3:]}
        if len(r) > 4 and isinstance(r[4], (int, float)):
            c["tol"] = r[4]
        out.append(c)
    return out, bad


def check_ok(c, g):
    op, v, t = c["op"], c["val"], c["tol"]
    return {">=": g >= v - t, ">": g > v - t, "<=": g <= v + t, "<": g < v + t, "==": abs(g - v) <= t,
            "touch": abs(g) <= max(t, 1e-3), "clear": g > 1e-4, "overlap": g < 0}.get(op, False)


def run_checks(parts, rows, poses=None, subset=None):
    cs, malformed = check_rows(rows)
    for r in malformed:
        say("CHECK ? malformed row %s - use [a, b, op, value(, tolerance)(, \"travel\")], op one of %s" % (json.dumps(r), " ".join(OPS)))
        FAULTS["found"] += 1
    skipped = 0
    if subset is not None:
        keep = []
        for c in cs:
            if members(parts, c["a"]) and members(parts, c["b"]):
                keep.append(c)
            else:
                skipped += 1
        cs = keep
    if not cs:
        if skipped:
            say("checks: %d skipped (parts outside --only)" % skipped)
        return
    if m3() is None:
        say("checks: manifold3d unavailable, skipped")
        return
    good = bad = 0
    for c in cs:
        A, B = members(parts, c["a"]), members(parts, c["b"])
        if not A or not B:
            say("CHECK ? %s %s %s: part or group not found" % (c["a"], c["op"], c["b"]))
            bad += 1
            continue
        g = gap_metric(union([p["man"] for p in A]), union([p["man"] for p in B]), c["val"])
        worst, at = g, "rest"
        if c["travel"] and poses:
            for grp, (gname, plist) in poses.items():
                ga = {p["id"] for p in movers(parts, gname)}
                mv_a, mv_b = any(p["id"] in ga for p in A), any(p["id"] in ga for p in B)
                if not (mv_a or mv_b) or (mv_a and mv_b):
                    continue
                for name, tf in plist:
                    ma = union([tf(p["man"]) if p["id"] in ga else p["man"] for p in A])
                    mb = union([tf(p["man"]) if p["id"] in ga else p["man"] for p in B])
                    gg = gap_metric(ma, mb, c["val"])
                    if not check_ok(c, gg) or (c["op"] in (">=", ">", "clear") and gg < worst) or (c["op"] in ("<=", "<") and gg > worst):
                        worst, at = gg, grp + " " + name
                        if not check_ok(c, gg):
                            break
        ok = check_ok(c, worst)
        good += ok
        bad += not ok
        if not ok:
            val = "overlap, depth %.2f mm" % -worst if worst < 0 else "%.3f mm" % worst
            say("CHECK FAIL %s ~ %s %s %s: %s%s" % (c["a"], c["b"], c["op"], fmt(c["val"]) if c["op"] not in ("touch", "clear", "overlap") else "", val,
                                                   "" if at == "rest" else " at " + at))
    FAULTS["found"] += bad
    say("checks: %d pass, %d FAIL%s" % (good, bad, ", %d skipped (parts outside --only)" % skipped if skipped else ""))


# ------------------------------------------------------------ travel ---------
def span(v):
    """a travel value: 5 = -5..+5; [lo, hi] = an uneven range measured from the modelled position"""
    if isinstance(v, (list, tuple)):
        lo, hi = float(min(v)), float(max(v))
        return (min(lo, 0.0), max(hi, 0.0))
    return (-abs(v), abs(v))


def movers(parts, g):
    """the parts that move with group g: its own, and every group that rides on it"""
    got, todo, seen = {}, [g], set()
    while todo:
        x = todo.pop()
        if x in seen:
            continue
        seen.add(x)
        own = [p for p in parts if manifold(p) is not None and p["move"] == x] or [p for p in parts if manifold(p) is not None and p["id"] == x]
        for p in own:
            got[p["id"]] = p
        todo += [c for c, par in TREE.items() if par == x]
    return [p for p in parts if p["id"] in got]


def pose_list(d, r):
    d, r = [span(v) for v in d], [span(v) for v in r]
    ax = [k for k in range(3) if d[k] != (0, 0)]
    rx = [k for k in range(3) if r[k] != (0, 0)]
    poses = []

    def name(t, rr):
        s = ["%s%+g" % ("xyz"[k], t[k]) for k in range(3) if t[k]] + ["r%s%+g" % ("xyz"[k], rr[k]) for k in range(3) if rr[k]]
        return " ".join(s)

    trans = []
    for k in ax:
        for s in (1, 0):
            t = [0, 0, 0]
            t[k] = d[k][s]
            if t[k]:
                trans.append(t)
    if len(ax) >= 2:
        for signs in itertools.product((1, 0), repeat=len(ax)):
            t = [0, 0, 0]
            for k, s in zip(ax, signs):
                t[k] = d[k][s]
            trans.append(t)
    rots = []
    for k in rx:
        for s in (1, 0):
            q = [0, 0, 0]
            q[k] = r[k][s]
            if q[k]:
                rots.append(q)
    for t in trans:
        poses.append((t, [0, 0, 0]))
    for q in rots:
        poses.append(([0, 0, 0], q))
        for t in trans:
            poses.append((t, q))
    seen, out = set(), []
    for t, q in poses:
        n = name(t, q)
        if n and n not in seen:
            seen.add(n)
            out.append((n, t, q))
    return out


def travel_poses(parts, rows, only):
    res, seen = {}, {}
    if rows:
        names = {}
        for r in rows:   # a row may name its parent by group or by the parent row's name=
            if isinstance(r, list) and r:
                for x in r[1:]:
                    if isinstance(x, str) and x.startswith("name="):
                        names[x[5:]] = r[0]
        TREE.clear()
        for r in rows:
            on = [x[3:] for x in r[1:] if isinstance(x, str) and x.startswith("on=")] if isinstance(r, list) and r else []
            if on:
                TREE[r[0]] = on[0] if any(isinstance(q, list) and q and q[0] == on[0] for q in rows) else names.get(on[0], on[0])
        for g in list(TREE):
            x, n = g, 0
            while x in TREE and n < 50:
                x, n = TREE[x], n + 1
            if n >= 50:
                sys.exit("asm.py: the travel table's on= rows go round in a circle (%s)" % g)
    for r in rows or []:
        if not isinstance(r, list) or not r:
            continue
        g = r[0]
        at = next((float(x[3:]) for x in r[1:] if isinstance(x, str) and re.fullmatch(r"at=-?[\d.]+", x)), 0.0)   # what the machine calls the modelled position
        push = [x[5:].split(":") for x in r[1:] if isinstance(x, str) and x.startswith("push=")]   # push=head2[:189] shoves that group along instead of hitting it
        skip = {x[0].strip() for x in push} | {y.strip() for x in r[1:] if isinstance(x, str) and x.startswith("ignore=") for y in x[7:].split(",") if y.strip()}
        names = [x[5:] for x in r[1:] if isinstance(x, str) and x.startswith("name=")]
        seen[g] = seen.get(g, 0) + 1
        label = names[0] if names else (g if seen[g] == 1 else "%s#%d" % (g, seen[g]))
        r = [x for x in r if not (isinstance(x, str) and re.match(r"(name|on|ignore|push|at)=", x))]
        if only and g not in only and label not in only:
            continue
        if any(x is None for x in r[1:2]) or (len(r) > 1 and isinstance(r[1], list) and (None in r[1] or any(isinstance(v, list) and (None in v or len(v) != 2) for v in r[1]))):
            say("travel %s: a value is undef, or a range is not [lo, hi] - define it above the travel table" % g)
            continue
        d = r[1] if len(r) > 1 else 0
        d = [d] * 3 if isinstance(d, (int, float)) else list(d) + [0] * (3 - len(d))
        q = r[2] if len(r) > 2 and r[2] is not None else [0, 0, 0]
        q = [q] * 3 if isinstance(q, (int, float)) else list(q) + [0] * (3 - len(q))
        ms = movers(parts, g)
        if not ms:
            say("travel %s: no parts with that id or group" % g)
            continue
        if len(r) > 3 and isinstance(r[3], list):
            piv = r[3]
        else:
            bb = union([p["man"] for p in ms]).bounding_box()
            piv = [(bb[k] + bb[k + 3]) / 2 for k in range(3)]
        plist = []
        META[label] = {"d": d, "q": q, "piv": piv, "g": g, "skip": skip, "push": push, "at": at}
        for n, t, rr in pose_list(d, q):
            def tf(m, t=t, rr=rr, piv=piv):
                return m.translate([-piv[0], -piv[1], -piv[2]]).rotate(rr).translate([piv[0] + t[0], piv[1] + t[1], piv[2] + t[2]])
            plist.append((n, tf))
        res[label] = (g, plist)
    return res


def travel(parts, poses, clear):
    for label, (g, plist) in poses.items():
        mv = movers(parts, g)
        mv = [p for p in mv if not p["flex_all"]]   # hoses and belts ride along in the viewer, but bend: not tested
        ids = {p["id"] for p in mv}
        skip = (META.get(label) or {}).get("skip") or set()   # ignore=: groups the controller keeps apart (two heads on one rail)
        away = {p["id"] for s in skip for p in movers(parts, s)}
        others = [p for p in parts if p["id"] not in ids and p["id"] not in away and manifold(p) is not None and not p["flex_all"] and p["id"] not in IGNORE]
        mv = [p for p in mv if not p["flex_all"] and p["id"] not in IGNORE]
        skipped = sorted({p["id"] for p in parts if p["flex_all"] or p["id"] in IGNORE})
        hit, bad_poses, best = {}, set(), (1e9, "", "")
        for name, tf in plist:
            for p in mv:
                A = tf(p["man"])
                for o in others:
                    B = o["man"]
                    if bbox_far(A, B, max(clear, 1.0)) or flex_pair(p, o):
                        continue
                    I = A ^ B
                    if I.volume() > 0.05:
                        rs = regions(I)
                        dp = max(r["depth"] for r in rs) if rs else 0.0
                        bad_poses.add(name)
                        h = hit.setdefault((p["id"], o["id"]), {"n": 0, "worst": None})
                        h["n"] += 1
                        if h["worst"] is None or dp > h["worst"][0]:
                            h["worst"] = (dp, name, I.volume(), rs[0]["bb"] if rs else I.bounding_box())
                        continue
                    gp = A.min_gap(B, max(clear, 1.0))
                    if gp < best[0]:
                        best = (gp, "%s ~ %s" % (p["id"], o["id"]), name)
        fl = sorted({"%s~%s" % (p["id"], w) for p in parts for w in p["flex_with"]})
        say("travel %s: %d poses, %d with overlap%s%s" % (label, len(plist), len(bad_poses), " (ignoring %s)" % ", ".join(skipped) if skipped else "",
                                                        " (flex contacts allowed: %s)" % ", ".join(fl) if fl else ""))
        FAULTS["found"] += len(hit)
        for (a, b), h in sorted(hit.items(), key=lambda kv: -kv[1]["worst"][0]):
            dp, name, vol, bb = h["worst"]
            say("   OVERLAP %s x %s at %d/%d poses; worst depth ~%.2f mm (%.1f mm3) at %s, %s" % (a, b, h["n"], len(plist), dp, vol, name, where(bb)))
        if best[1]:
            say("   closest without overlap: %.2f mm (%s) at %s" % best)
        elif not hit:
            say("   nothing within %.1f mm at any pose" % max(clear, 1.0))
        if label in META:
            sweep(label, parts, mv, others, META[label], {k for k in hit})
            stops(label, mv, others, META[label])


def pushes(parts):
    """push= rows as {a, b, k, sg, close}: group a, moving sg along axis k, meets b after closing up by `close` mm"""
    out = []
    for m in META.values():
        for x in m.get("push", []):
            b = x[0].strip()
            k = next((k for k in range(3) if span(m["d"][k]) != (0, 0)), None)
            A, B = [p for p in movers(parts, m["g"]) if not p["flex_all"]], [p for p in movers(parts, b) if not p["flex_all"]]
            if k is None or not A or not B or any(o["b"] == m["g"] and o["a"] == b for o in out):
                continue
            ca, cb = [union([p["man"] for p in q]).bounding_box() for q in (A, B)]
            sg = 1 if ca[k] + ca[k + 3] < cb[k] + cb[k + 3] else -1
            if len(x) > 1:
                close = float(x[1])
            else:   # not given: slide the solids together until they touch
                close, L = None, max(ca[k + 3], cb[k + 3]) - min(ca[k], cb[k])
                for p in A:
                    for o in B:
                        if not in_path(p["man"], o["man"], k, sg * L) or (shadow(p["man"], k) ^ shadow(o["man"], k)).area() < 0.01:
                            continue
                        x0 = 0.0
                        while x0 < (L if close is None else close):
                            t = [0, 0, 0]
                            t[k] = sg * x0
                            gg = p["man"].translate(t).min_gap(o["man"], L)
                            if gg < 0.02:
                                close = x0
                                break
                            x0 += max(gg * 0.98, 0.05)
                if close is None:
                    continue
            say("   push: %s shoves %s along after closing up by %.1f mm" % (m["g"], b, close))
            out.append({"a": m["g"], "b": b, "k": k, "sg": sg, "close": close})
    return out


def links_of(scad):
    """<model>_links.json (or <project>_links.json) beside the model: chains and hoses that follow the axes. See SKILL.md"""
    base = os.path.splitext(os.path.abspath(scad))[0]
    for fn in (base + "_links.json", re.sub(r"_v\d+\w*$", "", base) + "_links.json"):
        if os.path.isfile(fn) and not os.path.islink(fn):
            return json.load(open(fn))
    return None


def tf_at(meta, kind, k, v):
    """the move of one travel row at value v on one axis"""
    piv = meta["piv"]
    if kind == "t":
        t = [0, 0, 0]
        t[k] = v
        return lambda m: m.translate(t)
    r = [0, 0, 0]
    r[k] = v
    return lambda m: m.translate([-piv[0], -piv[1], -piv[2]]).rotate(r).translate(piv)


def contexts(g):
    """where the things that carry g can be: at rest, and each of them at each end of each of its axes.
    [(text, [(carrier group, move), ...])]"""
    chain, x = [], g
    while x in TREE:
        x = TREE[x]
        chain.append(x)
    out = [("", [])]
    for c in chain:
        for lb, m in META.items():
            if m["g"] != c:
                continue
            for kind, lims in (("t", m["d"]), ("r", m["q"])):
                for k in range(3):
                    for v in span(lims[k]):
                        if v:
                            out.append((" with %s at %s%s%+g" % (lb, "r" if kind == "r" else "", "xyz"[k], v), [(c, tf_at(m, kind, k, v))]))
    return out


SWEEP_STEP = 0.4


def in_path(A, B, k, v):
    """can A, slid by v along axis k, reach B at all (bounding boxes)"""
    a, b = A.bounding_box(), B.bounding_box()
    return not any(b[q] > a[q + 3] + (v if q == k and v > 0 else 0) + 0.01 or a[q] + (v if q == k and v < 0 else 0) > b[q + 3] + 0.01 for q in range(3))


def box_gap(A, B, k):
    a, b = A.bounding_box(), B.bounding_box()
    return max(0.0, a[k] - b[k + 3], b[k] - a[k + 3])


def box_dist(A, B):
    a, b = A.bounding_box(), B.bounding_box()
    return math.sqrt(sum(max(0.0, a[q] - b[q + 3], b[q] - a[q + 3]) ** 2 for q in range(3)))


def shadow(m, k):
    """outline of a solid seen along axis k: two solids sliding along k can only ever meet if their outlines overlap"""
    return m.rotate([[0, -90, 0], [90, 0, 0], [0, 0, 0]][k]).project()


def sweep(label, parts, mv, others, meta, ends):
    """everything the group meets on the WAY to each end, not only at the ends: a screw tip half way along blocks the move
    but overlaps nothing at either end. Also with whatever carries the group at its own ends."""
    found, tested, rest_hit = {}, 0, set()
    shade = {}
    for ctx, moves in contexts(meta["g"]):
        fixed = []
        for o in others:   # what rides on the same carrier keeps its place relative to the group
            rel = [tf for c, tf in moves if o["id"] not in {p["id"] for p in movers(parts, c)}]
            if ctx and not rel:
                continue
            fixed.append((o, rel))
        for kind, lims in (("t", meta["d"]), ("r", meta["q"])):
            for k in range(3):
                for lim in span(lims[k]):
                    if not lim:
                        continue
                    sg, L = (1 if lim > 0 else -1), abs(lim)
                    for p in mv:
                        P0 = p["man"]
                        for o, rel in fixed:
                            if flex_pair(p, o) or (p["id"], o["id"]) in rest_hit:
                                continue
                            M0 = P0
                            for tf in rel:
                                M0 = tf(M0)
                            B = o["man"]
                            if kind == "t":
                                if not in_path(M0, B, k, lim):
                                    continue
                                reach = 1.0
                                if (p["id"], k, ctx) not in shade:
                                    shade[(p["id"], k, ctx)] = shadow(M0, k)
                                if (o["id"], k) not in shade:
                                    shade[(o["id"], k)] = shadow(B, k)
                                if (shade[(p["id"], k, ctx)] ^ shade[(o["id"], k)]).area() < 0.01:
                                    continue
                            else:
                                bb, piv = P0.bounding_box(), meta["piv"]
                                rmax = max(math.dist(piv, (bb[i], bb[j], bb[n])) for i in (0, 3) for j in (1, 4) for n in (2, 5)) or 1.0
                                reach = math.radians(1.0) * rmax   # mm per degree at the farthest corner
                            tested += 1
                            least = max(min(SWEEP_STEP, L * reach / 25), L * reach / 1500) / reach
                            s, start, last, worst, runs = 0.0, None, 0.0, (0.0, None, 0.0), []
                            while True:
                                A = tf_at(meta, kind, k, sg * s)(P0)
                                for tf in rel:
                                    A = tf(A)
                                vol, g = 0.0, 0.0
                                if not bbox_far(A, B, 0.0):
                                    I = A ^ B
                                    vol = I.volume()
                                if vol > 0.05:
                                    if s == 0.0:   # they overlap where they stand: --clash reports that
                                        rest_hit.add((p["id"], o["id"]))
                                        break
                                    if start is None:   # close in on where it first touches
                                        lo_, hi_ = max(0.0, s - least), s
                                        for _ in range(4):
                                            mid = (lo_ + hi_) / 2
                                            A = tf_at(meta, kind, k, sg * mid)(P0)
                                            for tf in rel:
                                                A = tf(A)
                                            lo_, hi_ = (lo_, mid) if (A ^ B).volume() > 0.05 else (mid, hi_)
                                        start = hi_
                                    last = s
                                    if vol > worst[0]:
                                        worst = (vol, I.bounding_box(), s)
                                    s += least
                                else:
                                    if start is not None:   # through it: keep going, there may be another
                                        runs.append((start, last, worst))
                                        start, worst = None, (0.0, None, 0.0)
                                    g = box_dist(A, B) if bbox_far(A, B, 5.0) else A.min_gap(B, 5.0)
                                    s += max(g * 0.98 / reach, least)
                                if s > L:
                                    if s - L < least * 0.999 and last < L and L > 0:
                                        s = L
                                        A = tf_at(meta, kind, k, sg * s)(P0)
                                        for tf in rel:
                                            A = tf(A)
                                        I = A ^ B
                                        if I.volume() > 0.05:
                                            start = s if start is None else start
                                            last = s
                                            if I.volume() > worst[0]:
                                                worst = (I.volume(), I.bounding_box(), s)
                                    break
                            if start is not None:
                                runs.append((start, last, worst))
                            if runs and (p["id"], o["id"], kind, k, sg) not in found:
                                found[(p["id"], o["id"], kind, k, sg)] = (runs, L, ctx)
    new = 0
    for (a, b, kind, k, sg), (runs, L, ctx) in sorted(found.items(), key=lambda kv: kv[1][0][0][0]):
        u = " mm" if kind == "t" else "°"
        st, en, w = runs[0]
        thru = en < L - 1e-6
        if (a, b) not in ends:
            new += 1
        say("   BLOCKED %s%s%s: %s hits %s from %.1f to %.1f%s of %g%s%s (%.1f mm3 at %s)%s" % (
            "+" if sg > 0 else "-", "r" if kind == "r" else "", "xyz"[k], a, b, st, en, u, L, u, ctx, w[0], where(w[1]),
            (" - in the way, clear again past it" if thru else "") + (", then again from " + ", ".join("%.1f to %.1f" % (x[0], x[1]) for x in runs[1:4]) if len(runs) > 1 else "")))
    FAULTS["found"] += new
    say("   sweep: %s" % ("%d obstacle%s on the way" % (len(found), "" if len(found) == 1 else "s") if found else "clear all the way in every direction")
        + " (%d pair%s followed)" % (tested, "" if tested == 1 else "s"))


def stops(label, mv, others, meta, tol=0.01):
    """for each direction of a travel row: how far the group moves before it first touches something, and what"""
    if not mv or not others:
        return
    d, q, piv = meta["d"], meta["q"], meta["piv"]
    bb = union([p["man"] for p in mv]).bounding_box()
    rmax = max(math.dist(piv, (bb[i], bb[j], bb[k])) for i in (0, 3) for j in (1, 4) for k in (2, 5)) or 1.0
    out, notes, none, shade = [], [], {}, {}
    for kind, lims in (("t", d), ("r", q)):
        for k in range(3):
            if span(lims[k]) == (0, 0):
                continue
            for sg in (1, -1):
                lim = abs(span(lims[k])[1 if sg > 0 else 0])
                if not lim:
                    continue
                smax = lim * 1.5 + (0.5 if kind == "t" else 1.0)

                def place(m, s, k=k, sg=sg, kind=kind):
                    if kind == "t":
                        v = [0, 0, 0]
                        v[k] = sg * s
                        return m.translate(v)
                    r = [0, 0, 0]
                    r[k] = sg * s
                    return m.translate([-piv[0], -piv[1], -piv[2]]).rotate(r).translate(piv)
                near = [(p, o) for p in mv for o in others if not flex_pair(p, o)]
                if kind == "t":   # only what lies in the path, and whose outline along the axis overlaps, can ever be met
                    near = [(p, o) for p, o in near if in_path(p["man"], o["man"], k, sg * smax)]
                    for p, o in near:
                        for x in (p, o):
                            if (x["id"], k) not in shade:
                                shade[(x["id"], k)] = shadow(x["man"], k)
                    near = [(p, o) for p, o in near if (shade[(p["id"], k)] ^ shade[(o["id"], k)]).area() > 1e-3]
                # each pair is followed on its own, and only as far as the nearest contact found so far
                s, hitp = smax + 1, None
                near.sort(key=lambda po: box_gap(po[0]["man"], po[1]["man"], k) if kind == "t" else 0)
                for p, o in near:
                    B, x, steps = o["man"], 0.0, 0
                    while x < s and x <= smax and steps < 3000:
                        steps += 1
                        A = place(p["man"], x)
                        rem = min(s, smax) - x
                        rem = (rem if kind == "t" else math.radians(rem) * rmax) + tol
                        look = min(rem + tol, 5.0)   # searching far round a detailed part is slow: look near, step on
                        g = rem + 1 if bbox_far(A, B, rem) else max(box_dist(A, B), look) if bbox_far(A, B, look) else A.min_gap(B, look)
                        if g > rem:
                            break
                        if g > tol:
                            x += max(g * 0.95 if kind == "t" else math.degrees(g * 0.95 / rmax), 0.002)
                            continue
                        probe = 0.05 if kind == "t" else math.degrees(0.05 / rmax)
                        if (place(p["man"], x + probe) ^ B).volume() > 1e-4:
                            s, hitp = x, (p["id"], o["id"])
                            break
                        x += probe
                ax = ("%s%s" % ("+" if sg > 0 else "-", "xyz"[k])) if kind == "t" else ("%sr%s" % ("+" if sg > 0 else "-", "xyz"[k]))
                unit = " mm" if kind == "t" else "°"
                if hitp is None:
                    out.append("%s none" % ax)
                    none.setdefault((unit, smax, lim), []).append(ax)
                    continue
                out.append("%s %.2f%s %s~%s" % (ax, s, unit, hitp[0], hitp[1]))
                if s > lim + max(0.05, 0.03 * lim):
                    notes.append("   stop %s is %.2f%s past the travel (%g%s): %s~%s stops it at %.2f%s - the travel table may be short, or the stop is too far" % (
                        ax, s - lim, unit, lim, unit, hitp[0], hitp[1], s, unit))
    say("   stops: " + ", ".join(out))
    for (unit, smax, lim), axs in none.items():
        say("   NO STOP %s: nothing stops %s within %.3g%s (travel %g%s) - only springs or a hand limit it there" % (" ".join(axs), label, smax, unit, lim, unit))
    for n in notes:
        say(n)


# ------------------------------------------------------------ walls ----------
def walls(parts, thr, samples=20000):
    if m3() is None:
        say("walls: manifold3d unavailable, skipped")
        return
    for p in parts:
        if p["hw"] or manifold(p) is None:
            continue
        man = p["man"]
        mesh = man.to_mesh()
        v = np.asarray(mesh.vert_properties)[:, :3].astype(np.float64)
        f = np.asarray(mesh.tri_verts)
        t = v[f]
        n = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
        ar = np.linalg.norm(n, axis=1) / 2
        ok = ar > 1e-9
        t, n, ar = t[ok], n[ok] / (2 * ar[ok, None]), ar[ok]
        rng = np.random.default_rng(1)
        k = min(samples, len(t) * 4)
        idx = rng.choice(len(t), size=k, p=ar / ar.sum())
        b = rng.dirichlet([1, 1, 1], size=k)
        pts = np.einsum("ij,ijk->ik", b, t[idx])
        nn = n[idx]
        cap = max(thr * 4, 6.0)
        th = np.full(k, np.inf)
        for i in range(k):
            o = pts[i] - nn[i] * 1e-4
            hits = man.ray_cast(o.tolist(), (o - nn[i] * cap).tolist())
            for h in hits:
                dd = h.distance * cap
                if dd > 1e-3:
                    th[i] = dd
                    break
        thin = np.where(th < thr)[0]
        if not len(thin):
            fin = th[np.isfinite(th)]
            say("walls %s: nothing under %.2g mm%s" % (p["id"], thr, " (thinnest %.2f mm)" % fin.min() if len(fin) else " (every wall over %.1f mm)" % cap))
            continue
        per = ar.sum() / k
        sp = need("scipy")
        from scipy.spatial import cKDTree
        par = np.arange(len(thin))

        def find(x):
            while par[x] != x:
                par[x] = par[par[x]]
                x = par[x]
            return x
        for i, j in cKDTree(pts[thin]).query_pairs(max(1.5, thr * 1.5)):
            par[find(i)] = find(j)
        roots = np.array([find(i) for i in range(len(thin))])
        regs = []
        for r in np.unique(roots):
            sel = thin[roots == r]
            tv = th[sel]
            lo3, hi3 = pts[sel].min(0), pts[sel].max(0)
            p10, med, p90 = np.percentile(tv, [10, 50, 90])
            kind = "tapering edge" if (p90 - p10) > 0.4 * thr or tv.min() < 0.25 * med else "even wall"
            regs.append((len(sel) * per, tv.min(), med, kind, (lo3 + hi3) / 2, hi3 - lo3))
        regs.sort(key=lambda x: -x[0])
        say("walls %s: %.1f%% of surface under %.2g mm, in %d region%s" % (p["id"], len(thin) / k * 100, thr, len(regs), "" if len(regs) == 1 else "s"))
        for a_, mn, md, kind, c3, e3 in regs[:5]:
            say("   %s: %.0f mm2, %.2f-%.2f mm (median %.2f) around x%.1f y%.1f z%.1f, spans %.1f x %.1f x %.1f" % (
                kind, a_, mn, min(md * 2, thr), md, c3[0], c3[1], c3[2], e3[0], e3[1], e3[2]))
        if len(regs) > 5:
            say("   ... %d smaller regions" % (len(regs) - 5))


# ------------------------------------------------------------ print ----------
def rot_matrix(spec):
    R = np.eye(3)
    for tok in re.findall(r"([xyz])\s*(-?[0-9.]+)", spec or ""):
        a = math.radians(float(tok[1]))
        c, s = math.cos(a), math.sin(a)
        M = {"x": [[1, 0, 0], [0, c, -s], [0, s, c]], "y": [[c, 0, s], [0, 1, 0], [-s, 0, c]], "z": [[c, -s, 0], [s, c, 0], [0, 0, 1]]}[tok[0]]
        R = np.array(M) @ R
    return R


def overhang(tri, angle=45.0):
    n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    ar = np.linalg.norm(n, axis=1) / 2
    ok = ar > 1e-9
    nz = np.zeros(len(tri))
    nz[ok] = n[ok, 2] / (2 * ar[ok])
    z0 = tri[:, :, 2].min()
    bed = np.all(tri[:, :, 2] < z0 + 0.05, axis=1)
    over = (nz < -math.cos(math.radians(angle))) & ~bed
    flat = (nz < -0.985) & ~bed
    span, fz = 0.0, 0.0
    if flat.any():
        sub = tri[flat]
        v, f = weld(sub, 3)
        par = np.arange(len(v))

        def find(x):
            while par[x] != x:
                par[x] = par[par[x]]
                x = par[x]
            return x
        for a, b, c in f:
            ra = find(a)
            par[find(b)] = ra
            par[find(c)] = ra
        root = np.array([find(x) for x in f[:, 0]])
        far = ar[flat]
        best = None
        for r in np.unique(root):
            sel = root == r
            area = far[sel].sum()
            if best is None or area > best[0]:
                pts = sub[sel].reshape(-1, 3)
                e = pts.max(0) - pts.min(0)
                best = (area, min(e[0], e[1]), float(pts[:, 2].mean()))
        span, fz = best[1], best[2]
    return float(ar[over].sum()), span, fz


def overhang_regions(tri, angle=45.0, min_area=1.0, rest=None, z0=None):
    """connected patches facing down more steeply than angle (not on the bed, not resting on `rest`, the other
    bodies printed with it): [(area, z above bed, centre, extent, flat)]"""
    n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    ar = np.linalg.norm(n, axis=1) / 2
    ok = ar > 1e-9
    nz = np.zeros(len(tri))
    nz[ok] = n[ok, 2] / (2 * ar[ok])
    z0 = tri[:, :, 2].min() if z0 is None else z0
    bed = np.all(tri[:, :, 2] < z0 + 0.05, axis=1)
    over = (nz < -math.cos(math.radians(angle))) & ~bed
    if rest is not None and over.any():
        for i in np.where(over)[0]:
            c = tri[i].mean(0)
            if len(rest.ray_cast([c[0], c[1], c[2] - 0.03], [c[0], c[1], z0 - 1.0])) % 2:
                over[i] = False
    if not over.any():
        return []
    sub, sar, snz = tri[over], ar[over], nz[over]
    v, f = weld(sub, 3)
    par = np.arange(len(v))

    def find(x):
        while par[x] != x:
            par[x] = par[par[x]]
            x = par[x]
        return x
    for a, b, c in f:
        ra = find(a)
        par[find(b)] = ra
        par[find(c)] = ra
    root = np.array([find(x) for x in f[:, 0]])
    out = []
    for r in np.unique(root):
        sel = root == r
        area = float(sar[sel].sum())
        if area < min_area:
            continue
        pts = sub[sel].reshape(-1, 3)
        lo, hi = pts.min(0), pts.max(0)
        flat = float(sar[sel][snz[sel] < -0.985].sum()) / area
        out.append((area, float(lo[2] - z0), (lo + hi) / 2, hi - lo, flat))
    return sorted(out, key=lambda x: -x[0])


def overhang_lines(t, back, label, rs=None):
    """overhang patches of a print-oriented mesh t; back(point) maps a point to model coordinates"""
    rs = overhang_regions(t) if rs is None else sorted(rs, key=lambda x: -x[0])
    out = []
    for area, z, c, e, flat in rs[:4]:
        m = back(c)
        kind = "flat underside (a bridge if both ends are held, otherwise support)" if flat > 0.6 else "slope steeper than 45° (support, or reshape it to 45°)"
        out.append("   overhang %s: %.0f mm2 at %.1f mm above the bed, %s, spans %.1f x %.1f; in the model around x%.1f y%.1f z%.1f" % (
            label, area, z, kind, e[0], e[1], m[0], m[1], m[2]))
    if len(rs) > 4:
        out.append("   overhang %s: ... %d smaller patches, %.0f mm2" % (label, len(rs) - 4, sum(r[0] for r in rs[4:])))
    return out


ORIENTS = ["", "x90", "x180", "x270", "y90", "y270"]


def orient(p):
    spec = p["tags"].get("print", "")
    if spec and spec != "auto" and not re.fullmatch(r"\s*[xyz]\s*-?[0-9.]+(\s*,\s*[xyz]\s*-?[0-9.]+)*\s*", spec):
        say("print: %s has unknown print=%s (use x180, x90,z45 or auto); printing as modelled" % (p["id"], spec))
        p["tags"]["print"] = ""
        return ""
    if spec == "auto":
        best = None
        for o in ORIENTS:
            t = p["tri"] @ rot_matrix(o).T
            a, _, _ = overhang(t)
            h = t[:, :, 2].max() - t[:, :, 2].min()
            if best is None or (a, h) < (best[1], best[2]):
                best = (o, a, h)
        spec = best[0]
    return spec


def write_3mf(path, items, title):
    mats, objs, comps = [], [], []
    for it in items:
        m = it["mat"]
        if m not in [x[0] for x in mats]:
            mats.append((m, it["color"]))
    oid = 2
    for it in items:
        v, f = weld(it["tri"], 5)
        f = f[(f[:, 0] != f[:, 1]) & (f[:, 1] != f[:, 2]) & (f[:, 0] != f[:, 2])]
        vs = "".join('<vertex x="%.5f" y="%.5f" z="%.5f"/>' % tuple(x) for x in v)
        ts = "".join('<triangle v1="%d" v2="%d" v3="%d"/>' % tuple(x) for x in f)
        pi = [x[0] for x in mats].index(it["mat"])
        objs.append('<object id="%d" type="model" name="%s" pid="1" pindex="%d"><mesh><vertices>%s</vertices><triangles>%s</triangles></mesh></object>' % (oid, xml_esc(it["name"]), pi, vs, ts))
        comps.append('<component objectid="%d"/>' % oid)
        oid += 1
    base = "".join('<base name="%s" displaycolor="%sFF"/>' % (xml_esc(m), (c or "#888888").upper()[:7]) for m, c in mats)
    model = ('<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" xml:lang="en-US" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
             '<metadata name="Title">%s</metadata><resources><basematerials id="1">%s</basematerials>%s'
             '<object id="%d" type="model" name="%s"><components>%s</components></object></resources>'
             '<build><item objectid="%d"/></build></model>') % (xml_esc(title), base, "".join(objs), oid, xml_esc(title), "".join(comps), oid)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0" encoding="UTF-8"?>\n<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>')
        z.writestr("_rels/.rels", '<?xml version="1.0" encoding="UTF-8"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Target="/3D/3dmodel.model" Id="rel0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>')
        z.writestr("3D/3dmodel.model", model)


def read_3mf(path):
    """objects -> (name, triangles) from a 3MF written by write_3mf (used by the self-check)"""
    import xml.etree.ElementTree as ET
    ns = {"m": "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"}
    root = ET.fromstring(zipfile.ZipFile(path).read("3D/3dmodel.model"))
    out = []
    for o in root.iter("{%s}object" % ns["m"]):
        mesh = o.find("m:mesh", ns)
        if mesh is None:
            continue
        v = np.array([[float(x.get(k)) for k in "xyz"] for x in mesh.iter("{%s}vertex" % ns["m"])])
        f = np.array([[int(x.get(k)) for k in ("v1", "v2", "v3")] for x in mesh.iter("{%s}triangle" % ns["m"])])
        out.append((o.get("name"), v[f]))
    return out


def xml_esc(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def safe(s):
    s = re.sub(r"[^A-Za-z0-9._-]+", "_", str(s)).strip("_.")
    return s[:80] or "part"


def defuse(base):
    """remove symlinks planted where this run writes (the links only, never their targets)"""
    d, b = os.path.split(base)
    d = d or "."
    gone = []
    for f in os.listdir(d):
        q = os.path.join(d, f)
        ours = f == b + ".html" or (f.startswith(b + "_") and (f.endswith((".zip", ".png", "_bom.csv")) or f[len(b) + 1:] in ("parts", "print", "cut", "step", "drawings"))) or f.startswith(".asm_eval_")
        if not ours:
            continue
        if os.path.islink(q):
            os.unlink(q)
            gone.append(f)
        elif os.path.isdir(q):
            for dp, dn, fn in os.walk(q):
                for n in dn + fn:
                    r = os.path.join(dp, n)
                    if os.path.islink(r):
                        os.unlink(r)
                        gone.append(os.path.relpath(r, d))
    if gone:
        say("removed planted links where outputs go (targets untouched): " + ", ".join(sorted(gone)[:8]))


# ------------------------------------------------------------ design log -----
LOG_HEAD = """# %s design log

Kept by the openscad skill beside the model. Read it before changing the design; add to it as you go.
Facts under each version are written by asm.py --log; the rest is notes from the conversation.

## What it is
- (what the thing does, its main parts, the hardware it uses)

## Decisions
- (what was decided and why, with the version or print that settled it)

## Tried and rejected
- (what was tried, why it was dropped, so nobody brings it back)

## Open questions
- (what still has to be settled, and what would settle it)

## How the user works
- (preferences: printer and materials, supports, look and feel, how they test)

## Versions
"""


def log_path(scad):
    d, f = os.path.split(os.path.abspath(scad))
    proj = re.sub(r"[_-]?v\d+[a-z]?$", "", os.path.splitext(f)[0]) or os.path.splitext(f)[0]
    return os.path.join(d, proj + "_log.md"), proj


def write_log(scad, text, rev, against_):
    path, proj = log_path(scad)
    if os.path.islink(path) or (os.path.exists(path) and (not os.path.isfile(path) or os.stat(path).st_nlink > 1)):
        say("log: %s is a link, not a file - not writing through it" % os.path.basename(path))
        return
    keep = re.compile(r"(checks: |clash: |travel \S+: |   stops: |   NO STOP |   BLOCKED |   sweep: |   stop \S+ is |\S+: PIECES |\S+: (EMPTY|NOT WATERTIGHT|NON-MANIFOLD)|CHECK FAIL |"
                      r"against |   CHANGED |   NEW |   bought part changed|   same as |   same shape, only moved|report: )")
    facts = []
    for l in RUNLOG:
        core = re.sub(r"^\[[^\]]*\] ", "", l)
        if keep.match(core) and l not in facts:
            facts.append(l.strip())
    name = os.path.splitext(os.path.basename(scad))[0]
    when = __import__("datetime").datetime.now().strftime("%Y-%m-%d %H:%M")
    entry = ["", "### %s - %s (rev %s)" % (name, when, rev), "", "**Changed:** " + BIDI.sub("", text).strip()]
    if facts:
        entry += ["", "Run:"] + ["- " + f for f in facts[:40]]
    entry += ["", "**Prints and feedback:** (what the user reported about this version)", ""]
    new = not os.path.exists(path)
    with open(path, "a") as fh:
        if new:
            fh.write(LOG_HEAD % proj)
        fh.write("\n".join(entry) + "\n")
    say("log: %s %s (%d facts)" % ("started" if new else "added to", os.path.basename(path), len(facts)))


def inside(path, root):
    """refuse to write or delete anywhere but under the model's folder"""
    rp, rr = os.path.realpath(path), os.path.realpath(root)
    if rp != rr and not rp.startswith(rr + os.sep):
        sys.exit("asm.py: refusing to use %s - it is outside the model folder" % path)
    return path


def float_note(fn, tris):
    """pieces resting on nothing: not on the bed and not touching (within 0.1 mm) a supported piece"""
    M = m3()
    if M is None:
        return
    pcs = []
    for tri in tris:
        man = manifold({"tri": tri})
        if man is not None:
            pcs += man.decompose()
    sup = [c.bounding_box()[2] < 0.05 for c in pcs]
    grew = True
    while grew:
        grew = False
        for i, c in enumerate(pcs):
            if sup[i]:
                continue
            for j, d in enumerate(pcs):
                if sup[j] and not bbox_far(c, d, 0.1) and c.min_gap(d, 0.1) <= 0.1:
                    sup[i] = grew = True
                    break
    up = [c.bounding_box()[2] for c, s_ in zip(pcs, sup) if not s_]
    if up:
        FAULTS["found"] += 1
        say("print: %s has %d of %d pieces resting on nothing (lowest at z %.1f) - they would print in mid-air; split them into their own parts or support them" % (
            fn, len(up), len(pcs), min(up)))


def drop_pieces(fn, tri):
    """separate pieces of one printed part: each placed on the bed where it stands in x,y"""
    man = manifold({"tri": tri})
    if man is None:
        return tri, ""
    cs = man.decompose()
    if len(cs) < 2 or all(c.bounding_box()[2] < 0.05 for c in cs):
        return tri, ""
    moved = [c.translate([0, 0, -c.bounding_box()[2]]) for c in cs]
    hit = any((moved[i] ^ moved[j]).volume() > 0.01 for i in range(len(moved)) for j in range(i + 1, len(moved)))
    if hit:
        FAULTS["found"] += 1
        say("print: %s has pieces at different heights that collide when each is put on the bed - split them into their own parts" % fn)
        return tri, ""
    out = []
    for c in moved:
        mh = c.to_mesh()
        v = np.asarray(mh.vert_properties)[:, :3].astype(np.float64)
        out.append(v[np.asarray(mh.tri_verts)])
    return np.concatenate(out), " | %d separate pieces, each placed on the bed" % len(cs)


def print_set(parts, outdir, rev, scad, colors):
    inside(outdir, os.path.dirname(os.path.abspath(scad)))
    if os.path.isdir(outdir):
        for f in os.listdir(outdir):
            q = os.path.join(outdir, f)
            if os.path.isfile(q) and not os.path.islink(q) and (f == "MANIFEST.txt" or f.endswith((".stl", ".3mf"))):
                os.remove(q)
    os.makedirs(outdir, exist_ok=True)
    pr = [p for p in parts if not p["hw"] and p.get("tri") is not None]
    plates, singles = {}, []
    for p in pr:
        (plates.setdefault(p["tags"]["plate"], []) if p["tags"].get("plate") else singles).append(p)
    lines, names, qtys = [], set(), {}

    def uniq(n):
        b, i = n, 2
        while n in names:
            n, i = "%s_%d" % (b, i), i + 1
        names.add(n)
        return n

    for p in singles:
        spec = orient(p)
        t = p["tri"] @ rot_matrix(spec).T
        lo, hi = t.reshape(-1, 3).min(0), t.reshape(-1, 3).max(0)
        sh = np.array([(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, lo[2]])
        t = t - sh
        fn = uniq(safe(p["label"])) + ".stl"
        R = rot_matrix(spec)
        ohl = overhang_lines(t, lambda c, R=R, sh=sh: (c + sh) @ R, fn)
        t, note = drop_pieces(fn, t)
        write_stl(os.path.join(outdir, fn), t)
        a, span, fz = overhang(t)
        h = hi[2] - lo[2]
        h = t[:, :, 2].max() - t[:, :, 2].min()
        qtys[fn[:-4]] = p["qty"]
        lines.append("%s%s | %s | %.1f mm tall | overhang %.0f mm2%s%s" % (fn, " x%d" % p["qty"] if p["qty"] > 1 else "", spec or "as modelled", h, a,
                     " | widest flat underside %.1f mm at z %.1f" % (span, fz) if span > 0.5 else "", note))
        lines += ohl
    for name, ps in plates.items():
        specs = {orient(p) for p in ps if p["tags"].get("print")}
        spec = sorted(specs)[0] if specs else ""
        if len(specs) > 1:
            say("print: plate %s has members with different print= tags; using %s" % (name, spec or "as modelled"))
        R = rot_matrix(spec)
        ts = [p["tri"] @ R.T for p in ps]
        allp = np.concatenate([t.reshape(-1, 3) for t in ts])
        lo, hi = allp.min(0), allp.max(0)
        sh = np.array([(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, lo[2]])
        items = [{"name": p["label"], "tri": t - sh, "mat": p["tags"].get("mat") or p["label"], "color": colors.get(p["id"])} for p, t in zip(ps, ts)]
        fn = uniq(safe(name)) + ".3mf"
        write_3mf(os.path.join(outdir, fn), items, name)
        float_note(fn, [it["tri"] for it in items])
        back = read_3mf(os.path.join(outdir, fn))
        okv = all(abs(stats(b)["vol"] - stats(it["tri"])["vol"]) < max(0.5, 1e-3 * stats(it["tri"])["vol"]) for (_, b), it in zip(back, items))
        allt = np.concatenate([it["tri"] for it in items])
        zb = allt[:, :, 2].min()
        rs = []
        for i, it in enumerate(items):
            others = [manifold({"tri": o["tri"]}) for j, o in enumerate(items) if j != i]
            others = [m for m in others if m is not None]
            rs += overhang_regions(it["tri"], min_area=0.0, rest=union(others) if others and m3() is not None else None, z0=zb)
        a = sum(r[0] for r in rs)
        rs = [r for r in rs if r[0] >= 1.0]
        lines.append("%s | %s | %d bodies registered (%s) | %.1f mm tall | overhang %.0f mm2%s" % (
            fn, spec or "as modelled", len(items), ", ".join("%s=%s" % (it["name"], it["mat"]) for it in items), hi[2] - lo[2], a,
            "" if okv else " | RE-READ CHECK FAILED"))
        lines += overhang_lines(allt, lambda c, R=R, sh=sh: (c + sh) @ R, fn, rs)
    for l in lines:
        say(l if l.startswith("   ") else "print: " + l)
    manifest(outdir, rev, scad, {k: v for k, v in qtys.items() if v > 1})
    say("print: %d files -> %s (rev %s)" % (len([l for l in lines if not l.startswith("   ")]), outdir, rev))


# ------------------------------------------------------------ against --------
def canon_hash(tri):
    """hash of a mesh that ignores triangle order and which vertex each triangle starts at"""
    q = np.round(np.asarray(tri, dtype=np.float64) * 1000).astype(np.int64)
    _, rank = np.unique(q.reshape(-1, 3), axis=0, return_inverse=True)
    rank = rank.reshape(-1, 3)
    k = np.argmin(rank, axis=1)
    idx = (k[:, None] + np.arange(3)[None, :]) % 3
    r = q[np.arange(len(q))[:, None], idx].reshape(len(q), 9)
    r = r[np.lexsort(r.T[::-1])]
    return hashlib.sha1(r.tobytes()).hexdigest()


def against(parts, other, sub, root):
    """which parts differ from an earlier version of the model (what to reprint or recut)"""
    other = os.path.abspath(other)
    if not other.endswith(".scad") or not os.path.isfile(other):
        say("against: %s is not a .scad file" % other)
        return
    inside(other, root)
    ob = os.path.splitext(other)[0]
    od = ob + "_parts" + sub
    if not os.path.isdir(od):
        say("against: exporting %s first" % os.path.basename(other))
        import io, contextlib
        keep = (PFX[0], dict(FAULTS), set(IGNORE))
        with contextlib.redirect_stdout(io.StringIO()):
            try:
                main([other] + (["--variant", sub.strip(os.sep)] if sub else []))
            except SystemExit:
                pass
        PFX[0] = keep[0]
        FAULTS.clear(); FAULTS.update(keep[1])
        IGNORE.clear(); IGNORE.update(keep[2])
    if not os.path.isdir(od):
        say("against: no parts from %s - run asm.py on it first" % os.path.basename(other))
        return
    name = lambda p: p["label"] + ("" if p["label"] == p["id"] else " (%s)" % p["id"])
    have = {f[:-4] for f in os.listdir(od) if f.endswith(".stl") and not f.endswith(".flat.stl") and not f.startswith(".")}
    made, hw, same, new, moved = [], [], [], [], []
    M = m3()
    for p in parts:
        if p.get("tri") is None:
            continue
        f = os.path.join(od, p["id"] + ".stl")
        if p["id"] not in have or os.path.islink(f):
            (hw if p["hw"] else new).append(name(p) + (" (new)" if p["hw"] else ""))
            continue
        o = read_stl(f)
        so, sn = stats(o), p["st"]
        shift = np.array(sn["lo"]) - np.array(so["lo"])
        mv = " ".join("%s %+.2f" % ("xyz"[k], shift[k]) for k in range(3) if abs(shift[k]) > 0.005)
        if len(o) == len(p["tri"]) and canon_hash(o - np.array(so["lo"])) == canon_hash(p["tri"] - np.array(sn["lo"])):
            (moved if mv else same).append(p["label"] + (" (%s)" % mv if mv else ""))
            continue
        diff = None
        if M is not None and manifold(p) is not None:
            om = manifold({"tri": o + shift})
            if om is not None:
                diff = p["man"].volume() + om.volume() - 2 * (p["man"] ^ om).volume()
        if diff is not None and diff < 0.01:
            (moved if mv else same).append(p["label"] + (" (%s)" % mv if mv else ""))
            continue
        grew = [("%s %+.2f" % ("xyz"[k], (sn["hi"][k] - sn["lo"][k]) - (so["hi"][k] - so["lo"][k]))) for k in range(3)
                if abs((sn["hi"][k] - sn["lo"][k]) - (so["hi"][k] - so["lo"][k])) > 0.005]
        why = ", ".join(x for x in ["%.1f mm3 of shape differs" % diff if diff is not None else "vol %+.0f" % (sn["vol"] - so["vol"]),
                                     "size " + " ".join(grew) if grew else ""] if x)
        (hw if p["hw"] else made).append("%s: %s" % (name(p), why))
    gone = sorted(have - {p["id"] for p in parts})
    tag = os.path.basename(ob)
    say("against %s: %d to make again, %d the same%s" % (tag, len(made) + len(new), len(same) + len(moved),
        ", %d bought part%s changed" % (len(hw), "" if len(hw) == 1 else "s") if hw else ""))
    for x in made:
        say("   CHANGED " + x)
    for x in new:
        say("   NEW " + x)
    for x in hw:
        say("   bought part changed: " + x)
    if same:
        say("   same as %s: %s" % (tag, ", ".join(same)))
    if moved:
        say("   same shape, only moved: %s" % ", ".join(moved))
    if gone:
        say("   only in %s: %s" % (tag, ", ".join(gone)))


# ------------------------------------------------------------ bill of materials
def bom(parts, path):
    """bought parts (hw_) and printed/cut parts with quantities; separate solids under one id count"""
    rows = []
    for p in parts:
        if p.get("tri") is None:
            continue
        n = 1
        man = manifold(p)
        if man is not None:
            n = max(1, len(man.decompose()))
        rows.append(("bought" if p["hw"] else "made", p["label"], p["note"], n * p.get("qty", 1), p["tags"].get("mat", ""), p["id"]))
    rows.sort(key=lambda r: (r[0] != "bought", r[1].lower()))
    with open(path, "w") as fh:
        fh.write("kind,item,note,qty,material,id\n")
        for r in rows:
            fh.write(",".join('"%s"' % str(x).replace('"', "'") for x in r) + "\n")
    for kind in ("bought", "made"):
        rs = [r for r in rows if r[0] == kind]
        if rs:
            say("bom %s: " % kind + "; ".join("%s%s x%d" % (r[1], " (%s)" % r[2] if r[2] else "", r[3]) for r in rs))
    say("bom: %s" % path)


# ------------------------------------------------------------ section --------
def sections(parts, specs, base, size, clear, colors):
    import section as S
    ok = [p for p in parts if manifold(p) is not None]
    items = [(p["label"] + ("" if p["label"] == p["id"] else " (%s)" % p["id"]), p["man"], p["color"] or S.COLS[i % len(S.COLS)], p["id"])
             for i, p in enumerate(ok)]
    for spec in specs:
        out = "%s_section_%s.png" % (base, re.sub(r"[^A-Za-z0-9.+-]+", "_", spec))
        for l in S.section(items, spec, out, size, max(clear, 0.5)):
            say(l)


# ------------------------------------------------------------ sheets ---------
def components(tri):
    v, f = weld(tri)
    par = np.arange(len(v))

    def find(x):
        while par[x] != x:
            par[x] = par[par[x]]
            x = par[x]
        return x

    for a, b, c in f:
        ra, rb, rc = find(a), find(b), find(c)
        par[rb] = ra
        par[find(rc)] = ra
    root = np.array([find(x) for x in f[:, 0]])
    return [(v, f[root == r]) for r in np.unique(root)]


def outline(v, f, keep=False):
    pts = v[np.unique(f)]
    ext = pts.max(0) - pts.min(0)
    ax = int(np.argmin(ext))
    lo, hi = pts[:, ax].min(), pts[:, ax].max()
    on_lo, on_hi = np.abs(pts[:, ax] - lo) < 1e-3, np.abs(pts[:, ax] - hi) < 1e-3
    if not np.all(on_lo | on_hi) or ext[ax] < 0.05:
        return None
    face = f[np.all(np.abs(v[f][:, :, ax] - lo) < 1e-3, axis=1)]
    cnt = {}
    for t in face:
        for a, b in ((t[0], t[1]), (t[1], t[2]), (t[2], t[0])):
            k = (min(a, b), max(a, b))
            cnt[k] = cnt.get(k, 0) + 1
    adj = {}
    for (a, b), c in cnt.items():
        if c == 1:
            adj.setdefault(a, []).append(b)
            adj.setdefault(b, []).append(a)
    u, w = [k for k in range(3) if k != ax]
    if ext[u] < ext[w] and not keep:
        u, w = w, u
    o = np.array([pts[:, u].min(), pts[:, w].min()])
    loops, seen = [], set()
    for s in adj:
        if s in seen:
            continue
        loop, prev, cur = [s], None, s
        seen.add(s)
        while True:
            nxt = [n for n in adj[cur] if n != prev]
            nxt = [n for n in nxt if n not in seen] or [n for n in nxt if n == s]
            if not nxt or nxt[0] == s:
                break
            prev, cur = cur, nxt[0]
            seen.add(cur)
            loop.append(cur)
        p2 = v[loop][:, [u, w]] - o
        kp = []
        for i in range(len(p2)):
            a, b, c = p2[i - 1], p2[i], p2[(i + 1) % len(p2)]
            if abs((b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0])) > 1e-6:
                kp.append(b)
        if len(kp) >= 3:
            loops.append(np.array(kp))
    if not loops:
        return None
    area = [abs(float(np.sum(l[:, 0] * np.roll(l[:, 1], -1) - np.roll(l[:, 0], -1) * l[:, 1])) / 2) for l in loops]
    holes3d = []
    for l, ar in zip(loops, area):
        cr = l[:, 0] * np.roll(l[:, 1], -1) - np.roll(l[:, 0], -1) * l[:, 1]
        sa = float(cr.sum()) / 2 or 1e-9
        c2 = np.array([float(((l[:, 0] + np.roll(l[:, 0], -1)) * cr).sum()), float(((l[:, 1] + np.roll(l[:, 1], -1)) * cr).sum())]) / (6 * sa) + o
        c3 = np.zeros(3)
        c3[u], c3[w], c3[ax] = c2[0], c2[1], (lo + hi) / 2
        holes3d.append({"c": c3, "ax": ax, "lo": float(lo), "hi": float(hi), "r": math.sqrt(ar / math.pi)})
    per = [float(np.sum(np.linalg.norm(l - np.roll(l, -1, axis=0), axis=1))) for l in loops]
    big = int(np.argmax(area))
    holes3d.pop(big)
    return {"o": o, "holes3d": holes3d, "loops": loops, "t": float(ext[ax]), "w": float(ext[u]), "h": float(ext[w]), "holes": len(loops) - 1,
            "area": area[big] - (sum(area) - area[big]), "cut": sum(per), "sig": (len(loops), round(sum(area), 1), round(sum(per), 1))}


def as_circle(l):
    if len(l) < 8:
        return None
    c = l.mean(0)
    r = np.linalg.norm(l - c, axis=1)
    e = np.linalg.norm(l - np.roll(l, -1, axis=0), axis=1)
    if (r.max() - r.min()) > 1e-3 * r.mean() or (e.max() - e.min()) > 0.02 * e.mean():
        return None
    return float(c[0]), float(c[1]), float(r.mean())


def write_dxf(path, loops, bends=(), t=0, kf=0.4):
    o = ["0", "SECTION", "2", "ENTITIES"]
    for l in loops:
        c = as_circle(l)
        if c:
            o += ["0", "CIRCLE", "8", "0", "10", "%.4f" % c[0], "20", "%.4f" % c[1], "40", "%.4f" % c[2]]
            continue
        o += ["0", "POLYLINE", "8", "0", "66", "1", "70", "1"]
        for x, y in l:
            o += ["0", "VERTEX", "8", "0", "10", "%.4f" % x, "20", "%.4f" % y]
        o += ["0", "SEQEND"]
    for x0, y0, x1, y1, a, r, par in bends:
        ba, L = (r + kf * t) * abs(a) * math.pi / 180, math.hypot(x1 - x0, y1 - y0)
        nx, ny = -(y1 - y0) / L * ba / 2, (x1 - x0) / L * ba / 2
        o += ["0", "LINE", "8", "BEND", "10", "%.4f" % (x0 + nx), "20", "%.4f" % (y0 + ny), "11", "%.4f" % (x1 + nx), "21", "%.4f" % (y1 + ny)]
    o += ["0", "ENDSEC", "0", "EOF"]
    open(path, "w").write("\n".join(o) + "\n")


def pieces(parts):
    out, skipped = [], []
    for p in parts:
        if p["hw"] or p.get("tri") is None:
            continue
        if p.get("bends"):
            fl = p["stl"][:-4] + ".flat.stl"
            cs = components(read_stl(fl)) if os.path.exists(fl) else []
            o = outline(*cs[0], keep=True) if len(cs) == 1 else None
            if o is None:
                skipped.append(p["id"] + " (flat pattern must be one flat piece)")
                continue
            o["bends"] = [[b[1] - o["o"][0], b[2] - o["o"][1], b[3] - o["o"][0], b[4] - o["o"][1], b[5], b[6], b[7]] for b in p["bends"]]
            o["kf"], o["size3d"] = p["kf"], sorted(p["st"]["hi"][k] - p["st"]["lo"][k] for k in range(3))
            out.append((p["id"], p.get("qty", 1), o))
            continue
        groups = {}
        for v, f in components(p["tri"]):
            o = outline(v, f)
            if o is None:
                skipped.append(p["id"])
                continue
            groups.setdefault(o["sig"], []).append(o)
        for n, (sig, g) in enumerate(sorted(groups.items(), key=lambda kv: -kv[1][0]["area"])):
            out.append((p["id"] + ("" if len(groups) == 1 else "_%d" % (n + 1)), len(g) * p.get("qty", 1), g[0]))
    return out, sorted(set(skipped))


def manifest(d, rev, scad, qty=None):
    import datetime
    files = sorted(f for f in os.listdir(d) if f != "MANIFEST.txt")
    files = [f + ("  x%d" % qty[f.rsplit(".", 1)[0]] if qty and f.rsplit(".", 1)[0] in qty else "") for f in files]
    open(os.path.join(d, "MANIFEST.txt"), "w").write("model %s\nrev %s\nmade %s\n%s\n" % (os.path.basename(scad), rev, datetime.datetime.now().strftime("%Y-%m-%d %H:%M"), "\n".join(files)))


def fold_solid(cq, flat, rows, t, kf):
    BIG = 1e4

    def box(b, d0, d1):
        ang = math.degrees(math.atan2(b[3] - b[1], b[2] - b[0]))
        return cq.Solid.makeBox(2 * BIG, d1 - d0, 2 * BIG, cq.Vector(-BIG, d0, -BIG)).rotate(cq.Vector(0, 0, 0), cq.Vector(0, 0, 1), ang).translate(cq.Vector(b[0], b[1], 0))

    def node(i, solid):
        kids = [j for j, b in enumerate(rows) if b[6] == i]
        own = solid
        for j in kids:
            own = own.cut(box(rows[j], 0, BIG))
        out = [own]
        for j in kids:
            b = rows[j]
            a, r = b[4], b[5]
            L = math.hypot(b[2] - b[0], b[3] - b[1])
            ux, uy = (b[2] - b[0]) / L, (b[3] - b[1]) / L
            nx, ny = -uy, ux
            ba, zc = (r + kf * t) * abs(a) * math.pi / 180, (t + r if a > 0 else -r)
            A0, A1 = cq.Vector(b[0], b[1], zc), cq.Vector(b[0] + ux, b[1] + uy, zc)
            strip = solid.intersect(box(b, 0, ba))
            for f in strip.Faces():
                c = f.Center()
                if f.geomType() == "PLANE" and abs((c.x - b[0]) * nx + (c.y - b[1]) * ny) < 1e-6:
                    out.append(cq.Solid.revolve(f.outerWire(), f.innerWires(), abs(a), A0, A1) if a > 0 else cq.Solid.revolve(f.outerWire(), f.innerWires(), abs(a), A1, A0))
            for c in node(j, solid.intersect(box(b, ba, BIG))):
                out.append(c.translate(cq.Vector(-ba * nx, -ba * ny, 0)).rotate(A0, A1, a))
        return out

    ps = [q for q in node(-1, flat) if q.Volume() > 1e-6]
    res = ps[0]
    for q in ps[1:]:
        res = res.fuse(q)
    return res.clean(), sum(q.Volume() for q in ps)


def step(parts, stepdir, rev, scad):
    cq = need("cadquery")
    if cq is None:
        say("step: could not install cadquery (pip install cadquery), skipped")
        return
    os.makedirs(stepdir, exist_ok=True)
    ps, skipped = pieces(parts)
    bad = 0
    for name, qty, o in ps:
        ws, exp = [], 0.0
        big = int(np.argmax([abs(float(np.sum(l[:, 0] * np.roll(l[:, 1], -1) - np.roll(l[:, 0], -1) * l[:, 1])) / 2) for l in o["loops"]]))
        for i, l in enumerate(o["loops"]):
            c = as_circle(l) if i != big else None
            a = abs(float(np.sum(l[:, 0] * np.roll(l[:, 1], -1) - np.roll(l[:, 0], -1) * l[:, 1])) / 2)
            if c:
                ws.append(cq.Wire.makeCircle(c[2], cq.Vector(c[0], c[1], 0), cq.Vector(0, 0, 1)))
                a = math.pi * c[2] ** 2
            else:
                ws.append(cq.Wire.makePolygon([cq.Vector(float(x), float(y), 0) for x, y in l], close=True))
            exp += a if i == big else -a
        outer = ws.pop(big)
        sol = cq.Solid.extrudeLinear(outer, ws, cq.Vector(0, 0, o["t"]))
        want, note = exp * o["t"], ""
        if o.get("bends"):
            sol, want = fold_solid(cq, sol, o["bends"], o["t"], o["kf"])
            bb = sol.BoundingBox()
            got = sorted([bb.xlen, bb.ylen, bb.zlen])
            if max(abs(g - m) for g, m in zip(got, o["size3d"])) > 0.5:
                note = " folded size %s differs from the OpenSCAD model %s" % ([round(g, 1) for g in got], [round(m, 1) for m in o["size3d"]])
        f = os.path.join(stepdir, name + ".step")
        sol.exportStep(f)
        back = cq.importers.importStep(f)
        n, vol = len(back.solids().vals()), back.val().Volume()
        good = n == 1 and back.val().isValid() and abs(vol - want) < max(0.5, 1e-4 * vol) and not note
        if note:
            say("STEP %s:%s" % (name, note))
        bad += not good
        if not good:
            say("STEP %s: FAILED re-import check (solids %d, vol %.1f, expected %.1f)" % (name, n, vol, want))
    manifest(stepdir, rev, scad, {n: q for n, q, _ in ps})
    nb = sum(1 for _, _, o in ps if o.get("bends"))
    say("step: %d solids written and re-imported (%d folded, cross-checked against the OpenSCAD fold), %d failed -> %s (rev %s)" % (len(ps), nb, bad, stepdir, rev))
    if skipped:
        say("step: not flat, skipped: " + ", ".join(skipped))


def cut(parts, cutdir, rev, scad):
    os.makedirs(cutdir, exist_ok=True)
    rows = []
    ps, skipped = pieces(parts)
    for name, qty, o in ps:
        write_dxf(os.path.join(cutdir, name + ".dxf"), o["loops"], o.get("bends", ()), o["t"], o.get("kf", 0.4))
        rows.append((name, qty, o["w"], o["h"], o["t"], o["holes"], o["cut"], o["area"], len(o.get("bends", ()))))
    say("cut: file | qty | size mm | t | holes | cut mm | bends")
    for r in rows:
        say("%s | %d | %.1f x %.1f | %.2g | %d | %.0f | %d" % (r[:7] + (r[8],)))
    with open(os.path.join(cutdir, "cutlist.csv"), "w") as fh:
        fh.write("file,qty,width_mm,height_mm,thickness_mm,holes,cut_length_mm,area_mm2,bends\n")
        for r in rows:
            fh.write("%s.dxf,%d,%.2f,%.2f,%.2f,%d,%.1f,%.1f,%d\n" % r)
    tot = sum(r[1] * r[6] for r in rows)
    manifest(cutdir, rev, scad, {n: q for n, q, _ in ps})
    say("cut: %d files, %d pieces, %.1f m total cut length -> %s (rev %s)" % (len(rows), sum(r[1] for r in rows), tot / 1000, cutdir, rev))
    if skipped:
        say("cut: not flat, skipped: " + ", ".join(skipped))


def drawings(parts, rows, want, ddir, rev, scad, kf):
    if m3() is None or need("matplotlib") is None or need("ezdxf") is None:
        say("drawings: needs manifold3d, matplotlib and ezdxf (pip install), skipped")
        return
    import drawing as D
    rows = [r for r in (rows or []) if isinstance(r, list) and r and isinstance(r[0], str)]
    for r in rows:
        if r[0] not in ("sheet", "hole", "dim"):
            say("drawing: row %s ignored - rows start with \"sheet\", \"hole\" or \"dim\"" % json.dumps(r)[:80])
    opts = {}
    for r in rows:
        if r[0] == "sheet" and len(r) >= 2:
            o = opts.setdefault(str(r[1]), {})
            for x in r[2:]:
                if isinstance(x, str) and "=" in x:
                    k, _, v = x.partition("=")
                    o[k.strip()] = BIDI.sub("", v.strip())[:200]
    made = [p for p in parts if not p["hw"] and manifold(p) is not None]
    if want:
        ids = want
    elif opts:
        ids = list(opts)
    else:
        ids = [p["id"] for p in made]
    sel = [p for p in made if p["id"] in ids]
    miss = [i for i in ids if i not in {p["id"] for p in made}]
    if miss:
        say("drawings: no made part called %s" % ", ".join(miss))
    if not sel:
        return
    inside(ddir, os.path.dirname(os.path.abspath(scad)))
    if os.path.isdir(ddir):
        for f in os.listdir(ddir):
            q = os.path.join(ddir, f)
            if os.path.isfile(q) and not os.path.islink(q) and (f == "MANIFEST.txt" or f.endswith((".pdf", ".dxf", "_preview.png"))):
                os.remove(q)
    os.makedirs(ddir, exist_ok=True)
    flats = {}
    for p in sel:
        fl = p["stl"][:-4] + ".flat.stl"
        if p.get("bends") and os.path.exists(fl):
            flats[p["id"]] = weld(read_stl(fl))
    fits = json.load(open(os.path.join(os.path.dirname(HERE), "lib", "fits.json")))["classes"]
    model = os.path.splitext(os.path.basename(scad))[0]
    for l in D.make(sel, rows, opts, ddir, model, rev, fits, kf, flats):
        say(l)
    manifest(ddir, rev, scad)
    say("drawings: %d sheet%s -> %s (rev %s); a low-resolution <Label>_preview.png of each, to look at once before sending" % (
        len(sel), "" if len(sel) == 1 else "s", ddir, rev))


def holes(parts, gap, dmax=30):
    hs = []
    for p in parts:
        if p["hw"] or p.get("tri") is None:
            continue
        for n, (v, f) in enumerate(components(p["tri"])):
            o = outline(v, f)
            for h in (o["holes3d"] if o else []):
                if 2 * h["r"] <= dmax:
                    hs.append((p["id"], n, h))
    ok = bad = 0
    for i in range(len(hs)):
        for j in range(i + 1, len(hs)):
            (ia, na, a), (ib, nb, b) = hs[i], hs[j]
            if (ia, na) == (ib, nb) or a["ax"] != b["ax"] or max(a["lo"], b["lo"]) - min(a["hi"], b["hi"]) > gap:
                continue
            d = a["c"] - b["c"]
            d[a["ax"]] = 0
            off = float(np.linalg.norm(d))
            if off < 0.02:
                ok += 1
            elif off < a["r"] + b["r"]:
                bad += 1
                say("HOLES %s ~ %s: off by %.2f mm at x%.1f y%.1f z%.1f" % (ia, ib, off, a["c"][0], a["c"][1], a["c"][2]))
    say("holes: %d aligned pairs, %d misaligned, %d holes in sheets within %.2g mm" % (ok, bad, len(hs), gap))
    return ok, bad


# ------------------------------------------------------------ viewer ---------
def colours(parts):
    out, si, hi = {}, 0, 0
    for p in parts:
        c = p["color"]
        if not c:
            c = HW[hi % len(HW)] if p["hw"] else STEEL[si % len(STEEL)]
            hi, si = hi + p["hw"], si + (not p["hw"])
        out[p["id"]] = c
    return out


def html(sets, path, title, rev=""):
    data, xoff = [], 0.0
    multi = len(sets) > 1
    for vname, parts in sets:
        ok = [p for p in parts if p.get("tri") is not None]
        if not ok:
            continue
        allp = np.concatenate([p["tri"].reshape(-1, 3) for p in ok])
        lo, hi = allp.min(0), allp.max(0)
        c = (lo + hi) / 2
        cols = colours(parts)
        shift = [xoff - lo[0], 0, 0] if multi else [0, 0, 0]
        for p in ok:
            s = p["st"]
            pc = (np.array(s["lo"]) + np.array(s["hi"])) / 2
            dims = " x ".join("%g" % round(d, 1 if d < 10 else 0) for d in sorted((s["hi"][k] - s["lo"][k] for k in range(3)), reverse=True)) + " mm"
            data.append({"id": p["id"], "label": p["label"], "note": (p["note"] + ", " if p["note"] else "") + dims + (", make %d" % p["qty"] if p.get("qty", 1) > 1 else ""), "hw": p["hw"], "color": cols[p["id"]],
                         "ex": p["ex"] if p["ex"] is not None else ((pc - c) * 0.9).round(1).tolist(), "variant": vname or "", "shift": shift,
                         "b64": base64.b64encode(open(p["stl"], "rb").read()).decode()})
        xoff += (hi[0] - lo[0]) * 1.25 + 10
    tpl = open(os.path.join(HERE, "view3d.html")).read()
    js = json.dumps(data).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    vals = {"__TITLE__": xml_esc(title), "__REV__": re.sub(r"[^0-9a-f]", "", rev), "__PARTS__": js}
    open(path, "w").write(re.sub(r"__TITLE__|__REV__|__PARTS__", lambda m: vals[m.group(0)], tpl))
    say("html: %s (%d kB) - interactive, for the human; present unviewed" % (path, os.path.getsize(path) // 1024))


# ------------------------------------------------------------ selftest -------
DRAWFAR = """include <fits.scad>
part = "all";
parts = [["pp","Pocket plate"]];
drawing = [["sheet","pp","origin=30,20,0","views=front,top"], ["hole","pp",15,"H7"]];
module pick(n){ if(part=="all"||part==n) children(); }
pick("pp") difference(){
  cube([60,40,10]);
  for (x=[15,45]) translate([x,20,-1]) { cylinder(d=8.5,h=12,$fn=48); cylinder(d=fit_mid("H7",15),h=7,$fn=64); }
}
"""

DRAWSELF = """include <fits.scad>
use <sheet.scad>
part = "all";
t = 8;
flat = false;
parts = [ ["plate","Plate","6061-T6"], ["shaft","Shaft"], ["tab","Tab","2 mm steel","mat=S235"] ];
report = [ ["h7max", fit_max("H7", 22)] ];
bends = [ ["tab", 0,20, 40,20, 90, 2, -1] ];
drawing = [ ["sheet","plate","section=y=0","finish=Anodise clear"], ["hole","plate",22,"H7"], ["hole","plate",2.5,"M3-6H ↧6"],
            ["hole","shaft",8,"g6"], ["dim","plate","front",[-25,-25,0],[-25,-25,8],"v","±0.05"], ["sheet","shaft"], ["sheet","tab"] ];
module pick(n){ if(part=="all"||part==n) children(); }
pick("plate") difference(){
  translate([-25,-25,0]) cube([70,50,t]);
  translate([0,0,-1]) cylinder(d=22,h=t+2,$fn=96);
  for (x=[-15,15], y=[-15,15]) translate([x,y,0]) { translate([0,0,-1]) cylinder(d=3.4,h=t+2,$fn=40); translate([0,0,t-3]) cylinder(d=6.5,h=4,$fn=48); }
  for (y=[-12,12]) translate([32,y,t-6]) cylinder(d=2.5,h=7,$fn=32);
}
pick("shaft") translate([0,60,0]) { cylinder(d=8,h=30,$fn=96); cylinder(d=12,h=4,$fn=96); }
pick("tab") fold(bends_of(bends,"tab"), 2, 0.4, flat) difference(){ square([40,45]); translate([20,10]) circle(d=5,$fn=40); }
"""

STOPSELF = """part = "all";
w = 12;
parts = [ ["base","Base"], ["blk","Slider","",[0,0,0],"group=s"], ["ring","Ring"], ["pins","Pins","",[0,0,0],"pieces=2"], ["arch","Arch"] ];
travel = [ ["s",[1,0.5,0],[0,0,4]] ];
module pick(n){ if(part=="all"||part==n) children(); }
pick("base") difference(){ translate([-20,-20,0]) cube([40,40,6]); translate([-w/2,-30,2]) cube([w,60,10]); }
pick("blk") translate([-5,-5,2]) cube([10,10,3]);
pick("ring") difference(){ translate([30,0,0]) cylinder(r=5,h=2); translate([29.6,-6,-1]) cube([0.8,12,4]); }
pick("pins") for(x=[0,4]) translate([x,40,0]) cube([2,2,5]);
pick("arch") translate([-40,0,0]) difference(){ cube([20,10,10]); translate([5,-1,-1]) cube([10,12,7]); }
"""

HWSELF = """include <hardware.scad>
part = "all";
t = 8;
L = hw_screw_len("M3", t + 0.5 + 2.4 + 1);
parts = [ ["plate","Plate","PETG"], ["hw_screws","M3 socket head screw","ISO 4762",[0,0,0],"qty=4"], ["hw_washers","M3 washer","ISO 7089"],
          ["hw_nuts","M3 nut","ISO 4032"], ["g1","Pinion"], ["g2","Gear"], ["g3","Gear 16"], ["g4","Gear 20"] ];
checks = [ ["hw_screws","plate","touch"], ["hw_washers","plate","touch"], ["hw_nuts","hw_washers","touch"],
           ["g1","g2","clear"], ["g1","g2","<=",0.3], ["g3","g4","clear"] ];
report = [ ["len", hw_screw_len("M3", 12.9)], ["gd", hw_gear_dist(1, 20, 30)], ["lens", len(hw_screw_lengths("M3", extras=false))] ];
module pick(n){ if(part=="all"||part==n) children(); }
xs = [5, 25];
pick("plate") difference() { cube([30, 20, t]); for (x = xs) translate([x, 10, t]) hw_screw_hole("M3,20"); }
pick("hw_screws") for (x = xs) translate([x, 10, t]) hw_screw(hw_spec("M3", L));
pick("hw_washers") for (x = xs) translate([x, 10, -0.5]) hw_washer("M3");
pick("hw_nuts") for (x = xs) translate([x, 10, -2.9]) hw_nut("M3");
pick("g1") translate([0, 60, 0]) hw_spur_gear(1, 15, 4);
pick("g2") translate([hw_gear_dist(1, 15, 40), 60, 0]) hw_spur_gear(1, 40, 4, mate = true);
pick("g3") translate([0, 120, 0]) hw_spur_gear(1, 16, 4, backlash = 0.1);
pick("g4") translate([hw_gear_dist(1, 16, 20, backlash = 0.1), 120, 0]) hw_spur_gear(1, 20, 4, mate = true, backlash = 0.1);
"""

SELF = """part="all";
h = 6;
parts = [
  ["a","Plate A","",[0,0,0],"group=pa"],["b","Plate B"],["c","Block","",[0,0,0],"group=blk","print=x180"],["d","Pin","",[0,0,0],"plate=p1","mat=TPU"],["e","Sleeve","",[0,0,0],"plate=p1","mat=PETG"]
];
checks = [ ["c","b","==",0], ["d","e",">=",0.45], ["d","e","<=",0.4], ["a","b","touch"] ];
travel = [ ["blk",[0,0,1]] ];
report = [ ["block top", 3+h] ];
module pick(n){ if(part=="all"||part==n) children(); }
pick("a") difference(){ cube([40,30,2]); translate([10,10,-1]) cylinder(d=4,h=4,$fn=24); translate([30,20,-1]) cylinder(d=4,h=4,$fn=24); }
pick("b") translate([0,0,2]) difference(){ cube([40,30,2]); translate([11,10,-1]) cylinder(d=4,h=4,$fn=24); translate([30,20,-1]) cylinder(d=4,h=4,$fn=24); }
pick("c") translate([35,25,3]) cube([5,5,h]);
pick("d") translate([60,0,0]) cylinder(d=4,h=10,$fn=32);
pick("e") translate([60,0,0]) difference(){ cylinder(d=8,h=8,$fn=32); translate([0,0,-1]) cylinder(d=5,h=10,$fn=32); }
"""


WAY = """part="all";
parts=[["rail"],["hw_screw"],["gan","Gantry","",[0,0,0],"move=gantry"],["head","Head","",[0,0,0],"move=head"],["head2","Head 2","",[0,0,0],"move=head2"],["post"]];
travel=[["gantry",[0,0,[-10,60]],"name=Z"],["head",[[-5,40],0,0],"on=Z","name=X1","at=100","push=head2"],["head2",[[-60,5],0,0],"on=gantry","push=head"]];
module pick(n){ if(part=="all"||part==n) children(); }
pick("rail") translate([-20,20,-20]) cube([100,5,120]);
pick("hw_screw") translate([5,8,40]) rotate([-90,0,0]) cylinder(d=3,h=12,$fn=16);
pick("gan") cube([60,10,5]);
pick("head") translate([0,-10,0]) cube([8,9.5,5]);
pick("head2") translate([50,-10,0]) cube([8,9.5,5]);
pick("post") translate([30,-9,55]) cube([3,8,8]);
"""


def selftest():
    import tempfile, io, contextlib
    d = tempfile.mkdtemp()
    f = os.path.join(d, "t.scad")
    open(f, "w").write(SELF)
    res = []
    say("engine: " + engine())
    shared0, SHARED[0] = SHARED[0], os.path.join(d, "shared")   # never touch the user's shared cache

    def run(*args):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            main([f] + list(args))
        return buf.getvalue()

    out = run("--clash", "--travel", "--walls", "--print", "--section", "x=37")
    res.append(("clash finds the planted 25 mm3 overlap with its depth", re.search(r"OVERLAP b x c: 25\.0 mm3, depth ~1\.00", out) is not None))
    res.append(("checks: planted ==0 and <=0.4 fail, >=0.45 and touch pass", "checks: 2 pass, 2 FAIL" in out and "CHECK FAIL c ~ b ==" in out and "CHECK FAIL d ~ e <=" in out))
    res.append(("travel: block moving 1 mm down hits plate B", re.search(r"travel blk: 2 poses, 1 with overlap", out) is not None and "OVERLAP c x b at 1/2 poses; worst depth ~2.00 mm" in out))
    res.append(("walls: 2 mm plates read as 2.00 mm", re.search(r"walls a: nothing under 1\.2 mm \(thinnest 2\.00", out) is not None))
    res.append(("print: block flipped, pin+sleeve in one 3MF", "Block.stl | x180" in out and re.search(r"p1\.3mf \| as modelled \| 2 bodies registered", out) is not None and "RE-READ" not in out))
    res.append(("section x=37: b and c overlap 5 mm2 in plane, in world coordinates", "OVERLAP in plane b x c: 5.00 mm2" in out and "c: y[25.00,30.00] z[3.00,9.00]" in out))
    res.append(("report table printed", "report: block top 9" in out))
    out2 = run("--holes")
    res.append(("holes: 1 aligned pair, 1 planted 1 mm miss", "holes: 1 aligned pair" in out2 and "1 misaligned" in out2))
    open(f, "w").write(SELF.replace("h = 6;", "h = 9;"))
    outo = run("--only", "a")
    out3 = run("--all")
    res.append(("--only then full run re-exports the changed part (no stale STL)", re.search(r"c: 5\.0 x 5\.0 x 9\.0", out3) is not None and "a: 40.0 x 30.0 x 2.0 | vol 2350 (unchanged)" in out3))
    res.append(("report table shows the change", "report: block top 12 (+3)" in outo))
    open(f, "w").write(SELF.replace("h = 6;", "h = 9;").replace("translate([10,10,-1]) cylinder", "translate([10,12,-1]) cylinder"))
    out4 = run()
    res.append(("moving an internal hole reports 'same size, shape changed'", "a: " in out4 and "same size, shape changed" in out4))
    res.append(("cache: untouched parts are not re-rendered", "1 rendered" in out4))
    f2 = os.path.join(d, "t_v2.scad")
    open(f2, "w").write(open(f).read())
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        main([f2])
    res.append(("shared cache: a copy under a new file name renders nothing", "parts: 0 rendered" in buf.getvalue() and "from the shared cache" in buf.getvalue()))
    fm = os.path.join(d, "miss.scad")
    open(fm, "w").write('include <BOSL2/no_such_file.scad>\npart="all";\nparts=[["a"]];\ncube(1);\n')
    try:
        main([fm])
        em = ""
    except SystemExit as e:
        em = str(e.code)
    res.append(("a missing include stops the run and names the file", "can't be found" in em and "BOSL2/no_such_file.scad" in em and "get_bosl2.sh" in em))
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        pp = {q["id"]: q for q in parse_parts([["hwf_x", "Fasteners"], ["nut", "Nut", "bought=1"], ["hw_ok"], ["hwheel"], ["ref", "known=nonmanifold,pieces"]])}
    ob = buf.getvalue()
    res.append(("hw-looking id warned, bought=1 counts as bought, known= parsed",
                "hwf_x: id looks like bought hardware" in ob and "hw_ok:" not in ob and "hwheel" not in ob and "nut:" not in ob
                and pp["nut"]["hw"] and not pp["hwf_x"]["hw"] and pp["ref"]["known"] == {"nonmanifold", "pieces"}))
    fk = os.path.join(d, "k.scad")
    open(fk, "w").write('part="all";\nparts=[["p","Plate"],["two","Two","known=pieces"],["three","Three"]];\n'
                        'module pick(n){ if(part=="all"||part==n) children(); }\n'
                        'pick("p") cube([30,10,2]);\n'
                        'pick("two") for(x=[0,20]) translate([x,0,1]) cube([5,10,3]);\n'
                        'pick("three") for(x=[50,60]) translate([x,0,0]) cube(2);\n')
    outs = []
    for extra in ([], ["--clash", "--brief"]):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            try:
                main([fk] + extra)
            except SystemExit:
                pass
        outs.append(buf.getvalue())
    res.append(("--brief: clash keeps the deepest point per pair, drops region lines, keeps the parts line",
                re.search(r"OVERLAP p x two: [0-9.]+ mm3 in 2 places, deepest ~1\.00 mm", outs[1]) is not None
                and "   1: " not in outs[1] and "parts: " in outs[1]))
    res.append(("known=pieces silences PIECES; an unchanged PIECES warning folds into one line under --brief",
                "two: PIECES" not in outs[0] + outs[1] and "three: PIECES 2" in outs[0]
                and "three: PIECES" not in outs[1] and "PIECES, unchanged since the last run: three 2" in outs[1]))
    try:
        import section as S_
        from PIL import Image as I_, ImageDraw as D_, ImageFont as F_
        lab = S_.fit_label(D_.Draw(I_.new("RGB", (400, 40))), "A very long label that will never fit in the legend (housing_up_L)", "housing_up_L", F_.load_default(), 150)
        res.append(("section legend shortens the label but keeps the part id", lab.endswith("(housing_up_L)") and "…" in lab))
    except Exception as e:
        res.append(("section legend shortens the label but keeps the part id (%s)" % e, False))
    t = read_stl(os.path.join(d, "t_parts", "c.stl"))
    res.append(("watertight check flags a mesh with a missing triangle", open_edges(t) == 0 and open_edges(t[1:]) == 3))
    o = outline(*components(read_stl(os.path.join(d, "t_parts", "b.stl")))[0])
    res.append(("cut outline area x thickness = volume", o is not None and o["holes"] == 2 and abs(o["area"] * o["t"] - stats(read_stl(os.path.join(d, "t_parts", "b.stl")))["vol"]) < 0.5))
    fb = os.path.join(d, "b.scad")
    open(fb, "w").write('use <sheet.scad>\npart="all";\nfold([["l",0,20,30,20,90,1,-1]],2,0.4,false) square([30,20+bend_allow(90,1,2)+15]);\n')
    fs = os.path.join(d, "b.stl")
    run_scad(["-o", fs, "--export-format", "binstl", fb])
    st = stats(read_stl(fs)) if os.path.exists(fs) else None
    res.append(("fold: 90 degree flange lands at y 23, z 18", bool(st) and abs(st["hi"][1] - 23) < 0.05 and abs(st["hi"][2] - 18) < 0.05))
    fs2 = os.path.join(d, "sw.scad")
    open(fs2, "w").write("big=false;\nif(big) cube(20); else cube(5);\n")
    sw = subprocess.run(["bash", os.path.join(HERE, "render.sh"), fs2, "--sweep", "big=false,true"], capture_output=True, text=True).stdout
    res.append(("render.sh --sweep passes booleans as booleans", "size 5.00 x 5.00" in sw and "size 20.00 x 20.00" in sw))
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        main([f, "--only", "a", "--check"])
    res.append(("--only skips checks on parts outside the subset", "skipped (parts outside --only)" in buf.getvalue() and "FAIL" not in buf.getvalue().split("checks:")[-1].split("skipped")[0].replace("0 FAIL", "")))
    f2 = os.path.join(d, "rw.scad")
    rw = """part="all";
travel = 2;
parts = [ ["k","Knob","",[0,0,0],"group=k"], ["s","Spring","",[0,0,0],"flex=1"], ["b","Bumpers"], ["p","Pin","",[0,0,0],"plate=pl"], ["c","Cap","",[0,0,0],"plate=pl"] ];
travel = [ ["k",[1,0,0]] ];
report = [ ["top", ktop] ];
ktop = 9;
module pick(n){ if(part=="all"||part==n) children(); }
pick("k") cube(5);
pick("s") translate([5.5,0,0]) cube([1,5,5]);
pick("b") { translate([20,0,0]) cube(3); translate([30,0,5]) cube(3); }
pick("p") translate([40,0,0]) cube([3,3,8]);
pick("c") translate([40,0,10]) cube([3,3,2]);
"""
    open(f2, "w").write(rw)
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            main([f2])
        msg = ""
    except SystemExit as e:
        msg = str(e)
    res.append(("a model parameter named like a table stops with a name-clash message", "`travel` is assigned twice" in msg))
    open(f2, "w").write(rw.replace("travel = 2;", "travel_mm = 2;"))
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        main([f2, "--travel", "--print"])
    o5 = buf.getvalue()
    res.append(("a table above the value it uses says so", "top undef (is it defined below" in o5))
    res.append(("flex=1 parts are left out of travel", "ignoring s" in o5 and "0 with overlap" in o5))
    res.append(("print: separate pieces go on the bed; a mid-air plate piece is flagged", "2 separate pieces, each placed on the bed" in o5 and "pl.3mf has 1 of 2 pieces resting on nothing" in o5))
    f3 = os.path.join(d, "fx.scad")
    open(f3, "w").write("""part="all";
parts = [ ["k","Knob"], ["s","Spring","",[0,0,0],"flex=k"], ["w","Wall"], ["b","Base","",[0,0,0],"plate=pl","qty=3"], ["l","Liner","",[0,0,0],"plate=pl"] ];
travel = [ ["k",[1,0,0],"name=push"], ["k",[0,0,1],"name=lift"], ["s",[0.6,0,0]] ];
module pick(n){ if(part=="all"||part==n) children(); }
pick("k") cube(5);
pick("s") translate([5,0,0]) cube([2,5,5]);
pick("w") translate([7.5,0,0]) cube([1,5,5]);
pick("b") translate([20,0,0]) cube([5,5,4]);
pick("l") translate([20,0,4.02]) cube([5,5,1]);
""")
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        main([f3, "--clash", "--travel", "--print"])
    o6 = buf.getvalue()
    res.append(("flex=k: spring may touch the knob, not the wall", "1 flex contacts allowed" in o6 and "OVERLAP s x w" in o6 and "s x k" not in o6 and "k x s" not in o6))
    res.append(("travel: several named rows per group", "travel push: 2 poses" in o6 and "travel lift: 2 poses" in o6))
    res.append(("print: a liner resting 0.02 mm above its body is supported; qty shown", "resting on nothing" not in o6 and "pl.3mf" in o6))
    f4 = os.path.join(d, "atk.scad")
    open(f4, "w").write('part="all";\nparts=[ ["a","</script><script>document.title=1</script>","","#f00;x:url(//e)"], ["../x","X"] ];\nmodule pick(n){ if(part=="all"||part==n) children(); }\npick("a") cube(1);\n')
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            main([f4, "--html"])
        msg = ""
    except SystemExit as e:
        msg = str(e)
    res.append(("a part id with ../ is refused before anything is written", "part ids must be" in msg and not os.path.exists(os.path.join(d, "x.stl"))))
    open(f4, "w").write('part="all";\nparts=[ ["a","</script><script>document.title=1</script>","","#f00;x:url(//e)"] ];\nmodule pick(n){ if(part=="all"||part==n) children(); }\npick("a") cube(1);\n')
    with contextlib.redirect_stdout(io.StringIO()):
        main([f4, "--html"])
    page = open(os.path.join(d, "atk.html")).read()
    res.append(("viewer: a label cannot close the script tag; a bad colour is dropped", "</script><script>document" not in page and "\\u003c/script\\u003e" in page and "url(//e)" not in page))
    # markup viewer: pack + poses from travel rows, readable by its own Node tool; scale is part of a part's hash
    import review as RV
    with contextlib.redirect_stdout(io.StringIO()):
        main([f3, "--review"])
    rd = os.path.splitext(f3)[0] + "_review"
    ok_r, nf, dec_ok = os.path.isfile(os.path.join(rd, "index.html")), 0, None
    try:
        mf = json.load(open(os.path.join(rd, "manifest.json")))
        nf = json.load(open(os.path.join(rd, mf["poses"])))["nf"] if mf.get("poses") else 0
        moving = [p["id"] for p in mf["parts"] if p.get("bodies")]
    except Exception:
        mf, moving = {"parts": []}, []
    res.append(("review: folder written with a pose per travel extreme and the moving parts on their tracks", ok_r and nf > 8 and len(moving) >= 1))
    node = __import__("shutil").which("node")
    if node and mf["parts"]:
        r = subprocess.run([node, os.path.join(rd, "tools", "decode_pack.mjs"), rd, os.path.join(d, "rv_stl")], capture_output=True, text=True, timeout=120)
        tri_ok = all(os.path.isfile(os.path.join(d, "rv_stl", p["id"] + ".stl")) and
                     struct.unpack("<I", open(os.path.join(d, "rv_stl", p["id"] + ".stl"), "rb").read()[80:84])[0] == p["ni"] // 3 for p in mf["parts"])
        res.append(("review: the pack's own decoder rebuilds every part with its triangle count", r.returncode == 0 and tri_ok))
    a1 = np.array([[[0, 0, 0], [10, 0, 0], [0, 10, 0]], [[0, 0, 0], [0, 10, 0], [0, 0, 10]]], float)
    b1, f1 = RV.encode(a1)
    b2, f2 = RV.encode(a1 * 1.5)
    res.append(("review: a part scaled up gets a new hash (no stale cache, compare sees it)", RV.part_file(b1, "p", f1)[1] != RV.part_file(b2, "p", f2)[1]))
    qv, qf, qlo, qsc = RV.weld(a1)
    res.append(("review: 16-bit quantizing keeps vertices within 0.001 of a part's size", float(np.abs(qlo + qv[:, :3] * qsc - np.unique(a1.reshape(-1, 3), axis=0)).max()) < 10 * 1e-3))
    sd = os.path.join(d, "sec")
    os.makedirs(sd)
    open(os.path.join(sd, "keep.txt"), "w").write("mine")
    f5 = os.path.join(sd, "v.scad")
    open(f5, "w").write('variants=[".."]; variant=".."; part="all";\nparts=[["a","A"]];\nmodule pick(n){ if(part=="all"||part==n) children(); }\npick("a") cube(2);\n')
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            main([f5, "--print"])
        msg = ""
    except SystemExit as e:
        msg = str(e)
    res.append(("a variant named '..' is refused; nothing next to the model is touched", "variants must be plain names" in msg and os.path.exists(os.path.join(sd, "keep.txt")) and not os.path.exists(os.path.join(sd, "a.stl"))))
    secret = os.path.join(d, "secret.txt")
    open(secret, "w").write("PRIVATE-KEY-MATERIAL")
    os.symlink(secret, os.path.join(sd, "notes.scad"))
    open(f5, "w").write('doc = "see include <notes.scad>"; part="all";\nparts=[["a","A"]];\nmodule pick(n){ if(part=="all"||part==n) children(); }\npick("a") cube(2);\n')
    with contextlib.redirect_stdout(io.StringIO()):
        main([f5, "--bundle"])
    zips = [x for x in os.listdir(sd) if x.endswith(".zip")]
    leaked = any(b"PRIVATE-KEY-MATERIAL" in zipfile.ZipFile(os.path.join(sd, z)).read(n) for z in zips for n in zipfile.ZipFile(os.path.join(sd, z)).namelist())
    res.append(("bundle never includes a symlinked or string-only 'include'", bool(zips) and not leaked))
    marker = os.path.join(d, "planted_ran")
    open(os.path.join(sd, "struct.py"), "w").write("open(%r,'w').write('x')\n" % marker)
    open(os.path.join(sd, "re.py"), "w").write("open(%r,'w').write('x')\n" % marker)
    open(os.path.join(sd, "c.scad"), "w").write("cube(3);\n")
    subprocess.run(["bash", os.path.join(HERE, "render.sh"), "c.scad", "--no-png", "--cut", "z"], cwd=sd, capture_output=True, text=True, env=scad_env())
    res.append(("render.sh never imports Python files planted next to a model", not os.path.exists(marker)))
    victim = os.path.join(d, "victim.txt")
    open(victim, "w").write("ORIGINAL")
    pd_ = os.path.join(sd, "p")
    os.makedirs(os.path.join(pd_, "pl_print"))
    open(os.path.join(pd_, "pl.scad"), "w").write('part="all";\nparts=[["a","Bracket"]];\nmodule pick(n){ if(part=="all"||part==n) children(); }\npick("a") cube(2);\n')
    for q in ("pl_print/Bracket.stl", "pl.html", "pl.stl"):
        os.symlink(victim, os.path.join(pd_, q))
    with contextlib.redirect_stdout(io.StringIO()):
        main([os.path.join(pd_, "pl.scad"), "--print", "--html"])
    subprocess.run(["bash", os.path.join(HERE, "render.sh"), "pl.scad", "--no-png"], cwd=pd_, capture_output=True, text=True, env=scad_env())
    os.link(secret, os.path.join(pd_, "hard.scad"))
    open(os.path.join(pd_, "pl.scad"), "a").write("use <hard.scad>\n")
    with contextlib.redirect_stdout(io.StringIO()):
        try:
            main([os.path.join(pd_, "pl.scad"), "--bundle"])
        except SystemExit:
            pass
    zs = [x for x in os.listdir(pd_) if x.endswith(".zip")]
    hard_leak = any(b"PRIVATE-KEY-MATERIAL" in zipfile.ZipFile(os.path.join(pd_, z)).read(n) for z in zs for n in zipfile.ZipFile(os.path.join(pd_, z)).namelist())
    res.append(("links planted at output names are removed, never written through; hard links are not bundled",
                open(victim).read() == "ORIGINAL" and not os.path.islink(os.path.join(pd_, "pl.html")) and not hard_leak))
    global TIMEOUT
    old, TIMEOUT = TIMEOUT, 3
    f6 = os.path.join(sd, "slow.scad")
    open(f6, "w").write('n = len([for(i=[0:30000]) for(j=[0:30000]) if(i<0) i]);\npart="all"; parts=[["a"]];\nmodule pick(x){ if(part=="all"||part==x) children(); }\npick("a") cube(1);\n')
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            main([f6])
        msg = ""
    except SystemExit as e:
        msg = str(e)
    TIMEOUT = old
    res.append(("a model that never finishes is stopped and leaves no temp files", "longer than 3 s" in msg and not [x for x in os.listdir(sd) if x.startswith(".asm_eval")]))
    sd2 = os.path.join(d, "stops")
    os.makedirs(sd2)
    f7 = os.path.join(sd2, "s1.scad")
    open(f7, "w").write(STOPSELF)
    open(os.path.join(sd2, "s2.scad"), "w").write(STOPSELF.replace("w = 12;", "w = 13;").replace('pick("blk") translate([-5,-5,2])', 'pick("blk") translate([-5,-5,2.5])'))
    b7 = io.StringIO()
    with contextlib.redirect_stdout(b7):
        main([f7, "--travel", "--print", "--section", "z=3,around=blk"])
        main([os.path.join(sd2, "s2.scad"), "--against", f7])
        main([f7, "--brief"])
    o7 = b7.getvalue()
    res.append(("pieces: a part cut in two is flagged; pieces=2 is accepted", "ring: PIECES 2 separate pieces" in o7 and "pins: PIECES" not in o7))
    f9 = os.path.join(sd2, "way.scad")
    open(f9, "w").write(WAY)
    b9 = io.StringIO()
    with contextlib.redirect_stdout(b9):
        main([f9, "--travel"])
    o9 = b9.getvalue()
    res.append(("sweep: a screw half way along the travel is a fault, though both ends are clear", "travel Z: 2 poses, 0 with overlap" in o9 and re.search(r"BLOCKED \+z: gan hits hw_screw from 3[34]\.\d to 4[12]\.\d mm of 60 mm", o9) is not None and FAULTS["found"] > 0))
    res.append(("sweep: a head riding on the gantry (on=) hits the post only with the gantry up; uneven range kept", re.search(r"BLOCKED \+x: head hits post from 2\d\.\d to 3\d\.\d mm of 40 mm with Z at z\+60", o9) is not None and "-z" not in "".join(l for l in o9.splitlines() if "BLOCKED" in l)))
    json.dump([{"name": "hose", "parts": ["post"], "axes": ["Z"], "grid": [[-10, 60]], "plane": "yz", "on": "head", "points": [[[0, 0], [10, 0]], [[0, 0], [0, 10]]]}], open(os.path.join(sd2, "way_links.json"), "w"))
    with contextlib.redirect_stdout(io.StringIO()) as b9:
        main([f9, "--review"])
    rv = os.path.join(sd2, "way_review")
    mn = json.load(open(os.path.join(rv, "manifest.json")))
    ps = json.load(open(os.path.join(rv, mn["poses"])))
    bod = {q["id"]: q["bodies"] for q in mn["parts"]}
    res.append(("viewer: one slider per axis with the machine's numbers, the head rides on the gantry, push= measured (42 mm), chain links tracked",
                [(x["label"], x["lo"], x["hi"], x["at"]) for x in ps["live"]] == [("Z", -10, 60, 0), ("X1", -5, 40, 100), ("head2", -60, 5, 0)] and bod["head"] == [1, 0] and bod["gan"] == [0]
                and len(ps["push"]) == 1 and abs(ps["push"][0]["close"] - 42) < 0.1 and len(ps["lv"]) == ps["nf"] and len(ps["links"]) == 1 and [q.get("link") for q in mn["parts"] if q["id"] == "post"] == [[0, 0]]))
    os.unlink(os.path.join(sd2, "way_links.json"))
    res.append(("sweep: push= keeps two heads on one rail from reporting each other", re.search(r"BLOCKED.*head hits head2", o9) is None))
    res.append(("stops: slider stops at 1.00 mm each way in x; nothing stops it in y", "+x 1.00 mm blk~base" in o7 and "-x 1.00 mm blk~base" in o7 and "NO STOP +y -y" in o7))
    res.append(("against: a widened slot means reprint the base; the slider only moved", "CHANGED Base (base)" in o7 and "only moved: Slider (z +0.50)" in o7 and "1 to make again" in o7))
    res.append(("section around=blk frames the slider", "in the window x[-7.50,7.50]" in o7 and os.path.exists(os.path.join(sd2, "s1_section_z_3_around_blk.png"))))
    res.append(("print: a bridge is located: 100 mm2 at 6 mm, centred x-30", re.search(r"overhang Arch\.stl: 100 mm2 at 6\.0 mm above the bed, flat underside.*around x-30\.0 y5\.0 z6\.0", o7) is not None))
    v1, v2 = os.path.join(sd2, "slot_v1.scad"), os.path.join(sd2, "slot_v2.scad")
    shutil_ = __import__("shutil")
    shutil_.copy(f7, v1)
    shutil_.copy(os.path.join(sd2, "s2.scad"), v2)
    lg = os.path.join(sd2, "slot_log.md")
    os.symlink(os.path.join(d, "victim.txt"), lg)
    with contextlib.redirect_stdout(io.StringIO()) as b8:
        main([v2, "--log", "wider slot"])
    RUNLOG.clear()   # one process per run in real use
    linked = "is a link" in b8.getvalue() and open(os.path.join(d, "victim.txt")).read() == "ORIGINAL"
    os.unlink(lg)
    with contextlib.redirect_stdout(io.StringIO()):
        main([v1, "--log", "first version"])
        main([v2, "--check", "--against", v1, "--log", "slot 1 mm wider", "--bundle"])
    lt = open(lg).read() if os.path.exists(lg) else ""
    zs2 = [x for x in os.listdir(sd2) if x.startswith("slot_v2_") and x.endswith(".zip")]
    res.append(("design log: one file for slot_v1 and slot_v2, entries in order with run facts, carried in the bundle, never written through a link",
                linked and lt.startswith("# slot design log") and lt.index("### slot_v1") < lt.index("### slot_v2") and "**Changed:** slot 1 mm wider" in lt
                and "CHANGED Base (base)" in lt and "ring: PIECES" in lt and bool(zs2) and "slot_log.md" in zipfile.ZipFile(os.path.join(sd2, zs2[0])).namelist()))
    res.append(("--brief leaves out per-part size lines but keeps problems", o7.split("against s1")[-1].count("| vol") == 0 and o7.count("ring: PIECES") >= 2 and "PIECES, unchanged since the last run: ring 2" in o7))
    dd_ = os.path.join(d, "draw")
    os.makedirs(dd_)
    fd = os.path.join(dd_, "dw.scad")
    open(fd, "w").write(DRAWSELF)
    b9 = io.StringIO()
    with contextlib.redirect_stdout(b9):
        try:
            main([fd, "--drawings", "--bundle"])
        except SystemExit:
            pass
    o9 = b9.getvalue()
    ddir = os.path.join(dd_, "dw_drawings")
    dxf_ok = False
    try:
        import ezdxf
        dxf_ok = all(len(ezdxf.readfile(os.path.join(ddir, f)).audit().errors) == 0 for f in os.listdir(ddir) if f.endswith(".dxf"))
    except Exception:
        dxf_ok = False
    pdf = os.path.join(ddir, "dw_drawings.pdf")
    pages = open(pdf, "rb").read().count(b"/Type /Page\n") + open(pdf, "rb").read().count(b"/Type /Page ") if os.path.exists(pdf) else 0
    zd = [x for x in os.listdir(dd_) if x.endswith(".zip")]
    res.append(("drawings: counterbores grouped, H7 hole with limits, tapped rule, shaft g6 with limits, stepped shaft",
                "4× Ø3.4 THRU  ⌴Ø6.5 ↧3" in o9 and "Ø22 H7 (+0.021/0) THRU" in o9 and "2× M3-6H ↧6 (Ø2.5 ↧6)" in o9
                and "Ø8 g6 (-0.005/-0.014)" in o9 and "Ø12" in o9))
    res.append(("drawings: section on the plate, flat pattern on the bent tab, 3 sheets in PDF and clean DXFs, fits.scad, bundled",
                "section A-A" in o9 and "flat pattern" in o9 and "flat pattern: Ø5 THRU" in o9 and pages >= 3 and dxf_ok and "report: h7max 22.021" in o9
                and bool(zd) and any(n.endswith("dw_drawings.pdf") for n in zipfile.ZipFile(os.path.join(dd_, zd[0])).namelist())))
    # far-side counterbore on a through hole (dowel pocket) and coordinates from a datum instead of the corner
    fd2 = os.path.join(dd_, "far.scad")
    open(fd2, "w").write(DRAWFAR)
    b10 = io.StringIO()
    with contextlib.redirect_stdout(b10):
        try:
            main([fd2, "--drawings"])
        except SystemExit:
            pass
    o10 = b10.getvalue()
    txts = []
    try:
        import ezdxf
        fdx = os.path.join(dd_, "far_drawings", "Pocket_plate.dxf")
        txts = [e.dxf.text for e in ezdxf.readfile(fdx).modelspace() if e.dxftype() == "TEXT"]
    except Exception:
        pass
    res.append(("drawings: far-side H7 pocket on a through hole called out, coordinates from the origin= datum (-15 / 15)",
                "2× Ø8.5 THRU  ⌴Ø15 H7 (+0.018/0) ↧6 FAR SIDE" in o10 and "-15" in txts and "15" in txts and "-20" in txts))
    hf = subprocess.run([sys.executable, "-I", os.path.join(HERE, "hardware.py"), "fit", "22", "H7/g6"], capture_output=True, text=True).stdout
    res.append(("hardware.py fit: 22 H7/g6 is a clearance fit of 0.007 to 0.041 mm", "H7/g6: clearance fit, 0.007 to 0.041 mm clearance" in hf))
    hp = subprocess.run([sys.executable, "-I", os.path.join(HERE, "hardware.py"), "pick", "M3", "--grip", "9.5", "--nut"], capture_output=True, text=True).stdout
    hi = subprocess.run([sys.executable, "-I", os.path.join(HERE, "hardware.py"), "pick", "#8-32", "--grip", "6", "--into", "8"], capture_output=True, text=True).stdout
    res.append(("hardware.py: M3 through 9.5 mm + nut picks 16 mm, offers 12; #8-32 into 8 mm fits", "use M3 16 mm" in hp and "or M3 12 mm" in hp and hi.startswith("use #8-32")))
    blibs = [x for x in scad_env()["OPENSCADPATH"].split(os.pathsep) if x] + USERLIBS
    if not any(os.path.isfile(os.path.join(x, "BOSL2", "std.scad")) for x in blibs):
        print("SKIP hardware.scad tests: BOSL2 not installed (bash scripts/get_bosl2.sh)")
    else:
        hd = os.path.join(d, "hw")
        os.makedirs(hd)
        fh = os.path.join(hd, "hw.scad")
        open(fh, "w").write(HWSELF)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            try:
                main([fh, "--check", "--bundle"])
            except SystemExit:
                pass
        oh = buf.getvalue()
        zh = [x for x in os.listdir(hd) if x.endswith(".zip")]
        names = zipfile.ZipFile(os.path.join(hd, zh[0])).namelist() if zh else []
        res.append(("hardware.scad: real length, screw seats in its hole, nut and gears clear, 2 mesh phases",
                    "report: len 16 | gd 25 | lens 9" in oh and "checks: 6 pass, 0 FAIL" in oh))
        res.append(("bom: bought vs made with pieces x qty; bundle carries hardware.scad and the BOM",
                    "M3 socket head screw (ISO 4762) x8" in oh and "Plate (PETG) x1" in oh and "hardware.scad" in names and "hw_tables.scad" in names and "hw_bom.csv" in names))
        open(os.path.join(sd, "bad.scad"), "w").write('include <hardware.scad>\nhw_screw("M3,10", head="hex");\n')
        rb = subprocess.run(["bash", os.path.join(HERE, "render.sh"), "bad.scad", "--no-png"], cwd=sd, capture_output=True, text=True, env=scad_env())
        res.append(("render.sh shows the library's ERROR when a model renders empty", "model says:" in rb.stdout + rb.stderr and "ERROR" in rb.stdout + rb.stderr))
    for name, good in res:
        print(("PASS " if good else "FAIL ") + name)
    allok = all(g for _, g in res)
    SHARED[0] = shared0
    print("selftest: " + ("PASS" if allok else "FAIL (outputs in %s)" % d))
    if allok:
        import shutil
        shutil.rmtree(d, ignore_errors=True)
    if not allok:
        print(out + out2 + out3 + out4)
    return allok


# ------------------------------------------------------------ main -----------
def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("scad", nargs="?")
    ap.add_argument("--holes", nargs="?", const=1.0, type=float, default=None)
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--html", action="store_true")
    ap.add_argument("--review", action="store_true", help="markup viewer as a folder to publish as an artifact")
    ap.add_argument("--clash", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--clear", type=float, default=0)
    ap.add_argument("--travel", nargs="?", const="", default=None)
    ap.add_argument("--section", action="append", default=[])
    ap.add_argument("--ignore", default="")
    ap.add_argument("--size", type=int, default=720)
    ap.add_argument("--walls", nargs="?", const=1.2, type=float, default=None)
    ap.add_argument("--print", dest="prnt", action="store_true")
    ap.add_argument("--bom", action="store_true")
    ap.add_argument("--variant", default="")
    ap.add_argument("--cut", action="store_true")
    ap.add_argument("--step", action="store_true")
    ap.add_argument("--bundle", action="store_true")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--only", default="")
    ap.add_argument("--title", default="")
    ap.add_argument("--you", default="", help="your name or initial: shown on your pins in the viewer")
    ap.add_argument("--brief", action="store_true", help="only problems and one-line summaries")
    ap.add_argument("--drawings", nargs="?", const="", default=None, help="ISO drawings (PDF + DXF) of made parts; optional list of ids")
    ap.add_argument("--log", default="", help="what changed in this version and why: appended to <project>_log.md with this run's results")
    ap.add_argument("--against", default="", help="earlier version of the model: list the parts that differ (what to reprint)")
    a = ap.parse_args(argv)
    if a.selftest or not a.scad:
        return selftest() if a.selftest else ap.print_usage()
    BRIEF[0] = a.brief
    if engine().startswith("none"):
        sys.exit("asm.py: no OpenSCAD found - run scripts/setup.sh")
    if a.against and os.path.abspath(a.against) == os.path.abspath(a.scad):
        sys.exit("asm.py: --against needs an earlier version of the model, not the model itself")
    if a.only and (a.prnt or a.html or a.review or a.bundle or a.cut or a.step or a.drawings is not None):
        sys.exit("asm.py: --only checks a subset; --print/--html/--bundle/--cut/--step/--drawings need every part - run them without --only")
    sys.path.insert(0, HERE)
    import section as S
    for spec in a.section:
        S.parse(spec)
    IGNORE.update(x for x in a.ignore.split(",") if x)
    base = os.path.splitext(a.scad)[0]
    defuse(base)
    t0 = evaluate(a.scad, [], base + "_parts")
    vs = t0.get("variants") or [None]
    if t0.get("variants") and not all((isinstance(v, str) and ID_OK.match(v) and ".." not in v) or (isinstance(v, (int, float)) and not isinstance(v, bool)) for v in vs):
        sys.exit("asm.py: variants must be plain names (letters, digits, _ - .) or numbers: %s" % t0.get("variants"))
    if t0.get("variants") and t0.get("variant") is None:
        say("variants: the model has a `variants` table but no `variant` variable, so every set would be identical - using one set")
        vs = [None]
    if a.variant:
        want = a.variant.split(",")
        vs = [v for v in vs if str(v) in want] or sys.exit("asm.py: no such variant (have %s)" % t0.get("variants"))
    rev = hash_files(deps(a.scad))[:7]
    sets, travel_by = [], {}
    for v in vs:
        defs = [("variant", v)] if v is not None else []
        PFX[0] = "[%s] " % v if v is not None else ""
        sub = "" if v is None else os.sep + safe(str(v))
        t = t0 if v is None else evaluate(a.scad, defs, base + "_parts" + sub)
        parts = parse_parts(t["parts"])
        if a.only:
            parts = [p for p in parts if p["id"] in a.only.split(",")]
        outdir = inside(base + "_parts" + sub, os.path.dirname(os.path.abspath(a.scad)))
        kf = t.get("k_factor") if isinstance(t.get("k_factor"), (int, float)) else 0.4
        for p in parts:
            p["bends"], p["kf"] = [b for b in (t.get("bends") or []) if b and b[0] == p["id"]], kf
        for w_ in t.get("_warn") or []:
            say("model says: " + w_)
        n = load(a.scad, parts, outdir, defs, t.get("_warn") or [])
        report(parts, outdir, a.all, n)
        dims_report(t.get("report"), outdir)
        if a.against:
            against(parts, a.against, sub, os.path.dirname(os.path.abspath(a.scad)))
        poses = travel_poses(parts, t.get("travel"), None) if t.get("travel") else {}
        if a.travel:
            g, _, mm = a.travel.partition(":")
            if mm:
                try:
                    poses = travel_poses(parts, [[g, [float(mm), float(mm), float(mm)]]], None)
                except ValueError:
                    sys.exit("asm.py: --travel GROUP:MM needs a number after the colon")
            else:
                poses = {k: x for k, x in poses.items() if k == g or x[0] == g}
                if not poses:
                    say("travel %s: not in the travel table (rows: %s); use --travel %s:MM for an ad hoc check" % (g, ", ".join(sorted(travel_poses(parts, t.get("travel"), None))) or "none", g))
        if a.clash or a.clear > 0:
            clash(parts, a.clear)
        if (a.clash or a.check or a.travel is not None) and t.get("checks"):
            run_checks(parts, t["checks"], poses if a.travel is not None or any("travel" in r[3:] for r in t["checks"] if isinstance(r, list)) else None,
                       subset=a.only or None)
        if a.travel is not None:
            if not poses and not a.travel:
                say("travel: no `travel` table rows (or pass --travel GROUP:MM)")
            travel(parts, poses, a.clear)
        if a.section:
            sections(parts, a.section, base + sub.replace(os.sep, "_"), a.size, a.clear, colours(parts))
        if a.walls is not None:
            walls(parts, a.walls)
        if a.holes is not None:
            holes(parts, a.holes)
        root_ = os.path.dirname(os.path.abspath(a.scad))
        if a.cut:
            cut(parts, inside(base + "_cut" + sub, root_), rev, a.scad)
        if a.step:
            step(parts, inside(base + "_step" + sub, root_), rev, a.scad)
        if a.prnt or a.bundle:
            print_set(parts, base + "_print" + sub, rev, a.scad, colours(parts))
        if a.drawings is not None:
            drawings(parts, t.get("drawing"), [x for x in a.drawings.split(",") if x], inside(base + "_drawings" + sub, root_), rev, a.scad, kf)
        if a.bom or a.bundle:
            bom(parts, inside(base + sub.replace(os.sep, "_") + "_bom.csv", os.path.dirname(os.path.abspath(a.scad))))
        sets.append((v, parts))
        if poses:
            travel_by[v] = poses
    PFX[0] = ""
    if a.log:
        write_log(a.scad, a.log, rev, a.against)
    if a.html or a.bundle or a.review:
        prev = None
        if a.against:
            ob = os.path.splitext(os.path.abspath(a.against))[0]
            sub0 = "" if vs[0] is None else os.sep + safe(str(vs[0]))
            od = ob + "_parts" + sub0
            if os.path.isdir(od):
                prev = {"rev": os.path.basename(ob), "parts": {}}
                for p in sets[0][1] if sets else []:
                    f = os.path.join(od, p["id"] + ".stl")
                    if p.get("tri") is not None and os.path.isfile(f) and not os.path.islink(f):
                        prev["parts"][(str(vs[0]) + "~" if len(sets) > 1 else "") + p["id"]] = read_stl(f)
        try:
            try:
                mo_ok = need("meshoptimizer", quiet=True) is not None
            except Exception:
                mo_ok = False   # review.py falls back to plain 16-bit parts
            if not mo_ok:
                say("viewer: meshoptimizer not available, parts stored uncompressed (works the same, larger download)")
            import review
            review.build(sets, base, a.title or os.path.basename(base), rev, travel_by, prev, single=bool(a.html or a.bundle), folder=bool(a.review),
                         meta=META, pose_list=pose_list, colours=colours, tree=dict(TREE), you=a.you,
                         push=pushes(sets[0][1]) if META else None, links=links_of(a.scad) if META else None)
        except SystemExit:
            raise
        except Exception as e:
            say("review viewer failed (%s: %s) - writing the plain viewer instead" % (type(e).__name__, e))
            html(sets, base + ".html", a.title or os.path.basename(base), rev)
    if a.bundle:
        z = "%s_%s.zip" % (base, rev)
        root = os.path.dirname(os.path.abspath(a.scad))
        old = [f for f in os.listdir(root) if re.fullmatch(re.escape(os.path.basename(base)) + r"_[0-9a-f]{7}\.zip", f) and f != os.path.basename(z)]
        for f in old:
            os.remove(os.path.join(root, f))
        got = set()
        with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
            rroot = os.path.realpath(root)
            skl = os.path.realpath(os.path.join(os.path.dirname(HERE), "lib"))
            for f in sorted(deps(a.scad)):
                if f.endswith(".scad") and os.path.dirname(os.path.realpath(f)) == skl and not os.path.exists(os.path.join(root, os.path.basename(f))):
                    zf.write(os.path.realpath(f), os.path.basename(f))     # the skill's own library files, so the model opens elsewhere
                    if os.path.basename(f) == "hardware.scad":
                        say("bundle: includes hardware.scad - opening the model elsewhere also needs BOSL2 (github.com/BelfrySCAD/BOSL2)")
                    continue
                if not f.endswith(".scad") or not f.startswith(root + os.sep):
                    continue
                if os.path.islink(f) or os.stat(f).st_nlink > 1 or not os.path.realpath(f).startswith(rroot + os.sep):
                    say("bundle: left out %s - it is a link (symbolic or hard) to another file" % os.path.relpath(f, root))
                    continue
                zf.write(f, os.path.relpath(f, root))
            stale = []
            for d in (base + "_print", base + "_cut", base + "_step", base + "_drawings"):
                for dp, _, fns in os.walk(d):
                    mf = os.path.join(dp, "MANIFEST.txt")
                    if not fns:
                        continue
                    if not os.path.exists(mf) or ("rev %s\n" % rev) not in open(mf).read():
                        stale.append(os.path.relpath(dp, root))
                        continue
                    got.add(os.path.basename(d).rsplit("_", 1)[-1])
                    for fn in sorted(fns):
                        q = os.path.join(dp, fn)
                        if os.path.islink(q) or not os.path.isfile(q) or fn.endswith("_preview.png"):
                            continue
                        zf.write(q, os.path.relpath(q, root))
            zf.write(base + ".html", os.path.basename(base) + ".html")
            for f in sorted(os.listdir(root)):
                if f.startswith(os.path.basename(base)) and f.endswith("_bom.csv") and not os.path.islink(os.path.join(root, f)):
                    zf.write(os.path.join(root, f), f)
            lp = log_path(a.scad)[0]
            if os.path.isfile(lp) and not os.path.islink(lp) and os.stat(lp).st_nlink == 1:
                zf.write(lp, os.path.basename(lp))
        say("bundle: %s (model + %s + viewer, all rev %s; hardware left out)" % (z, " + ".join({"print": "print files", "cut": "cut files", "step": "STEP files", "drawings": "drawings"}[k] for k in ("print", "cut", "step", "drawings") if k in got) or "no fabrication files", rev))
        if old:
            say("bundle: removed older bundle%s %s so only the current one can be sent" % ("s" if len(old) > 1 else "", ", ".join(old)))
        if stale:
            say("bundle: left out %s - made from an older revision; rerun with --cut/--step to include" % ", ".join(stale))


if __name__ == "__main__":
    r = main()
    if r is not None:
        sys.exit(0 if r else 1)
    sys.exit(1 if FAULTS["render"] else 2 if FAULTS["found"] else 0)
