# Changelog

## 2.11.1 - 2026-12-25

- Fixed: a part the engine drew with an error (a piece missing) was saved and
  reused by every later run. It is now drawn a second time, and never saved
  while the error is there.

## 2.11.0 - 2026-12-24

From checking an IDEX printer whose Z carriage ran into two window screws half
way up, which the travel check passed because both ends of the move were clear:

- **Travel is followed the whole way.** `--travel` now reports everything a group
  meets between its ends (`BLOCKED`, with where it starts and ends) and counts it
  as a fault, also with the axis that carries it at each of its own ends.
- **Machine axes in the `travel` table:** uneven ranges `[lo, hi]`, `on=` (a head
  on a beam on a gantry), `push=` (one head shoves the other), `ignore=`, `at=`
  (the machine's own coordinates) and the part tag `move=`.
- **Viewer:** a slider for every axis; cable chains and hoses that follow the axes
  (`_links.json`); poses play them too; marks remember the slider position.
- **Viewer looks:** smooth round faces with sharp corners, new lighting, a floor
  grid, clear materials see-through from the start, pins with your initial
  (`--you P`) that show while you write.
- **Parts list shows the material** of each part. Downloads by selection: tapped
  part, visible, all made parts or one material, as STL or 3MF.
- Fixed: in a viewer opened as a plain file, a saved mark was listed as "could not
  be shown".
- `stops:` is several times faster on large assemblies.

## 2.10.0 - 2026-12-16

From lightening the Z bearing housings and Z motor mounts of a printed IDEX printer:

- **Topology optimization** (`scripts/topopt.py`, guide in `reference/topopt.md`).
  Removes the plastic that carries little load from a printed part, for a target
  share of its volume, under every load case you give it, and keeps it printable
  without supports (every voxel stands on its 45° cone, for any axis-aligned
  build direction). The result is a mask that OpenSCAD intersects with the exact
  part, so bores, grooves, seats and bolt faces stay exact. Keep, void, fixed and
  load regions are boxes, tubes, cones, spheres, hulls or an STL of a `keep()`
  module; a torque or a load shared by several screws is one case. `check`
  compares parts under the same loads (stiffness, stress, tension across layers),
  `printable` lists overhangs and islands that start in mid-air, and `slice`
  measures grams and print time with the PrusaSlicer CLI. On the printer: a
  bearing housing went from 57.5 g to 32.9 g (2 h 44 to 1 h 34 min) keeping
  68–89 % of its stiffness; a motor mount from 51.2 g to 32.4 g.
  Its own self-test (`topopt.py --selftest`) runs on every push.

## 2.9.0 - 2026-12-14

From testing the tool on a 420-part IDEX printer (2,600 part pairs, 2-core workspace):

- **Shared part cache.** A part rendered under one file name is reused under any
  other (same CSG tree, same engine): a `_vN` copy, an `--against` run or a pose
  copy now renders only what changed. On the printer a renamed copy went from
  357 s to 59 s, and `--against` from 356 s to 64 s. Kept in
  `~/.cache/openscad-skill/parts` (or `$OPENSCAD_SKILL_CACHE`), up to 2 GB,
  least recently used first out.
- **Missing includes stop the run.** A model whose `include`/`use` files can't be
  found now stops before rendering and names them, instead of rendering bought
  parts empty and reporting their checks as "part not found".
  `setup.sh` now installs BOSL2, which `hardware.scad` needs.
- **`bought=1` tag, and a warning for ids that look bought.** An id such as
  `hwf_frame` or `HW_x` is not `hw_`, so it was silently printed, listed as made
  in the BOM and PIECES-checked. The run now says so.
- **`known=nonmanifold|open|pieces` tag** for faults you accept (a reference
  mesh, a fastener group): still reported, no longer counted in the exit code,
  so the exit code can be used in scripts again.
- **Quieter `--brief`:** an overlap in several places prints one line with its
  deepest point (no per-region lines: 220 lines became 53 on the printer);
  PIECES warnings unchanged since the last run fold into one line; the
  `parts:` summary line now shows.
- **Section legend** shortens a long label but keeps the part id.
- The viewer's optional mesh compression reports a failed install in one line.
- **Licence is now MIT** (was MIT No Attribution). Copies and substantial
  portions must keep the copyright notice. Releases up to 2.8.2 stay under
  MIT-0. The released `openscad.skill` now carries the `LICENSE` file.

## 2.8.2 - 2026-12-04

- **Shorter README:** a front page with highlights, install and a documentation
  table. The full text moved into `docs/` (quickstart, using, features, FAQ,
  limits, security, releasing), unchanged apart from links.

## 2.8.1 - 2026-12-04

- **Poses in every variant:** with more than one variant, the travel poses now
  move the parts of every variant, not only the first.
- **README:** screenshots of the viewer on the knob example and a short guide to
  reviewing with it.

## 2.8.0 - 2026-12-04

From reviewing a 76-part crosskart on a phone by marking the model instead of
screenshots:

- **Markup viewer.** `--html` and the new `--review` write one viewer where the
  user marks the model and Claude reads the marks: pin notes with quick tags and
  photos, measure and gap-to-nearest-part with a "should be" value, and
  suggested moves with slicer-style arrows and rotation rings. Each mark keeps
  the part, its exact coordinates in the part's own frame and in the world, the
  pose and the camera view, so Claude acts on it without guessing from an image.
  Claude answers on the mark, and can add its own notes with a line, a label and
  a sphere to show a check result in the model.
- **`--review`** writes a folder to publish as a Claude artifact: marks save to
  the page and reach Claude directly. `--html` is the same viewer in one file,
  for anywhere else, with "Copy for Claude".
- **Poses** from the `travel` table: each row swept out and back, its extremes
  as buttons, with a readout; a part can ride on several tracks. Marks record
  their pose, and a suggested move made at one pose stays put on its moving part
  at every other.
- **Snapping** for Measure and Gap: corners, edges, or hole centres with their
  diameter.
- **Compare** with the `--against` version: changed parts in orange, with the
  changed, removed and new parts listed.
- **Parts table** per part or group: solid, see-through, outline or hidden;
  tap a part to zoom to it, isolate it or hide it. Pull-apart and the cut plane
  as before; taps and gaps ignore what the cut plane hides.
- **Model pack:** a download holding the viewer, manifest, parts, poses, marks,
  a README and `tools/decode_pack.mjs` (STLs at any pose), to hand to a new
  chat. Publishing it again gives the page back, and an empty page offers to
  import the pack's marks.
- **Compact models:** parts are meshopt-encoded, 16-bit, gzipped and named by a
  hash of their content (scale and offset included), so the browser caches them
  and only changed parts download again; a 76-part, 811,000-triangle assembly
  is about 2.5 MB.
- **`review.py notes`** prints the marks from a pack or a JSON export, one line
  each, with the OpenSCAD transform for suggested moves.
- **Hardening from an independent review:** malformed marks show as
  "Unreadable" instead of stopping the page; a part that fails to load is
  skipped and named, and a bad cached copy is thrown away; a reply being typed
  survives refreshes; delete takes two taps; the pose and pull-apart are locked
  while a mark is half made; the page only redraws when something changes; zips
  are built without freezing it; on a phone the note opens as a bottom sheet with
  Save in view.
- **Self-test** checks the pack: poses from travel rows, every part rebuilt by
  the pack's own decoder, and a new hash for a scaled part.

## 2.7.0 - 2026-11-30

From turning a MIRACO scan of a brake caliper into STEP files for a CAD assembly:

- **Freeform parts into CAD.** Castings that don't rebuild from planes and
  cylinders now get reference STEPs, in one frame: an exact-shape faceted solid
  for clearance checks and a light envelope with the measured holes as true
  cylinders, for designing a bracket against.
- **`scan2cad.py solid`** closes an open scan into a solid with a generalised
  winding number. Voxel closing left the caliper a hollow 50 cm³ skin because
  of its large unscanned areas; this gives the real 592 cm³ within 0.11 mm of
  the scan, and reports the gaps it closed by inference. `--hole` cuts the
  measured holes back in, since a scanner barely sees inside them.
- **`scan2cad.py meshstep`** writes a valid faceted STEP solid from a closed
  mesh (shared edges, then OCC shape repair; OCC's own STL reader gave no
  solid), decimated with MeshFix repair, plus a zip. It warns about size: about
  2.5 KB per triangle.
- **`scan2cad.py envelope`** slices a solid into outline bands, builds them with
  the measured holes, and reports how much of the scan pokes outside and how far
  the envelope stands off the part.
- **`scan2cad.py bores`** finds round holes and bosses at any height from the
  partial arcs a scanner sees inside holes, where `circles` needs whole loops:
  diameter steps (counterbores), boss diameters, lean and spacings. It works
  when hole-wall normals point the wrong way. On the caliper it read both bolt
  holes as Ø8.4 then Ø11.1–11.2, 90.33 mm apart (90.35 by hand).
- **`scan2cad.py frame`** sets the frame on two bolt holes (origin on one at its
  boss face, +X toward the other) for any number of files, and prints the
  measured holes ready to pass to `solid` and `envelope`.
- **SKILL.md:** the freeform route; Ø8.4 flagged as ambiguous (M8 clearance or
  M10 tapped as a scanner sees it); ask for a calipered spacing when a part has
  no standard feature to check the scale.
- **Memory:** measuring against full-size scans now uses decimated copies and the
  winding number; `trimesh.contains()` on a million-face mesh used over 6 GB.
- Self-test: a badly scanned synthetic casting (a large unseen side, one hole
  wall half missing, one with flipped normals, turned and offset) through
  bores, frame, solid, meshstep and envelope.

## 2.6.1 - 2026-11-30

- **Point-cloud scans are caught.** A PLY with points but no faces, such as
  Revopoint's fused `fuse.ply`, used to crash `scan2cad.py`. It now stops with a
  clear message asking for the meshed export (`..._mesh.ply` on Revo Scan and
  MIRACO), and the skill checks the PLY header before measuring. Tested on a
  MIRACO scan: the meshed export (1.3 million faces) measures as before. The
  self-test covers the point-cloud case.
- **README:** which file to export from a scanner, and the point-cloud limit.

## 2.6.0 - 2026-11-30

From designing a transmission adapter plate from a 9-million-triangle scan:

- **Mating faces.** `scan2cad.py align --face` finds the main outer flat face of a
  scanned part (bellhousing, flange, manifold), puts it at z=0 and centres
  everything on the shaft or bore through it. It reports how flat the face is
  and the other bores it could centre on.
- **Every hole, measured down from the face.** `scan2cad.py holes` gives each
  hole's centre where it meets the face, its steps (a dowel pocket reads
  `Ø15 ↧9.5 then Ø11`), its top chamfer and how deep the scanner could see,
  grouped by size, with dimples kept apart. It also says when a hole's axis
  leans, as cast holes often do. `--plate-spec` writes a starter spec for a plate
  on that face.
