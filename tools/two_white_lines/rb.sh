cd "$(dirname "$0")"
for i in 0 1 2; do L=$(seq -s, $i 3 90); (THREADS=1 ../v/bin/python boot.py rb $L 8 66 > rb$i.log 2>&1; MASK=1 THREADS=1 ../v/bin/python boot.py rm $L 3 66 > rm$i.log 2>&1) & done; wait; echo ALLDONE
