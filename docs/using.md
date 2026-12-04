# Using it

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

## Reviewing in the markup viewer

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
| ![Suggest move on the knob: slicer-style arrows on the model and exact X, Y, Z and rotation boxes in the side panel](images/viewer-move.png) | ![The knob tilted to a travel pose, with the previous version in orange where it differs](images/viewer-compare.png) |
| Drag an arrow or ring, or type exact values. Parts attached to it, here the grip ring and stalk, come along. Claude gets the move as a `translate` and `rotate` it can paste. | The poses from the `travel` table play on a slider or jump from buttons. Compare overlays the previous revision in orange and lists the parts that changed. |

<img src="images/viewer-phone.png" alt="The viewer on a phone: a pinned note on the knob in a bottom sheet with quick tags and a text box" width="300" align="right">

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

## Building around real hardware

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

---

[Back to the README](../README.md)