- **Outlines with slots.** `outline` now works from every loop at a height, so a
  face with notches or a slot is traced in one piece; anything it bridges is
  listed by angle, and `--inner` gives the largest clear opening.
- **Plates in the build spec.** A spec can hold plates (an outline extruded
  between two heights) and holes that are tapped, fitted (H7 and so on, from the
  same tables as `fits.scad`) or pocketed on either face. Each build writes a
  hole table and `parts` and `drawing` tables, so a shop drawing is one command
  away.
- **Simplified reference body.** `scan2cad.py shell` makes a watertight,
  lightweight copy of a scanned part to fit and clash-check against.
- **Big and zipped scans.** Any command takes a zip holding the mesh. `inspect`
  writes a full-detail STL and, for very large scans, a light working copy,
  within a few GB of memory.
- **Drawings: far-side pockets and datums.** A counterbore or pocket on the far
  face of a through hole is now called out (`⌴Ø15 H7 ↧6 FAR SIDE`), with its fit
  when the drawing table names one. A sheet's `origin=x,y,z` measures the
  coordinate dimensions from a datum such as a shaft axis. Long callouts no
  longer shrink the drawing scale.

## 2.5.0 - 2026-11-30

- **Scan to solid.** `scan2cad.py` turns a 3D scan or mesh into a parametric
  model that matches it: `.scad` source plus a true STEP (real cylinders, cones,
  planes and B-spline faces) for SolidWorks, Fusion or FreeCAD. It finds the
  turning axis from the surface normals and stands the part on its wider end. It
  measures the profile and traces non-round flanges, keeping their draft. For
  every hole pattern it gives the bolt circle, angles and spacings and says
  whether the pattern is even, even with a hole not caught by the scan, or
  uneven, with its mirror line. One spec file builds both the `.scad` and the
  STEP, so they always agree, and a deviation report shows how far the scan is
  from the model at each height and where the largest differences are. Its
  self-test tilts a known part like a scan and must recover it: axis within
  0.1°, uneven spacings within 0.15 mm, rebuilt model within 0.08 mm.

