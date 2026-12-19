# Security and privacy

- **No telemetry.** The scripts make no network requests of their own. The only
  downloads are package installs on first run (see [what it installs](security.md#what-it-installs-when-it-runs)) and, when you open a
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
  packages (listed under [what it installs](security.md#what-it-installs-when-it-runs)) install at their latest versions. In a locked-down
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
- For topology optimization only (`scripts/topopt.py`): `trimesh`, `scipy`,
  `scikit-image`, `pyamg`, `rtree` and `shapely` from PyPI on its first run
  (`manifold3d` for bed ties and its self-test). Measuring grams and print time uses
  PrusaSlicer if it is installed; the skill does not install it.
- BOSL2 v2.0.768 from GitHub (`bash scripts/get_bosl2.sh`, about 6 MB) into
  OpenSCAD's user library folder, only for models that use it or the hardware
  layer.

The viewer page loads three.js and its TransformControls (and fflate when you
download a zip) from jsDelivr, unpkg as fallback, each pinned with an integrity
hash. It makes no other network requests. Building it uses `meshoptimizer` from
PyPI to pack the meshes; without it the parts are stored plain (larger, same
geometry).

---

[Back to the README](../README.md)
