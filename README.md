# openscad skill

[![Self-test](https://github.com/pthompson8594/openscad-skill/actions/workflows/release.yml/badge.svg)](https://github.com/pthompson8594/openscad-skill/actions/workflows/release.yml)

A Claude skill for designing parts and multi-part assemblies in OpenSCAD.
It checks its work with numbers instead of pictures, which keeps token use low
and catches errors a render cannot show. Designs are built around parts you can
buy: real screws in lengths that exist, the nuts, washers, bearings, gears and
motors that go with them, and holes sized to the standards, so what it models can
actually be put together.

It runs in a normal Claude chat with code execution, including from a phone,
and in Claude Code. It can also turn a 3D scan into a solid model you can edit,
or design a part that bolts to a scanned one.

![A 3D scan of a wheel hub beside the parametric solid rebuilt from it](docs/images/scan-to-solid.png)

## What it does

- **Single parts:** writes a parametric `.scad`, exports STL, and verifies the
  bounding box and volume against the intent. Each edit is compared with the
  previous version.
- **Fast engine:** renders with OpenSCAD 2025 and the Manifold engine. Where
  no native build has it, it uses the WebAssembly build from npm. A 21-part
  steel rack case renders in 1.8 s, against 88 s with OpenSCAD 2021.01.
- **Assemblies:** one parts table at the top of the model drives everything.
  A single command exports every part in parallel, re-renders only parts whose
  geometry changed, and prints a line only for the parts that changed. It also
  flags open or non-manifold meshes and OpenSCAD warnings.
- **Off-the-shelf hardware:** screws (socket, button, countersunk, hex), nuts,
  washers, ball bearings, spur gears and racks, and NEMA stepper motors, in metric
  and inch sizes, from the ISO and ASME tables in BOSL2. Each screw comes with a
  matching clearance hole (close, normal or loose fit to ISO 273), counterbore or
  nut trap, placed so the screw and its hole line up. Gears are spaced and their
  teeth phased so a pair meshes, with backlash for printed gears.
- **Screw lengths you can buy:** a length picker lists the lengths sold for a size
  and chooses one for a joint, so the design is built around a real screw instead
  of a number that doesn't exist. Through a nut, it takes the shortest length that
  leaves two threads past it (washers counted). Into a tapped hole or heat-set
  insert, it takes the longest that won't bottom out and reports the thread
  engagement. When the nearest size misses, it says what to change. A model can
  ask for the length itself, so changing a plate's thickness changes the screw.
- **Manufacturing drawings:** ISO drawings (first-angle projection, PDF and DXF)
  for every made part: views with hidden lines, a section, an isometric view,
  dimensions, hole callouts with counterbores (also on the far face, such as
  dowel pockets), depths and threads, ISO 286 fits with their limits, a flat
  pattern with bend notes for sheet metal, and a title block with material,
  finish, quantity, revision and ISO 2768 general tolerances. Coordinates run
  from the view's corner or from a datum you choose, such as a shaft axis.
- **ISO fits:** pick a fit by name (H7/g6 sliding, H7/p6 press and so on) and the
  skill gives its limits and clearance from the ISO 286 tables, models the part
  to the middle of the band and puts the fit on the drawing.
- **Bill of materials:** every bundle includes a parts list of bought hardware and
  made parts with quantities, ready to order from.
- **Collision check:** tests every pair of parts and reports each overlap with
  its depth and location, plus gaps under a clearance you choose.
- **Checks that stay checked:** a `checks` table of clearances (">= 0.3 mm",
  "== 2.3 mm", "clear", "touch"). Every run prints only the ones that fail.
- **Moving parts:** a `travel` table moves a group of parts to every limit of
  its travel and tilt and reports any collision and the closest clearance. For
  each direction it also finds what actually stops the motion and at what
  distance, and says when nothing does.
- **Sections:** a true 2D section of the whole assembly at any plane or angle,
  one colour per part, with overlaps and gaps in that plane listed. It can zoom
  in on one part or a chosen area.
- **Print files:** wall thickness, overhang area and the widest flat underside
  per part, with each overhang that needs a bridge or support located in the
  model; STLs oriented for printing and named by label; a 3MF per
  multi-material set with the bodies kept registered.
- **Split parts caught:** every run counts the separate solids in each part, so
  a cut that goes right through a part is flagged before it reaches the printer.
- **What to reprint:** compared with an earlier version of the model, it lists
  which parts changed and which are the same or only moved.
- **Design log:** a short notes file beside the model records each version: what
  changed and why, the check results, what to reprint and how the print went,
  plus the decisions, rejected ideas and open questions so far. A new
  conversation, or a second one asked for a fresh look, can pick the project up
  from the log and the latest model.
- **Variants:** each value of a `variant` setting exports as its own set, and
  the viewer shows them side by side or one at a time.
- **Dimension report:** a `report` table of key heights printed every run,
  with changes marked.
- **Hole alignment:** finds holes in touching sheets that overlap but are not
  concentric.
- **Scan to solid:** turns a 3D scan or mesh (STL, OBJ, PLY, or a zip holding
  one) into a parametric model, or into a part designed to mate with it, such as
  an adapter plate: OpenSCAD source plus a true STEP that opens in SolidWorks or
  Fusion with real cylinders and planes. For turned parts it finds the turning
  axis and measures the profile. For a flat mating face (a bellhousing, a flange)
  it finds the face, centres everything on the shaft or bore through it, and
  tracks every hole down from the face, grouping them by size and spotting dowel
  pockets and counterbores. It traces outlines with their draft, bridges slots
  and says where, and never squares up an uneven bolt pattern. It writes a
  starter spec for a plate on the face, a hole table, a simplified watertight
  copy of the scanned part to check the fit against, and measures how far the
  scan is from the finished model.
- **Freeform scans into a CAD assembly:** for cast parts that don't rebuild
  from planes and cylinders (a brake caliper, a housing), it closes the scan
  into a solid even where the scanner never looked, and gives two STEP files in
  the same frame: an exact-shape one for clearance checks and a light one with
  the bolt holes as true cylinders, for designing a bracket against. It finds
  holes from the partial arcs a scanner sees inside them, including
  counterbores, and sets the frame on two bolt holes.

  ![The hub scan coloured by its distance from the rebuilt model: almost all within 0.2 mm](docs/images/scan-deviation.png)
- **Flat cut files:** for laser, plasma or waterjet work it flattens every
  sheet in the assembly to a DXF outline and writes a cut list with quantity,
  size, thickness and cut length.
- **Bent sheet:** draw a part as one flat pattern, list its bends, and it is
  folded in 3D for the assembly. The cut file gets bend lines on their own
  layer, and the STEP file is a true folded solid with cylindrical bends.
- **STEP solids:** for shops that take STEP, it writes each sheet as a true
  solid with its thickness, then re-imports the file and checks it.
- **One revision, one bundle:** every output carries the same short revision
  code, and a single zip holds the model, cut files, STEP files and viewer, so
  an old file cannot be uploaded by mistake.
- **Markup viewer:** a 3D page where you review the model and Claude reads
  your feedback. Pin a note on any spot, with quick tags (cut, extend, hole
  here, weld here) and an optional photo. Measure between points, or find the
  gap to the nearest part, snapping to corners, edges or hole centres, and say
  what it should be. Suggest a move with slicer-style arrows and rotation rings,
  and attached parts come along. Play the poses from the `travel` table, compare
  with the previous version in orange, and download STLs, your marks or a model
  pack for a new chat. The parts table sets each part solid, see-through,
  outline only or hidden. Published as a Claude artifact, marks save to the page
  and Claude answers on each one; as a single HTML file it works offline and
  marks are copied to the chat. Models travel as compact meshopt files named by
  content, so a phone downloads a 76-part, 800,000-triangle assembly as about
  2.5 MB once, and only changed parts after that.

  ![The markup viewer on the joystick knob example: a pinned note, a measurement, a gap under its target and a note from Claude with a reply](docs/images/viewer-marks.png)
- **Smooth blends:** `lib/loft.scad` builds a revolved solid whose profile can
  change with angle. Use it for grips and thumb dishes that fade in without a
  crease.
- **Self-test:** builds a tiny model with planted faults and proves each check
  catches them.

## Install

**Claude apps (claude.ai):** download `openscad.skill` from the
[latest release](https://github.com/pthompson8594/openscad-skill/releases), or
zip the `openscad` folder yourself. Then go to Customize > Skills > + > Create
skill > Upload a skill. Code execution must be turned on.

**Claude Code:** copy the `openscad` folder to `~/.claude/skills/`, or run:

```
npx skills add pthompson8594/openscad-skill --skill openscad
```

**First run:** ask Claude to run `bash scripts/setup.sh` and then
`python3 scripts/asm.py --selftest`. Setup should end with
`STL engine = wasm (Manifold)` (or `native ... (Manifold)`), and the self-test
should end with `selftest: PASS`.

## Questions people ask

**Can Claude design 3D-printable parts?**
Yes. With this skill it writes a parametric OpenSCAD model, renders it to STL and
checks the size, volume and watertightness before handing it over. For
multi-part designs it also checks every pair of parts for collisions and
prepares print files with each part turned the right way up.

**How do I turn an STL, OBJ or 3D scan into a STEP file I can edit in SolidWorks
or Fusion?**
Attach the scan (a zip is fine) and ask for an editable solid model. The skill
measures the scan, rebuilds it as clean geometry and writes a true STEP solid
with real cylinders and flat faces, plus the OpenSCAD source. It then reports
how closely the result matches the scan. It works best on turned parts (hubs,
spacers, pulleys) and parts with a flat mating face (flanges, bellhousings).
Freeform shapes still need hand modelling, and surfaces the scanner never saw
have to be measured or assumed. The skill asks which.

**Which file do I export from my scanner?**
The meshed model, not the point cloud. Scanner software usually saves both: a
point cloud is only dots, with no surface to measure. On a Revopoint scanner
(Revo Scan or a MIRACO), run Mesh after Fuse and export that: the file is
usually named `..._mesh.ply`, while `...fuse.ply` is the fused point cloud. A
MIRACO can export straight to a USB flash drive, so no Revo Scan on the PC
(and no Windows) is needed. If you attach a point cloud, the skill says so and
asks for the meshed file rather than guessing a surface.

**Can it turn a scan of a brake caliper or another casting into a STEP for my
CAD assembly?**
Yes, as reference geometry rather than an editable model. You get an
exact-shape STEP (made of triangles, about 13 MB zipped for a caliper) for
clearance and interference checks, and a simplified STEP whose body is a stack
of outline slices with the measured bolt holes as true cylinders, light enough
to design a bracket against. Both sit in a frame set on two bolt holes. Surfaces
the scanner never saw are closed by following the surrounding shape, and the
skill says where. Hole sizes are what the scanner saw, so it asks you to confirm
threads and to measure one spacing with calipers to check the scale.

**Can it design an adapter plate from a scan, such as an engine-to-transmission
plate?**
Yes, for the side it has a scan of. It finds the mating face and the shaft
centre, measures every bolt hole and dowel, and builds a plate with tapped holes
and dowel pockets at the measured positions. You get a STEP file, a hole table
and an ISO shop drawing with coordinates from the shaft axis. It never assumes a
bolt pattern is square or even. Positions come from the scan, so test-fit a
printed template before cutting metal.

**Will the parts actually go together with real screws and bearings?**
That is the point of the hardware layer. Screws come in lengths you can buy,
holes are sized to ISO 273, nuts, washers, bearings, gears and stepper motors
come from standard tables, and fits use ISO 286 limits. Parts with no standard,
such as magnets or circuit boards, need a part number or datasheet, and the
skill asks for one.

**Can it make files for a machine shop or laser cutter?**
Yes: ISO drawings (PDF and DXF) with hole callouts, threads, fits and a title
block; flat DXF cut files and a cut list for sheet parts; STEP files for sheet
metal and for parts rebuilt from scans. The cut and STEP files have not yet been
run on a real machine, so check them in your own software first.

**Does it work in the Claude app, or only in Claude Code?**
Both, including the phone app, as long as code execution is turned on. See
[Install](#install).

## Help test it

The skill works well in Claude's own sandbox, which is Linux with Node 22,
where everything below has been run. It has not yet been tried on:

- macOS or Windows (WSL) with Claude Code on your own machine
- OpenSCAD 2024 or later installed natively (the script should detect Manifold
  and use it)
- real laser, plasma or waterjet cutting from the DXF files, and real prints
  from the 3MF files
- large models with 50 or more parts

If something fails or reads wrong, please
[open an issue](https://github.com/pthompson8594/openscad-skill/issues/new/choose)
with the output of `bash scripts/oscad.sh --which` and of the self-test.
Reports that it worked on a new setup are just as useful.

## What it installs when it runs

Be aware of this before using it. On first use the skill may install:

- OpenSCAD, through the system package manager (`bash scripts/setup.sh`), used for
  PNG previews and as a fallback engine. If that needs `sudo` and nothing else
  can render, it prints the command and stops.
- `openscad-wasm-prebuilt` 1.2.0 from npm (OpenSCAD 2025.01 with Manifold,
  about 11 MB) into `~/.cache/openscad-skill/wasm`. Needs Node 18 or newer. It
  is skipped when the installed OpenSCAD already has Manifold.
- `numpy`, `manifold3d`, `pillow` and `scipy` from PyPI, used for the checks,
  sections and wall thickness.
- `cadquery` from PyPI, only when STEP export is requested. It is a large
  download, about 165 MB installed.
- For scans only (`scripts/scan2cad.py`): `trimesh`, `matplotlib`,
  `fast_simplification`, `rtree`, `networkx`, `scikit-image` and `shapely` from
  PyPI, on its first run; for freeform scans also `libigl` and `pymeshfix`.
- BOSL2 v2.0.768 from GitHub (`bash scripts/get_bosl2.sh`, about 6 MB) into
  OpenSCAD's user library folder, only for models that use it or the hardware
  layer.

The viewer page loads three.js and its TransformControls (and fflate when you
download a zip) from jsDelivr, unpkg as fallback, each pinned with an integrity
hash. It makes no other network requests. Building it uses `meshoptimizer` from
PyPI to pack the meshes; without it the parts are stored plain (larger, same
geometry).

## Using it

Ask for the thing you want, for example "design a wall bracket for a 25 mm
pipe" or "make a laser-cut box, 100 by 60 by 40 mm inside, from 3 mm sheet".
With a scan attached: "turn this into a solid model I can edit in SolidWorks" or
"make an adapter plate that bolts to this bellhousing".

For an assembly, the model starts with a table like this:

```scad
part = "all";
parts = [ // id, label, note, pull-apart [x,y,z], "#colour" - only id is required
  ["base","Base","3 mm sheet",[0,0,0]],
  ["lid","Lid","3 mm sheet",[0,0,70]],
  ["hw_cell","Battery","reference only"]
];
module pick(n){ if(part=="all"||part==n) children(); }
pick("base") base();
```

Ids that start with `hw_` are bought or reference hardware. They are shown
and collision-checked but never cut.

Then one command does the rest:

```
python3 openscad/scripts/asm.py examples/box.scad --clash --holes --cut --step --html --bundle
python3 openscad/scripts/asm.py --selftest
```

Run the scripts through `bash` or `python3` as shown. When a skill is uploaded
to Claude, its files lose the executable bit, so `./scripts/setup.sh` gives
"Permission denied".

### Reviewing in the markup viewer

Ask for a review page ("publish the knob for review", or add `--review` to the
command). The pictures below are the `examples/knob.scad` joystick knob, built
with `--against` an older version so Compare has something to show.

Pick a tool, tap the model, type what you want and save. Each mark gets a
number, and Claude reads them all on its next turn, answers on each one and
changes the model. Its own notes appear in blue, with a line, a highlighted
area and a label where it found something, such as the 0.40 mm clearance the
`travel` check reported here.

| Suggest a move | Compare with the last version |
|---|---|
| ![Suggest move on the knob: slicer-style arrows on the model and exact X, Y, Z and rotation boxes in the side panel](docs/images/viewer-move.png) | ![The knob tilted to a travel pose, with the previous version in orange where it differs](docs/images/viewer-compare.png) |
| Drag an arrow or ring, or type exact values. Parts attached to it, here the grip ring and stalk, come along. Claude gets the move as a `translate` and `rotate` it can paste. | The poses from the `travel` table play on a slider or jump from buttons. Compare overlays the previous revision in orange and lists the parts that changed. |

<img src="docs/images/viewer-phone.png" alt="The viewer on a phone: a pinned note on the knob in a bottom sheet with quick tags and a text box" width="300" align="right">

On a phone the note opens as a bottom sheet so the model stays in view, tags are
one tap, and the toolbar scrolls sideways. The `Parts` list sets each part
solid, see-through, outline only or hidden, the cut slider slices the model,
and `Download` gives STLs, your marks as JSON or a model pack that a new chat
can load.

Published as a Claude artifact, marks save to the page and survive reloads, so
you can mark up on a phone and pick the conversation up on a computer. As a
single HTML file it needs no connection at all, and `Copy for Claude` puts the
marks on the clipboard to paste into the chat.

<br clear="right">

### Building around real hardware

Ask for the joint and the skill picks the part, for example "hold the motor on
with M3 screws" or "bolt these two plates with #8-32 and nuts". Before modelling,
it checks which lengths exist:

```
$ python3 openscad/scripts/hardware.py lengths M3
M3 socket: 5 mm, 6 mm, 8 mm, 10 mm, 12 mm, 16 mm, 18 mm*, 20 mm, 25 mm, 30 mm
$ python3 openscad/scripts/hardware.py pick M3 --grip 9.5 --nut
use M3 16 mm - 4.1 mm past the normal nut (2.4 mm thick)
   or M3 12 mm: only 0.1 mm past the nut (less than 2 threads) - fine if it can't loosen
$ python3 openscad/scripts/hardware.py pick "#8-32" --grip 12 --nut --washers 1
use #8-32 3/4" - 2.63 mm (about 7/64") past the normal nut (3.17 mm (1/8") thick), 1 washer 1.24 mm (3/64") each
$ python3 openscad/scripts/hardware.py pick M3 --grip 6 --into 8
use M3 12 mm - engages 6 mm of the 8 mm available, 2 mm short of the bottom
```

In the model, the parts and their holes come from one library:

```scad
include <hardware.scad>
l = hw_screw_len("M3", plate_t + 4);               // shortest real M3 that reaches
translate([x, y, plate_t]) hw_screw(hw_spec("M3", l));
translate([x, y, plate_t]) hw_screw_hole("M3,20", counterbore = 3.5);
hw_nut("M3");  hw_washer("1/4", "uss");  hw_bearing("608");  hw_nema(17);
```

`asm.py --bom` writes `model_bom.csv`, which lists what to buy and what to make.

`examples/box.scad` is a small five-sheet box to try it on, and
`examples/channel.scad` is a folded channel with three bends.
`examples/knob.scad` is a moving joystick knob with two top variants and a
TPU grip ring. Run it with `--clash --travel --section y=0 --walls --print`.
It contains a deliberate fault: at 3° of tilt the knob hits the board,
because 0.4 mm of gap is too little. Setting `gap = 1.2` fixes it, and the
checks then pass.
`examples/gearstage.scad` mounts a NEMA 17 motor on a printed plate with real
M3 screws, drives a 40-tooth gear on a 608 bearing, and writes its parts list.
Run it with `--clash --check --bom`.

## Limits

- Round holes come out as true circles in the cut files and true cylinders in
  the STEP files. Other curves, such as rounded corners and slots, stay as
  short straight segments, as fine as the model's `$fn`.
- STEP and cut files cover flat and bent sheet, and parts rebuilt from a scan
  (turned parts and plates). Other printed parts export as STL.
- Scan to solid rebuilds turned parts and flat mating faces as clean geometry.
  Freeform castings get reference STEPs instead (an exact faceted solid and a
  simplified envelope with true holes); an editable model of one still needs
  modelling by hand from the measurements.
- A faceted STEP is large: about 2.5 KB per triangle, so 25,000 triangles make
  about 60 MB (13 MB zipped).
- Scans must be meshes. A point cloud (such as Revopoint's `fuse.ply`) is
  refused with a request for the meshed export.
- A scan only shows what the scanner saw. Undersides, the far side and the
  inside of small holes (beyond about one diameter deep) are missing, and the
  skill asks rather than guessing them. Thread sizes cannot be read from a scan.
- Outlines are traced as a radius at each angle from the centre, so an edge that
  folds back on itself (a deep hook in the outline) is simplified.
- A scan can be slightly off scale. The skill compares standard features, such
  as a stud circle, and reports any difference, but caliper the critical
  spacings or test-fit a printed template before machining.
- Bends must be straight, with no holes or cut-outs inside the bend zone. The
  bend allowance uses a K-factor (0.4 by default), which your shop may set
  differently.
- Hole alignment does not yet look at holes on folded parts.
- Travel checks test discrete poses: every limit, the diagonal corners and
  each tilt. They do not test a continuous sweep between poses.
- Wall thickness is measured by casting rays inward from 20,000 surface
  samples. A wall thinner than the sample spacing can be missed.
- 3MF files carry body names, colours and material names. Assign the actual
  filaments in the slicer.
- Hole alignment only covers holes in the sheets you model. Patterns on bought
  hardware not in the library (power supplies, fans, motherboards) must be looked
  up from a dimensioned source and checked against the real part.
- The hardware library covers screws, nuts, washers, bearings, spur gears, racks
  and NEMA motors. Sprockets, chain, belts and pulleys are not in it yet.
- Metric lengths follow the ISO series plus a few commonly stocked sizes (marked).
  Countersunk lengths follow DIN 7991, as ISO 10642 has no public length list.
  Inch lengths are one stockist's range, not a standard, so check your supplier.
- BOSL2 has no M2 to M4 hex-head screws; `hardware.py sizes` lists the heads each
  size has. Its close-fit M3 hole is 3.15 mm, where ISO 273 says 3.2 mm.
- Thread engagement advice is a rule of thumb (about one diameter in steel, twice
  that in aluminium or plastic), not a strength calculation.
- The cut and STEP files have not been run on a real machine yet. Open them in your own
  software and cut a test piece first.
- Tested on Linux with OpenSCAD 2021.01 and the 2025.01 WebAssembly build.
  The self-test passes on both. Scan to solid was tested on a wheel hub scan
  (1.9 million triangles) and a transmission scan (9.1 million); the freeform
  route on a brake caliper scan from a Revopoint MIRACO (1.3 million).

## Security and privacy

- **No telemetry.** The scripts make no network requests of their own. The only
  downloads are package installs on first run (see above) and, when you open a
  viewer page, three.js 0.128.0 and its TransformControls from jsDelivr (unpkg
  as fallback), plus fflate 0.8.2 when you download a zip. Each is pinned with an
  integrity hash, so a tampered copy is refused. The single-file viewer's
  content security policy blocks any other request; a published viewer runs
  under the Claude artifact host's policy and talks only to its own page data.
  No fonts or trackers load.
- **Pinned engine.** `setup.sh` installs `openscad-wasm-prebuilt@1.2.0` without
  running install scripts, checks its hash against the one in the script, and
  removes it if they differ. `get_bosl2.sh` fetches BOSL2 at a fixed release and
  checks its commit.
- **Python packages** (numpy, manifold3d, scipy, pillow, and cadquery for STEP) come
  from PyPI within tested version ranges. They are not hash-pinned. The scan tool's
  packages (listed above) install at their latest versions. In a locked-down
  environment, install them yourself first and the scripts will use them.
- **Zipped scans** are opened, not unpacked wholesale: only the largest mesh file
  is extracted, by its base name, into a folder beside the zip, so paths inside
  the archive cannot write anywhere else.
- **Runs safely in a model's folder.** The scripts never import Python from the
  model's folder, refuse to write or delete outside it, remove symlinks planted where outputs go
  (never following them), skip symbolic and hard links when bundling,
  and stop any OpenSCAD run after 15 minutes (`OSCAD_TIMEOUT` changes this).
- **Nothing personal in outputs.** STL, 3MF, DXF, STEP, the viewer and the
  bundle carry part names, labels and the revision code, not your file paths,
  user name or machine details.
- **Untrusted models.** An OpenSCAD file can read any local file it names
  (`import`, `include`, `surface`) into its geometry, possibly through a symlink.
  Only run models you trust, or check those lines first. The skill tells Claude
  to do this, and to treat text the model prints as data, not instructions. Part
  ids are restricted to plain names, so a model cannot make the scripts write
  outside its own folders, and labels are escaped in the viewer. Text in marks
  (yours, or anyone you share a published viewer with) is only ever shown as
  text, and Claude is told to treat it as feedback, not instructions.
- **Releases** are built by GitHub Actions from the tagged commit. The workflow
  has write access only in the release step, runs only from `main`, and pins
  every action to a commit.

To report a security problem, open an issue or use GitHub's private
vulnerability reporting on this repository.

## Releasing

Every push runs the self-test on GitHub (the badge at the top). To publish, add a
section at the top of `CHANGELOG.md` such as `## 2.1.0 - unreleased`, then go to
Actions > "Test and release" > Run workflow. It runs the self-test, dates the CHANGELOG
entry, tags `v2.1.0`, and publishes a release with that section as the notes and
`openscad.skill` attached. It refuses to release a version that already exists.

## Licence

MIT No Attribution (MIT-0): use, change and share it freely, with no need to
credit anyone. See `LICENSE`.

The fast engine (`openscad-wasm-prebuilt`, a WebAssembly build of OpenSCAD,
GPL-2.0) and the other packages listed above are not part of this repository.
`setup.sh` downloads them on first use, under their own licences.