From reverse-engineering a wheel hub bearing from a 3D scan:

- The mounting flange's four bolt holes were a trapezoid (76 / 66 / 60 / 60 mm),
  not a square; the pattern check now says so instead of letting it be assumed.
- A STEP exported from a mesh part can hold no geometry at all; the skill checks
  for solids before using one.
- A standard feature (a 5×100 stud circle reading 99.75 mm) shows the scan's
  scale error, which is reported rather than silently corrected.

## 2.4.0 - 2026-10-22

- **Manufacturing drawings.** `--drawings` makes an ISO drawing of each made part
  as PDF and DXF: first-angle views with hidden lines and centre lines, an
  isometric view, an optional section with hatching, coordinate dimensions, hole
  callouts (count, diameter, through or depth, counterbore, countersink, far side,
  threads and fits you name), shaft and boss diameters, a dimensioned flat pattern
  with bend notes for sheet metal, and a title block with material, finish,
  quantity, revision, scale and ISO 2768-mK general tolerances. Each run lists
  every callout so they can be checked without opening the PDF. A `drawing` table
  in the model adds what geometry can't say.
- **ISO 286 fits.** `hardware.py fit 22 H7/g6` gives the limits and the clearance
  or interference; `hardware.py fit 22` lists the preferred fits at a size.
  `fits.scad` gives the same numbers inside a model (`fit_mid`, `fit_dev`, ...).
  Tables come from cited sources and every row is checked against its ISO
  tolerance grade.
