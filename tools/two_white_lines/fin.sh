cd "$(dirname "$0")"; until [ $(ls rm 2>/dev/null | wc -l) -ge 91 ] && ! pgrep -f boot.py >/dev/null; do sleep 3; done
for i in 0 1 2 3; do ../v/bin/python comp.py $i 4 & done; wait
ffmpeg -y -v error -framerate 30 -i c/%04d.png -i mix.wav -vf "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p" -colorspace bt709 -color_primaries bt709 -color_trc bt709 -c:v libx264 -preset slow -crf 17 -maxrate 14M -bufsize 20M -af volume=-1.2dB -c:a aac -b:a 256k -movflags +faststart -t 9 ../out/two_white_lines_sample.mp4; echo FIN
