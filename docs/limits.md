# Limits

What it does not do yet, and where to double-check its output.

- Round holes come out as true circles in the cut files and true cylinders in
  the STEP files. Other curves, such as rounded corners and slots, stay as
  short straight segments, as fine as the model's `$fn`.
- STEP and cut files cover flat and bent sheet, and parts rebuilt from a scan
  (turned parts and plates). Other printed parts export as STL.
- Scan to solid rebuilds turned parts and flat mating faces as clean geometry.
  Freeform castings get reference STEPs instead (an exact faceted solid and a
  simplified envelope with true holes); an editable model of one still needs
  modelling by hand from the measurements.
- Any edit costs one OpenSCAD evaluation per part to find what changed: on a
  420-part model on two cores that is about a minute, however small the edit.
  A run with no edits at all is a few seconds.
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
- Topology optimization treats the plastic as one uniform material, though a
  print is weaker between layers (it reports that stress separately), and is
  linear: no buckling, fatigue, creep or bolt preload. Its result is only as
  good as the loads you give it, and a 100 mm part takes 10 to 15 minutes.

---

[Back to the README](../README.md)
