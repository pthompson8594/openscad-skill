# Model pack (format meshopt-1)

A compact copy of a model from the 3D markup viewer, made to hand to a new Claude chat or keep as a snapshot.

## What's inside
- `manifest.json`: revision, units (mm; X forward, Y outboard, Z up), and one entry per part: id, label, colour, group, `bodies` (which pose tracks move it; empty = fixed; older packs have a single `body`, -1 = fixed), `attached_to` (moves with that part), `ex` (pull-apart direction), and how to decode its file.
- `parts/<id>.<hash>.json`: each part's mesh, `{"gz": base64}`. `enc` is `meshopt` (usual) or `q16` (plain). Gunzip it to get a meshopt vertex buffer (first `vb` bytes, `nv` vertices, 8-byte stride: x, y, z as uint16 plus padding) followed by a meshopt index buffer (`ni` uint32 indices). For `q16` the same two parts are stored plain (uint16 x4 per vertex, then uint32 indices). Position = `lo + q * sc`. The hash in the name changes whenever the part changes.
- `poses.<hash>.json`: `nf` frames x `nb` bodies of 3x4 transforms (gzip, base64, float32, row-major), the named sequences, a readout per frame (`text`, or numbers in `info` named by `info_labels`) and `quick` poses. Frame 0 is the rest pose.
- `marks.json`: every mark from the viewer: notes, measurements, gaps, suggested moves, tags, replies, status. Positions in `at` are in the part's own (as-modelled) coordinates; `shown` are world coordinates at the pose the mark was made in (`pose.frame`).
- `index.html` and `meshopt_decoder.mjs`: the viewer itself. Publish these with the manifest, poses and parts folder to get the same page back.
- `tools/decode_pack.mjs`: turns the pack into STL files with Node and the bundled decoder: `node tools/decode_pack.mjs . out --frame 0` (frame 12 is full bump, see the poses file for the rest).

## For a new chat
Attach this zip and say what you want to do. The marks are the review so far; the manifest's `rev` is the design revision they refer to. Meshes are display copies with positions stored to about 0.03 mm: fine for fit, clearance and reviewing, not a substitute for the CAD source (.scad, STEP, DXF).
