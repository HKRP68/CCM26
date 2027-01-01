#!/bin/bash
# finish.sh renderDir tag crf
SRC="$(dirname "$(readlink -f "$0")")"; cd "$SEVENTH_BALL_WORK"
for i in 0 1 2 3; do "${PY:-python3}" "$SRC"/grade.py $1 g_$2 $i 4 & done; wait
for i in 0 1 2 3; do node "$SRC"/comp.js g_$2 c_$2 $i 4 & done; wait
ls c_$2/*.jpg | wc -l
mkdir -p out; ffmpeg -y -v error -framerate 24 -i c_$2/%05d.jpg -i au/mix.wav -vf "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p" -colorspace bt709 -color_primaries bt709 -color_trc bt709 -c:v libx264 -preset medium -crf $3 -maxrate 5.8M -bufsize 11M -af loudnorm=I=-14:TP=-1.2:LRA=14 -ar 48000 -c:a aac -b:a 256k -movflags +faststart -shortest out/$2.mp4
ls -la out/$2.mp4; echo FINISHED
