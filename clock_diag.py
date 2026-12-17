from connection import jump
from prepare import work
raise SystemExit(jump(r"""
ssh -T -o BatchMode=yes root@7.248.102.57 'cd WORK && python3 -' <<'PY'
import re,collections,pathlib
for tag in ('ab03-6bc6452','ab05-fd2f546','c101-fd2f546','c102-fd2f546'):
 d=pathlib.Path(tag)
 logs=sorted(d.glob('node*/out.log'))
 print(tag,len(logs),'logs',len(list(d.glob('node*/results/phase/*/*.npy'))),'traces')
 counts=collections.Counter()
 states=collections.defaultdict(list)
 for p in logs:
  data=p.read_text(errors='ignore')
  for m in re.finditer(r'(?i)(?:error code\s*(?:is|=|:)?\s*|error\s+)(0x[a-f0-9]+|[0-9]+)\b',data):counts[m[1]]+=1
  for key in ('aiv1 timeout','retire_urma timeout','inbox timeout','send timeout','local timeout','SIMT','out of bound','ub address','aivec error','aicore error','task timeout','vector core','MTE error'):
   counts[key]+=data.lower().count(key.lower())
  for m in re.finditer(r'MegaMoE ([a-zA-Z0-9_ ]{1,48}timeout): ([a-zA-Z0-9_= ]{4,170})',data):
   states[m[1]].append(m[2])
  if p.parent.name=='node57':
   print('where',re.findall(r'File "[^"]*/(megamoe_[a-z_]+\.py|clock_align.py|test_mega_moe.py)", line (\d+)',data)[:8])
   msgs=re.findall(r'(?i)(?:errorStr|error msg|error info|error message|fault kernel_name|error type)\s*[:=]\s*([a-z0-9_., /-]{3,110})',data)
   print('details',list(dict.fromkeys(msgs))[:4])
 print('counts',[(k,v) for k,v in counts.most_common(18) if v])
 for k,v in list(states.items())[:5]:print(k,len(v),v[:2])
from pathlib import Path
import json, math, statistics
hashes={}
for d in sorted(Path('.').glob('c10*-*')):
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

import struct,ast,collections
for d in sorted(Path('.').glob('c10*-fd2f546')):
 stats=collections.defaultdict(lambda: collections.defaultdict(list))
 for f in d.glob('node*/results/phase/*/rank*.npy'):
  bs=int(f.parent.name.split('_bs')[-1])
  with f.open('rb') as fp:
   assert fp.read(8)==b'\x93NUMPY\x01\x00'
   header=ast.literal_eval(fp.read(int.from_bytes(fp.read(2),'little')).decode())
   lanes,rows,cols=header['shape']
   assert cols==8 and header['descr']=='<i8'
   for _ in range(lanes):
    buf=fp.read(rows*64)
    count,lost=struct.unpack_from('<qq',buf)
    assert 0<=count<rows-1
    stats[bs]['lost'].append(lost)
    for first,last,kind,head,jobs,bb,flag,_ in struct.iter_unpack('<8q',buf[64:64+count*64]):
     if kind in (62,63,64):
      assert last>=first
      stats[bs][str(kind)+('_wait' if kind==63 and flag else '')].append(last-first)
 for bs,st in sorted(stats.items()):
  print(d.name,bs,'lanes',len(st['lost']),'lost',sum(st['lost']))
  for k,v in sorted(st.items()):
   if k=='lost':continue
   print(k,'count',len(v),'avg_ns',round(statistics.mean(v),2),'p50_ns',statistics.median(v),'p95_ns',sorted(v)[int(.95*(len(v)-1))])
PY
""".replace("WORK",work)))