- **Smoother bends.** `fold()` now joins its bend slices along radial planes, so
  bends no longer show small steps.
- **Rounder hardware holes.** Screw holes, screws, nuts and washers from
  `hardware.scad` get enough facets to read as circles (an M3 hole was a hexagon).

From a 22-version build of a six-axis controller:

- **Split parts are flagged.** Every run counts the separate solids in each made
  part. A part that comes apart, usually because a cut went right through it, is
  reported as `PIECES` before it is printed. Parts meant to be several pieces take
  a `pieces=N` tag.
- **What to reprint.** `--against old.scad` compares with an earlier version and
  lists each part as changed (with what changed), the same, or the same shape only
  moved.
- **What stops each motion.** `--travel` now reports, for each direction, how far
  the moving group goes before it first touches something and which parts touch.
  It says when nothing stops a motion, or when the stop is well past the travel.
- **Zoomed sections.** A section can frame one part (`y=0,around=lid`) or an area
  (`y=0,box=10:30:40:52`) instead of the whole assembly.
- **Overhangs located.** The print report lists the largest overhangs with their
  height above the bed, whether each is a flat underside (bridge or support) or a
  steep slope, and where it is in the model. Faces resting on another body of the
  same multi-material print count as supported.
- **Design log.** `--log "what changed and why"` keeps `<project>_log.md` beside the
  model: one entry per version with the run's results and what to reprint, under
  sections for decisions, rejected ideas, open questions and how the user works.
  SKILL.md tells Claude to read it before resuming, record print feedback in it,
  and hand it over with the latest model. Bundles carry it.
