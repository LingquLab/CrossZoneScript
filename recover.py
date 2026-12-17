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
ssh -T -o BatchMode=yes root@7.248.102.57 'cd WORK && python3 -' <<'PY'
from pathlib import Path
import json, math, statistics
hashes={}
for d in sorted(Path('.').glob('ab*-*')):
    files=list(d.glob('node*/out.log'))
    print(d.name,len(files),'ranks')
    if len(files)!=8: continue
    groups={}
    for f in files:
        for m0 in __import__('re').finditer(r'\{"rank": ',f.read_text(errors='ignore')):
            try: r=json.JSONDecoder().raw_decode(m0.string[m0.start():])[0]
            except ValueError: continue
            if not r.get('measurement'):continue
            bs=r['tokens_per_rank']
            rank=r['rank']
            assert r['world_size']==64 and r['cleanup_completed'] and r['dispatch']=='tilexr-udma-write'
            assert all(r[k]=='PASS' for k in ('finite_output','repeated_output','expert_counts'))
            assert r['combine']=='mte'
            m=r['measurement']
            assert not m['timer'] and m['warmups']==10 and len(m['samples'])==30
            assert rank not in groups.setdefault(bs,{})
            groups[bs][rank]=r
    for bs,g in sorted(groups.items()):
        if set(g)!=set(range(64)):print("partial",bs,len(g));continue
        times=[]
        for i in range(30):
            samples=[r['measurement']['samples'][i] for r in g.values()]
            assert all(math.isfinite(s['duration_us']) and s['duration_us']>0 and s['iteration']==i+1 for s in samples)
            times.append(max(s['duration_us'] for s in samples))
        keys=[g[i]['output_sha256'] for i in range(64)]
        print(d.name,bs,'min/p50/p95/max',*[round(x,3) for x in (min(times),statistics.median(times),sorted(times)[27]*0.45+sorted(times)[28]*0.55,max(times))],
              'dropped',sum(r['phase_trace']['dropped'] for r in g.values()),
              'new_events_ranks',sum(set((62,63,64))<=set(r['phase_trace']['events']) for r in g.values()),
              'hash_diff',sum(x!=y for x,y in zip(keys,hashes.setdefault(bs,keys))))

PY
""".replace("WORK",work)))
