from connection import jump
from prepare import work
raise SystemExit(jump(r"""
for n in {57..64}; do
(
ssh -T -o BatchMode=yes root@7.248.102.$n "bash -s -- $n" <<'NODE'
timeout 12 npu-smi info | awk -v node="$1" '/Process id/{p=1} p && /^\|[[:space:]]*[0-9]/ {n++} END{print node,"table",p+0,"busy",n+0}'
echo "$1 owned_processes=$(ls -l /proc/[0-9]*/cwd 2>/dev/null | grep -c 'ep64-4386490d/ab0')"
for d in /run/deepep-tilexr-pr3/out/ep64-4386490d/ab05-* /share/c00996840/ai/DeepGEMM-Ascend/pr3-green64-20261212/work/ep64-4386490d/ab03-6bc6452/node$1; do
test -d "$d" || continue
tag=$(basename "$d")
log=$d/out.log
if ! test -f "$log"; then echo "$1 $tag staged"; continue; fi
echo "$1 $tag imports=$(grep -c '^verified' "$log") starts=$(grep -c Initializing "$log") json=$(find "$d/results" -name '*tilexr_dispatch.json' 2>/dev/null|wc -l) npy=$(find "$d/results" -name '*.npy' 2>/dev/null|wc -l) errors=$(grep -icE 'error:|fatal:|failed:|not found|No such file|assertion|undefined symbol' "$log")"
python3 - "$log" "$1" <<'PY'
import sys,json,re,collections
rows=collections.Counter()
errs=collections.Counter()
for line in open(sys.argv[1],errors='ignore'):
 for m in re.finditer(r'\{"rank": ',line):
  try: r=json.JSONDecoder().raw_decode(line[m.start():])[0]
  except ValueError:continue
  if r.get('measurement') and len(r['measurement']['samples'])==30:rows[r['tokens_per_rank']]+=1
 for k in ['507015','timeout','AssertionError','RuntimeError','ValueError','fatal error','device task','out of memory']:
  if k in line: errs[k]+=1
print(sys.argv[2],sys.argv[1].split('/')[-2],dict(rows),dict(errs))
PY
done
NODE
) &
done
wait
"""))
