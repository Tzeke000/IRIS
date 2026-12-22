#!/bin/bash
# render_dog_tree.sh TAG PCT SAMPLES [build args]: render build_dog_tree.py in the capped slice, wait, leave a small JPG to look at.
R=/home/iris/IRIS
O=$R/scratch/practice/room_painting/2026-W52
T=${1:?tag}; P=${2:-50}; S=${3:-32}; shift 3
mkdir -p "$O"
U=iris-dogtree-$T-$(date +%H%M%S)
"$R/scripts/server/render.sh" "$U" /bin/sh -c "flock /tmp/iris_gpu_render.lock /home/iris/.local/bin/blender --background \
  --factory-startup --python $R/scripts/practice/room_painting/build_dog_tree.py --python-exit-code 1 -- \
  --out $O/$T.png --pct $P --samples $S $* > $O/$T.log 2>&1"
for _ in $(seq 50); do sleep 2; systemctl --user is-active -q "$U" || break; done
grep -E "Error|RENDERED|line [0-9]+" "$O/$T.log" | tail -5
grep -q RENDERED "$O/$T.log" && ffmpeg -v error -y -i "$O/$T.png" -vf "scale='min(900,iw)':-1" -q:v 5 "$O/${T}_s.jpg" && ls -l "$O/${T}_s.jpg"
