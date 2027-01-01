# The Seventh Ball (M#27146)

Source of the vertical (1080x1920) match film: Los Reyes Jaipur 219/7 chasing at
St George's Park. Everything in it is generated: 3D in Blender Cycles, graphics on
an HTML canvas, score through FluidSynth, sound effects in NumPy, voice with Kokoro.

The bot does not import any of this.

## Inputs, under `$SEVENTH_BALL_WORK`

| Path | What | Licence |
| --- | --- | --- |
| `an/` | PyPI wheel `anny` 0.6.2, unpacked (MakeHuman base body, rig, weights) | CC0 data |
| `kokoro.onnx` | the parts of npm `kokoro-q8-shards` 1.0.0, joined | Apache-2.0 |
| `npm/kjs/` | npm `kokoro-js` 1.2.1, unpacked (voices) | Apache-2.0 |
| `photos/` | `sammy.png`, `nortje.png`, `taylor.png` from the owner | not in the repo |
| `ov/` | `web/*`, the crests from `assets/cmu_s7`, the fonts from `assets/fonts`, `tl.js` | |

Python needs `bpy scipy scikit-image opencv-python-headless mido onnxruntime
phonemizer-fork espeakng-loader`; the system needs `ffmpeg fluidsynth
fluid-soundfont-gm` and Node with Playwright.

## Steps

1. `kit.py` draws the jerseys, big-screen states and LED ring.
2. `all.sh OUT SAMPLES WxH` renders every 3D shot, four at a time, and resumes where
   it stopped. The film used `4 576x1024`, about 70 minutes on 4 cores.
   `NOMB=1 ./all.sh OUT 1 216x384` is a five-minute animatic.
3. `vo.py`, `score.py`, `sfx.py` make the voice, the music and `au/mix.wav`.
4. `cut.py` cuts out the photos, `grade.py SRC DST PART PARTS` grades the frames,
   `comp.js GRADED OUT PART PARTS` adds the graphics.
5. `finish.sh RENDERS NAME CRF` runs `grade.py`, `comp.js` and `ffmpeg` in one go. The film
   used CRF 20.

`tl.py` is the timeline every step reads: shot lengths and the frames of each bat
contact. `shots.py` has one function per shot (camera, players, ball, speed). The
match state on the scorebug is `SEQ` in `web/ov.js`.

The photos appear only on the player cards, in the close-up of the eyes and in the
finale, with nothing changed but the background and the grade. The players in the 3D
scenes are generic figures in team kit, not likenesses.
