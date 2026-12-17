from connection import jump
from prepare import work
raise SystemExit(jump(r"""
for n in {57..64}; do
(
ssh -T -o BatchMode=yes root@7.248.102.$n "bash -s -- $n" <<'NODE'
for d in /run/deepep-tilexr-pr3/out/ep64-4386490d/ab0*-*; do
test -d "$d" || continue
tag=$(basename "$d")
log=$d/out.log
if ! test -f "$log"; then echo "$1 $tag staged"; continue; fi
echo "$1 $tag imports=$(grep -c '^verified' "$log") starts=$(grep -c Initializing "$log") json=$(find "$d/results" -name '*tilexr_dispatch.json' 2>/dev/null|wc -l) npy=$(find "$d/results" -name '*.npy' 2>/dev/null|wc -l) errors=$(grep -icE 'error:|fatal:|failed:|not found|No such file|assertion|undefined symbol' "$log")"
if test "$1" = 57; then grep -iE 'error:|fatal:|failed:|not found|No such file|assertion|undefined symbol|permission denied|cannot open' "$log" | cut -c1-190 | head -6; fi
done
NODE
) &
done
wait
"""))