- **`--brief`** prints only problems and one-line summaries.
- SKILL.md says how to find the scripts folder once and reuse it.

## 2.3.0 - 2026-10-18

- **Ask for parts that have no standard.** For heat-set inserts, magnets, springs,
  boards and other brand-specific parts, the skill now asks for the part number or
  datasheet before modelling them, instead of using a remembered size. The fixed
  heat-set insert size in the printing tips was removed for the same reason.

## 2.2.0 - 2026-10-12

- **Hardware layer.** `include <hardware.scad>` gives standard bought parts built from
  BOSL2's ISO and ASME tables: socket, button, countersunk and hex screws, matching
  clearance holes (close, normal or loose fit) and counterbores, nuts and nut traps,
  washers, ball bearings, spur gears and racks, and NEMA motors with their mounts.
  Metric and inch sizes both work. A screw and its hole line up when given the same
  placement, threads are off unless asked for, and meshing gears are spaced and phased
  for you, with optional backlash for printed gears.
- **Real screw lengths.** `scripts/hardware.py` lists the lengths you can actually buy
  for a size and picks one for a joint: the shortest that clears a nut by two threads
  (with washers if any), or the longest that fits a tapped hole or insert, with the
  thread engagement. When the nearest length doesn't fit it says what to change.
  `hw_screw_len()` does the same inside a model. Lengths come from the ISO series plus
  commonly stocked sizes; inch lengths are one stockist's list. Sources are in
  `lib/hw_tables.json`.
- **Bill of materials.** `asm.py --bom` (and every `--bundle`) writes `model_bom.csv`
  with bought and made parts and their quantities.
- **Bundles open anywhere.** A bundle now carries the skill's own library files that
  the model uses (hardware.scad, loft.scad, sheet.scad).
- **Clearer failures.** When a model renders empty because a library stopped it,
  `render.sh` now shows the library's error message.
- `get_bosl2.sh` installs a fixed BOSL2 release (v2.0.768, commit-checked) instead of
  whatever is newest.
- New example: `examples/gearstage.scad`, a NEMA 17 motor plate with a gear pair and a
  608 bearing.
- The self-test covers length picking, hardware placement, gear meshing, the BOM and
  bundling. CI installs BOSL2 so these run.

## 2.1.0 - 2026-10-11

- **Viewer: inspect small parts.** On a computer, right-drag or Shift-drag moves the
  model, and the wheel zooms toward the cursor. Pinch zooms toward the fingers.
  Double-click or double-tap a part, or pick it in the list and press "Zoom to it", to
  frame it and rotate around it. The zoom range now reaches the smallest part, and an
  always-visible "Reset view" button restores the full view.
- **Security review.**
  - Part ids are restricted to plain names, so a model can't make the scripts write
    outside their folders.
  - Labels are escaped in the viewer, so a label can't run script there, and colours
    are validated.
  - three.js is pinned with an integrity hash, the viewer has a content security
    policy, and Google Fonts was removed.
  - The fast engine is installed without install scripts and checked against a pinned
    hash.
  - The workflow has read-only permissions except in the release step, and its actions
    are pinned to commits.
  - Temp files are cleaned up.
  - SKILL.md and the README now cover models from untrusted sources.
  - From an independent attack test:
    - Output and delete paths are confined to the model's folder, and a variant named
      `..` is refused.
    - Bundles skip symlinks, and an `include` mentioned only inside a string is no longer
      bundled.
    - Python is never imported from the model's folder.
    - pip runs from the skill's folder, within version ranges.
    - Every OpenSCAD run has a timeout (`OSCAD_TIMEOUT`, 15 minutes by default) and
      cleans up its temp files.
    - The WebAssembly engine reads only regular files, with size limits.
    - Text the model prints is labelled `model says:`, and SKILL.md tells Claude not to
      follow instructions in it.
    - The `render.sh` viewers get the same content security policy.
  - From the re-test:
    - Symlinks planted at output file names are removed before writing (only the link,
      never its target).
    - Hard-linked files are kept out of bundles.
    - `render.sh` labels model-printed warnings too.
    - Hidden direction-control characters are stripped from labels.
    - Ids can't end in a dot.

