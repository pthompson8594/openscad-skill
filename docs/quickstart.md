# Quickstart

From nothing to a checked, printable part in a few minutes.

## Install

**Claude apps (claude.ai, desktop or phone):** download `openscad.skill` from the
[latest release](https://github.com/pthompson8594/openscad-skill/releases), or
zip the `openscad` folder yourself. Then go to Customize > Skills > + > Create
skill > Upload a skill. Code execution must be turned on.

**Claude Code:** copy the `openscad` folder to `~/.claude/skills/`, or run:

```
npx skills add pthompson8594/openscad-skill --skill openscad
```

## First run

Ask Claude:

> Run `bash scripts/setup.sh` and then `python3 scripts/asm.py --selftest`.

Setup should end with `STL engine = wasm (Manifold)` (or `native ... (Manifold)`),
and the self-test with `selftest: PASS`. Setup installs a few packages on first
use; [security.md](security.md#what-it-installs-when-it-runs) lists them.

## Make something

Just ask for the part. For example:

- "Design a wall bracket for a 25 mm pipe, with two M5 screw holes."
- "Make a laser-cut box, 100 by 60 by 40 mm inside, from 3 mm sheet."
- "Hold a NEMA 17 motor on a printed plate with real M3 screws."
- With a scan attached: "Turn this into a solid model I can edit in SolidWorks."

Claude writes the OpenSCAD model, renders it, checks the size, volume and
collisions with numbers, and hands back the files: STL or 3MF for printing, and
drawings, cut files or STEP when you ask for them.

## Review it in 3D

Say "publish it for review". You get a 3D page where you can pin notes, measure,
check gaps and suggest moves, from a computer or a phone. Claude reads every mark
on its next turn and answers each one. See
[Reviewing in the markup viewer](using.md#reviewing-in-the-markup-viewer).

## Try an example

The `examples` folder has models to try:

- `knob.scad`: a moving joystick knob with a deliberate fault the travel check
  finds. Ask Claude to run it with `--clash --travel`.
- `gearstage.scad`: a motor, gear and bearing on real M3 screws, with a parts list.
- `box.scad`: a five-sheet laser-cut box.
- `channel.scad`: a folded sheet-metal channel.

## Next

- [Using it](using.md): how assemblies are set up, the commands, the viewer and
  the hardware library.
- [Everything it does](features.md)
- [Questions people ask](faq.md) and [Limits](limits.md)
- [Security and privacy](security.md)

---

[Back to the README](../README.md)
