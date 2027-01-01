# Two White Lines (9-second sample)

A moving-poster version of the Season 7 finish. It replaces the style of
`tools/seventh_ball`, which the owner did not like: no 3D players, and no
synthetic commentary.

| File | What it does |
|---|---|
| `boot.py OUT FRAMES SAMPLES SCALE` | Blender shot of the no-ball step. `MASK=1` renders the leg mask. |
| `rb.sh` | Renders all 91 frames of that shot and its masks. |
| `comp.py PART PARTS` | Titles, chase card and hero cards, 30 fps, 270 frames. Player photos are only relit and graded. |
| `snd.py` | Drums, strings, effects and crowd. There is no voice track. |
| `fin.sh` | Waits for the renders, composites and encodes. |

The scripts run from a folder `s2/` inside the work folder described in
`tools/seventh_ball/README.md`. They reuse its cut-outs (`ov/*.png`, made by `cut.py`),
its fonts and `film/sfx.py`. `snd.py` has the session's work folder written in `B0`; change it.
Player photos and video are not committed.