## 2.0.2 - 2026-10-10

- **Springs that may touch only their seats.** `flex=knob,base` allows contact with those
  parts or groups in clash and travel, and still reports a spring that bows into a wall.
  `flex=1` still leaves a part out of travel entirely.
- **Several travel rows per group.** Each row is its own pose set, with an optional
  `name=`. Combining every extreme in one row overshot designs where separate stops limit
  each motion.
- **Print support.** A piece in a multi-material plate counts as supported when it rests
  within 0.1 mm of a supported piece. Liners and strips on their body are no longer
  reported as mid-air.
- **Quantities.** `qty=3` marks a part to make three times, in the print list, manifests,
  cut list and viewer.
- **Automatic test and release.** GitHub Actions runs the self-test on every push. Running
  the "Test and release" workflow publishes the top CHANGELOG version, with the skill
  file attached.

## 2.0.1 - 2026-10-10

Fixes from the first real-world use on a large assembly with sculpted parts and springs.

- **Name clash stops the run.** If a model's own parameter has the same name as a table
  (for example `travel = 2` alongside the `travel` table), asm.py now stops and names both
  lines. Before, OpenSCAD silently kept one value and the geometry went wrong.
- **Warnings are not replayed.** Model-level warnings are printed once, as `model:` lines,
  from the current file. Cached parts no longer repeat warnings that were already fixed.
- **Table order.** A `report`, `checks` or `travel` value that is undef, because the table
  sits above the variable it uses, now says so. SKILL.md shows the tables after the
  parameters.
- **`--walls` reports regions.** Thin areas are grouped, with area, thickness range,
  centre and span. Each is labelled `even wall` or `tapering edge`, so a feathered rim no
  longer hides a real thin wall.
- **Flexible parts.** The `flex=1` tag (and `--ignore a,b`) leaves springs and flexures out
  of travel checks.
- **Pieces at different heights.** `--print` puts each separate piece of a part on the bed.
  It warns if the pieces would then collide, or if a piece in a multi-material plate would
  print in mid-air.
- **Exit code.** A non-manifold part now exits 1, as SKILL.md says.

## 2.0 - 2026-10-10

Rebuilt after heavy use on a complex multi-part design, plus an independent review.

**Faster**
- Renders with OpenSCAD 2025 and the Manifold engine. Where no native build has it,
  it uses the WebAssembly build from npm, with no sudo needed. A 21-part steel case
  takes 1.8 s instead of 88 s.
- Caches each part by its CSG tree, so only parts that actually changed re-render.

**New checks**
- A `checks` table holds clearances that must stay true. Failures are printed on every run.
- A `travel` table moves a group to every limit of its travel and tilt and reports collisions.
- `--section`: a true 2D section of the assembly at any plane or angle.
- `--walls`: the thinnest wall in each part and where it is.
- Overlaps are reported region by region, with penetration depth.
- Open and non-manifold meshes are flagged, and OpenSCAD warnings are shown.

**Printing**
- `--print` writes STLs oriented for printing and named by label, plus a 3MF for each
  multi-material set with its bodies kept registered, and an overhang report.
- `--bundle` now includes the print files, drops outputs from older revisions, and
  removes older bundles.

**Also**
- Variants, a `report` table of key dimensions, and a viewer with a cut plane,
  tap-to-measure and a variant switcher.
- `lib/loft.scad` builds smooth revolved shapes whose profile can change with angle.
- `setup.sh` refreshes a stale package index itself.
- Exit codes: 0 clean, 1 a part failed, 2 something was found.

**Fixed**
- `--only` left stale STLs that a later full run treated as current.
- "unchanged" meant only "same size". It now means identical geometry.
- `--cut` gave a 3D cutaway framed on the cutter cube. It now gives a 2D section.
- `--sweep` passed `true` and `false` as strings.

## 1.0

The first version: parts table, clash and hole checks, DXF cut files, bent sheet, STEP export, viewer.
