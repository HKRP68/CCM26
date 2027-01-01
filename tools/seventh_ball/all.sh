#!/bin/bash
# all.sh outdir samples res   render every shot, 4 single-thread workers, resumable
cd "$(dirname "$(readlink -f "$0")")"; mkdir -p $1
printf '%s\n' aerial b3a b5a c_arms nba b3b b5b b1a t_run b2b t_erupt b1b nbb b4a t_hit t_crowd b2a b5c t_dug t_ball c_mob t_rel b4b grip b4c gloves t_rope | xargs -P4 -I{} sh -c "THREADS=1 "${PY:-python3}" shots.py {} $1 all $2 $3 >> $1/{}.log 2>&1"
echo ALLDONE
