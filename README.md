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

**New here? Start with the [Quickstart](docs/quickstart.md).**

## Highlights

- **Assemblies that fit together:** one parts table drives every part. Each
  run checks every pair of parts for collisions and keeps a list of clearances
  that must stay true.
- **Real hardware:** screws in lengths you can actually buy, with matching
  nuts, washers, bearings, gears and NEMA motors. Holes follow ISO 273 and fits
  follow ISO 286.
- **Moving parts:** the travel check follows each axis the whole way, not only to its
  ends, with one axis riding on another, and reports every screw, nut or bracket
  in the path, what stops it and how much clearance is left.
- **Files for making it:** STL and multi-material 3MF for printing, ISO drawings
  (PDF and DXF), flat cut files with bends for laser and plasma, STEP for sheet
  metal, and a parts list to order from.
- **Scan to solid:** turns a 3D scan into an editable model and a true STEP, or
  designs a plate that bolts to the scanned part.
- **Lighter parts:** topology optimization takes the plastic out of a printed
  part where it carries little load, keeps every hole and face exact and the
  part printable without supports, and measures the result in a slicer.
- **Markup viewer:** review the model in 3D on a computer or phone, pin notes,
  measure and suggest moves. Claude reads every mark and answers it.
- **Knows what changed:** compares each version with the last, lists what to
  reprint, and keeps a design log so a new chat can pick up the project.

![The markup viewer on the joystick knob example: a pinned note, a measurement, a gap under its target and a note from Claude with a reply](docs/images/viewer-marks.png)

## Install

**Claude apps:** download `openscad.skill` from the
[latest release](https://github.com/pthompson8594/openscad-skill/releases), then
go to Customize > Skills > + > Create skill > Upload a skill. Code execution must
be turned on.

**Claude Code:**

```
npx skills add pthompson8594/openscad-skill --skill openscad
```

Then ask for a part. The [Quickstart](docs/quickstart.md) covers the first run
and some requests to try.

## Documentation

| | |
|---|---|
| [Quickstart](docs/quickstart.md) | Install, first run, first part |
| [Using it](docs/using.md) | Assemblies, commands, the markup viewer, real hardware |
| [Everything it does](docs/features.md) | The full feature list |
| [Questions people ask](docs/faq.md) | Scans, machine shops, phones, and how to help test it |
| [Limits](docs/limits.md) | What it doesn't do yet, and what to double-check |
| [Security and privacy](docs/security.md) | What it installs, what it downloads, and how it handles untrusted files |
| [Changelog](CHANGELOG.md) | What changed in each version |
| [Releasing](docs/releasing.md) | For maintainers |

The skill makes no network requests of its own and collects nothing. On first
use it installs a few packages, which are listed in
[security.md](docs/security.md#what-it-installs-when-it-runs).

## Licence

Created by Patrick Thompson ([pthompson8594](https://github.com/pthompson8594)).

MIT: use, change and share it freely, including commercially. Copies and
substantial portions must keep the copyright notice and licence text in
`LICENSE`. Versions up to 2.8.2 were released under MIT No Attribution (MIT-0),
and copies of those stay under it.

The fast engine (`openscad-wasm-prebuilt`, a WebAssembly build of OpenSCAD,
GPL-2.0) and the other packages the skill installs are not part of this
repository. `setup.sh` downloads them on first use, under their own licences.
