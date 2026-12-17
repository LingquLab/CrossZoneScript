from connection import jump
from prepare import work
raise SystemExit(jump(r"""
for n in {57..64}; do
(
ssh -T -o BatchMode=yes root@7.248.102.$n "bash -s -- $n" <<'NODE'
if test "$1" = 57; then
 base=/share/c00996840/ai/DeepGEMM-Ascend/pr3-green64-20261212/work/ep32-718e93f0fdfb/dispatch-sized-11e3d086e1ba
 sed -n '149,174p' "$base/sdk-source/src/comm/comm_wrap.cpp" | grep -E 'bufferSize|MAX|LIMIT' | head -4
 grep -E '409[0-9]|UINT32|MiB|1024.*1024' "$base/test-source/tests/megamoe_tilexr_dispatch.py" | head -4
 nm -D "$base/sdk-install/lib64/libtile-comm.so" | grep TileXRCommInitRankWithShared
fi
timeout 12 npu-smi info | awk -v node="$1" '/Process id/{p=1} p && /^\|[[:space:]]*[0-9]/ {n++} END{print node,"table",p+0,"busy",n+0}'
for d in /run/deepep-tilexr-pr3/out/ep64-4386490d/ab03-*; do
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
