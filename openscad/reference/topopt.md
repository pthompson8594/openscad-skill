# Lightening a part: topology optimization (`topopt.py`)

Removes the plastic that carries little load from a printed part, for a target share of its volume, and keeps it
printable with no supports. The optimizer only proposes a shape: OpenSCAD intersects it with the exact part, so
every bore, groove, seat and bolt face stays exactly as modelled.

**Use it** for a stiff, load-carrying printed part that is heavier or slower to print than it needs to be
(brackets, housings, mounts, arms), once its interfaces are settled. **Don't** for parts sized by something other
than stiffness (thin walls set by the nozzle, a snap fit, a cosmetic cover), parts whose loads you can't name, or
parts that will still change: optimize last.

`S=<skill>/scripts`; run as `python3 -I $S/topopt.py CMD`. First run pip-installs numpy, scipy, trimesh,
scikit-image, pyamg, rtree and shapely. `python3 -I $S/topopt.py --selftest` must end `selftest: PASS` (~30 s).

## Workflow

1. **Domain:** render the current part as the most material it may have: `bash $S/render.sh part.scad --no-png`
   (an assembly part: its STL from `asm.py`). Same coordinates as the model; it must be watertight. Holes in it stay
   holes. Fill in any lightening pockets first if the optimizer may use that space.
2. **Print direction:** the axis that points up on the bed, in model coordinates: `+z` (prints as modelled), `-z`
   (upside down, e.g. a deck on the bed), `±x`, `±y`. It is the `print=` tag's direction, read in the model's frame.
   `none` = no overhang rule (machined parts, or support is fine).
