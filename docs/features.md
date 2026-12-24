# What it does

Everything the skill does, in detail. The [README](../README.md) has the short version.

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
  its travel and tilt, and follows it the whole way there, so a screw half way
  along a rail is caught even when both ends are clear. Axes can ride on one
  another (a head on a beam on a gantry). It reports any collision and the
  closest clearance. For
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

  ![The hub scan coloured by its distance from the rebuilt model: almost all within 0.2 mm](images/scan-deviation.png)
- **Lighter printed parts:** topology optimization removes the plastic that
  carries little load, for a target share of the volume, under every load case
  you list (forces, a motor's torque), keeping bores, seats and bolt faces exact
  and the part printable without supports in its print direction. It then
  compares the part before and after: stiffness per load, stress, tension
  across layers, overhangs, and grams and print time from PrusaSlicer. A printed
  bearing housing went from 57.5 g to 32.9 g and kept most of its stiffness.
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
  and attached parts come along. Move each axis with its own slider (cable chains
  and hoses follow), play the poses from the `travel` table, compare
  with the previous version in orange, and download STLs, your marks or a model
  pack for a new chat. The parts table sets each part solid, see-through,
  outline only or hidden. Published as a Claude artifact, marks save to the page
  and Claude answers on each one; as a single HTML file it works offline and
  marks are copied to the chat. Models travel as compact meshopt files named by
  content, so a phone downloads a 76-part, 800,000-triangle assembly as about
  2.5 MB once, and only changed parts after that.

  ![The markup viewer on the joystick knob example: a pinned note, a measurement, a gap under its target and a note from Claude with a reply](images/viewer-marks.png)
- **Smooth blends:** `lib/loft.scad` builds a revolved solid whose profile can
  change with angle. Use it for grips and thumb dishes that fade in without a
  crease.
- **Self-test:** builds a tiny model with planted faults and proves each check
  catches them.

---

[Back to the README](../README.md)
