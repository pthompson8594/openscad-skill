# Questions people ask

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
[Install](quickstart.md#install).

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

---

[Back to the README](../README.md)