3. **Spec:** `topopt.py init part.stl --out spec.json --dir=+z` prints the bounds and writes a starter spec with
   EXAMPLE regions; replace them. Every region is in model mm (table below).
   - `keep`: what must stay solid: bearing sleeves, bolt bosses with their head seats, nut slots with 2–4 mm round
     them, faces that mate. Give each kept block a **45° skirt or keel** (`cone`, `hull`) down toward whatever holds it
     up when printed, or the block floats over removed material and prints a flat ceiling. With
     `"keep_needs_support": true` the kept regions obey the 45° rule too, so the optimizer builds material under them.
     Exact keep shapes are easiest as an STL: draw a `keep()` module, render it, `{"type":"stl","file":"keep.stl"}`,
     and reuse the same module in step 5.
   - `void`: space that must stay empty (a tool path, a cable run, a moving part's sweep).
   - `fixed`: where the part is held: every voxel node inside is held in x, y and z. Bearing bore surfaces, a foot's
     face on the base plate, a bolted pad. A region must be at least one voxel (`h`) thick across the surface, e.g. a
     bore of radius 6 with h 1.5: `"r":[5,7.6]`.
   - `loads`: one entry per way the part is loaded: `name`, `region`, `force` [Fx,Fy,Fz] N (spread evenly over the
     nodes in the region), `weight` (its share of the objective; 1 for the main case, 0.5 for secondary). A torque or
     a load shared by several screws: `"parts":[{"region":[..],"force":[..]}, ..]` instead of one region and force.
     **List every way the part is loaded**: the optimizer removes whatever a missing case needed. Size loads at
     several times the real ones (5–10× is usual) and say what the real ones are.
   - `material`: `E` MPa, `nu` (PLA ~3000, PETG ~2000, ASA ~2000, CF-filled 3000–4000 in plane; nu 0.35). Stiffness
     figures scale with E; the shape doesn't.
   - `h` voxel size: 1.5 mm for a 100 mm part (about 30k elements, ~15 s an iteration); halve the part, halve h.
     `rmin` 1.6 (thinnest member ~2 voxels); 2.5–3 gives thicker members, which print faster.
   - `volfrac` share of the domain to keep (keep regions count). Start at 0.4; try 0.33–0.45 and pick by the
     check numbers. `iters` 50, `penal` 3.
4. `topopt.py run spec.json` → `OUT_mask.stl` (a smooth solid that runs a little past the domain), `OUT_rho.npy`,
   `OUT_log.json`, and `OUT_tie.stl` when the result would touch the bed in several separate places (see Bed ties).
   It warns about kept voxels that ended up unsupported: add the skirt it asks for.
5. **Back to OpenSCAD:** keep the exact part and cut it with the mask:

   ```scad
   module part_opt() intersection() { part(); union() { import("OUT_mask.stl", convexity=10); keep(); } }
   ```

   `part()` is the exact domain model, `keep()` the keep regions drawn exactly (bosses, sleeves, pads). Render it,
   watertight, then `asm.py --clash` as usual if it sits in an assembly. With bed ties:
   `union() { part_opt(); import("OUT_tie.stl", convexity=4); }`.
6. **Check before and after, same loads:**
   - `topopt.py check spec.json part.stl part_opt.stl` → per load case: stiffness at the load (N/mm),
     displacement, von Mises p99 and max, and tension across layers (stress along the build axis), plus ratios to
     the first file. Elements touching a support or load are left out of the stress (point supports give false
     peaks). Compare layer tension with the layer strength (about 20 MPa for ASA, 25 for PLA) and keep a large factor.
   - `topopt.py printable part_opt.stl --dir=+z` → overhang area past 45°, flat ceilings, the largest patches,
     any island that starts in mid-air (model coordinates), and how many separate places it touches the bed. The 45° rule holds on the voxel grid; smoothing can dip
     a little past it, and exact keep shapes add their own flat undersides (nut slots, counterbores).
   - `topopt.py slice part.stl part_opt.stl --dir=+z` → grams and print time from the PrusaSlicer CLI with
     `topopt_slicer.ini` (3 walls, 25% gyroid, 0.2 mm; `--ini` for the user's profile). If PrusaSlicer isn't
     installed it says so: report volumes instead and give the install command for the user to run.
7. **Report:** volume or grams and time before → after, stiffness per case as a % of before, worst stress against
   the layer strength, the loads assumed (and the real ones), and anything the printable check found.

## Bed ties

An optimized part often stands on several small feet (the corners round bolt bosses, the ends of ribs) joined only
higher up. Each foot holds the bed by a few mm², and as the nozzle lays plastic on one side of a foot and then the
other it rocks, a little more every layer, until it lets go and the print fails. A bed tie joins the feet along the
bed so the part holds as one footprint:

- `run` does it by itself when `print_dir` is set (spec `"bed_tie": {"width": 2, "height": 3}`, or `false` to skip):
  `OUT_tie.stl`, already cut to the domain, goes in a `union()` with the optimized part.
- `topopt.py bedtie final.stl --domain domain.stl --dir=+z [--width 2] [--height 3] [--out tie.stl]` does it on any
  rendered part (exact strips; use it for parts optimized before this, or after editing the keep shapes).

The strips follow the shortest routes that link every foot (a minimum spanning tree), inside the domain's outline on the
bed, and are cut to the domain, so its holes, slots and grooves stay open and a strip left on only fills space the full
part had. Where two feet are separated by a gap the full part had too (a slot, a gap between two arms), the strip runs
under the part's shadow and `bedtie` names it with its length: check nothing sits in that gap in the assembly
(`asm.py --clash`), or snip that strip off after printing. Without `--domain` every strip runs under the part's shadow.
Islands that start in mid-air are not touched. The strips snip off with side cutters, or can stay.

## Spec reference

| key | meaning |
|---|---|
| `domain` | STL of the current part, model coordinates (relative to the spec) |
| `out` | prefix for the outputs (default: the spec's name) |
| `h`, `rmin` | voxel size mm; density filter radius in voxels |
| `volfrac`, `iters`, `penal`, `move` | target volume share; iterations (stops early when settled); SIMP penalty; OC move limit |
| `material` | `E` MPa, `nu` |
| `print_dir` | `+z` `-z` `+x` `-x` `+y` `-y` `none` |
| `keep_needs_support` | kept regions obey the 45° rule as well (recommended) |
| `keep`, `void`, `fixed` | lists of primitives |
| `loads` | `[{name, region, force, weight}]` or `[{name, parts:[{region, force}], weight}]` |
| `level` | density at which the mask is cut (0.5) |
| `bed_tie` | `{"width": 2, "height": 3}` strips joining separate feet on the bed (default on when `print_dir` is set); `false` skips |

Primitives (any number, unioned; extra keys such as `why` are ignored, so note the reason in each):
`{"type":"box","min":[x,y,z],"max":[x,y,z]}` ·
`{"type":"cyl","axis":"z","c":[x,y],"r":[r0,r1],"span":[z0,z1]}` (a tube; `c` is the other two axes in order, so
`axis:"y"` takes `[x,z]`) · `{"type":"cone","axis":"z","c":[x,y],"r":[r at z0, r at z1],"z":[z0,z1]}` (45° flares) ·
`{"type":"sphere","c":[x,y,z],"r":r}` · `{"type":"hull","points":[[x,y,z],..]}` (a block with a skirt) ·
`{"type":"stl","file":"keep.stl"}` (a watertight solid).

## Limits (say these to the user with the result)

- **One isotropic material.** FDM is weaker and less stiff between layers than along them; the solver uses one E.
  That's why `check` reports layer tension separately.
- **Linear, small strain:** no contact, buckling, fatigue, creep (ASA or PETG at chamber temperature creep under a
  steady load) or bolt preload.
- **Loads are estimates.** The result is only as good as the load cases; a case left out loses its material.
- **The 45° rule is on the voxel grid,** axis-aligned build directions only; run `printable` on the final part.
- **Slicer walls:** members thinner than about 3 walls (2.5 mm) print solid, so fine trusses save less plastic than
  their volume suggests, and an open shape has more wall, so time drops less than weight. Measure with `slice`.
- Memory and time grow with the element count: ~30k elements at h 1.5 takes 10–15 min for 50 iterations on two
  cores. Coarsen `h` for a first look.

## Worked examples (Spline IDEX printer, ASA-CF, E 3000)

Specs in `reference/topopt_examples/` (domains not included): they show keep, fixed and load setups.

**Z bearing housing** (`bearing_housing.json`): 34.8 × 42 × 100 mm block, two LM12UU sleeves on a 12 mm rod and a
pivot boss with an M8 hole and nut slot. Kept: both sleeves with 3 mm wall, a tube between them with a 45° flare,
the pivot block with a 45° skirt. Held at both bores; 4 load cases at the pivot (150 N toward and away from the rod,
100 N along the web, 80 N vertical; real loads 15–25 N). Tried 45/38/33 %; 33 % saved 2 g more but lost half the side
stiffness, so 38 %.

| | block | 38 % |
|---|---|---|
| PrusaSlicer, 3 walls, 25 % gyroid | 57.5 g, 2 h 44 min | 32.9 g, 1 h 34 min |
| stiffness toward/away from rod | 22,200 N/mm | 19,700 (89 %) |
| along the web / vertical | 30,100 / 46,700 N/mm | 20,400 (68 %) / 35,500 (76 %) |
| worst von Mises at 150 N | 1.7 MPa | 1.8 MPa |

**Z motor mount** (`motor_mount.json`): NEMA 17 deck on legs with a bolt pad, printed deck down (`print_dir: -z`),
`rmin` 2.6 (thicker ribs printed 8 min faster than 1.6 at the same volume). Kept: 4 motor screw bosses, a ring round
the coupler bore, feet with M5 nut slots (45° roof), the bolt pad with a 45° keel. Held at the feet and pad; 200 N
down, 100 N up, 50 N each way sideways and a 1 Nm motor torque as four screw forces (`parts`). 40 %:
51.2 g → 32.4 g, 2 h 35 → 2 h 1 min; 55 % of the stiffness under the main load, worst stress 2.2 MPa; at the real
40 N it moves about 4 µm.

## Porting to a browser worker

The solver is self-contained: a mesh, primitives and numbers in; a density grid and a mask out. A JavaScript or
WebGPU port needs the column-ray voxelizer (`contains_grid`), a matrix-free CG (apply the 24×24 element matrix per
element in one compute shader, Jacobi or geometric multigrid preconditioner on the regular grid: a few seconds an
iteration on a laptop GPU), the density filter (a 3D convolution), the AM filter (one kernel per layer, layers in
order; its backward pass in reverse), the optimality-criteria update (element-wise plus one bisection), and marching
cubes for the mask; OpenSCAD's wasm build does the intersection. Float32 is enough: the shape is cut at 0.5.
