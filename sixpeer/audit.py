import json,subprocess
from pathlib import Path
from transport import find_ssh
remote=r'''
import csv,hashlib,json,pathlib,statistics
root=pathlib.Path('/root/ubx-sixpeer-e5c3f2fc')
phases=['a-final-68d5bb6'] if HOST.endswith('.79') else ['formal-'+p+'-'+str(s) for p in ['pair_fold','reduce8'] for s in [7168,8192,16384]]
manifest={};groups={};cases=0;raw_rows=0;trace_paths=0
for phase in phases:
 directory=root/phase;receipt=json.loads((directory/'receipt.json').read_text());assert receipt['status']=='PASS'
 items=json.loads((directory/'index.json').read_text())
 for item in items:
  row=item['row'];path=pathlib.Path(item['path']);profile=row['traffic_profile'];size=row['token_bytes'];bs=row['bs_label'];backend=row['backend'];repeat=row['repeat']
  assert row['passed'] and row['warmup']==10 and row['measured']==50 and row['directed_paths']==96
  tokens=bs//2 if profile=='a' else (bs*25//32 if profile=='pair_fold' else bs)//(2 if size==16384 else 1)
  assert row['bytes_per_rank']==6*tokens*size
  for rank in range(16):
   file=path/f'rank{rank}.timings.jsonl';raw=file.read_bytes();timings=[json.loads(line) for line in raw.splitlines()]
   assert [x['round'] for x in timings]==list(range(60))
   assert all(x['token_bytes']==size and 0<x['issue_begin']<x['drain_end'] for x in timings)
   raw_rows+=len(timings);manifest[str(file)]=hashlib.sha256(raw).hexdigest()
   model=path/f'rank{rank}.timings.jsonl.clock.json';manifest[str(model)]=hashlib.sha256(model.read_bytes()).hexdigest()
  tracefile=path/'first-hop.last.trace.json';raw=tracefile.read_bytes();trace=json.loads(raw);paths={}
  for event in trace['traceEvents']:
   if event['name']!=('Doorbell to last CQE' if backend=='urma' else 'MTE3 send'):continue
   args=event['args'];rank=event['pid'];targets=args['target_devices']
   assert args['token_bytes']==size and event['dur']>0
   for peer in targets:
    assert peer & 2 == rank & 2 and peer//4!=rank//4
    key=(rank,peer);paths[key]=paths.get(key,0)+args['bytes']//len(targets)
  assert len(paths)==96 and set(paths.values())=={tokens*size}
  trace_paths+=len(paths);manifest[str(tracefile)]=hashlib.sha256(raw).hexdigest()
  key=(profile,size,backend);groups.setdefault(key,[]).append(row);cases+=1
summary=[]
for (profile,size,backend),rows in sorted(groups.items()):
 assert {(r['repeat'],r['bs_label']) for r in rows}=={(rep,bs) for rep in range(3) for bs in (256,512)} and len(rows)==6
 small=[next(r for r in rows if r['repeat']==rep and r['bs_label']==256) for rep in range(3)]
 large=[next(r for r in rows if r['repeat']==rep and r['bs_label']==512) for rep in range(3)]
 slopes=[(b['bytes_per_rank']-a['bytes_per_rank'])/((b['slowest_rank']['mean_us']-a['slowest_rank']['mean_us'])*1000) for a,b in zip(small,large)]
 result={'host':HOST,'profile':profile,'token_bytes':size,'backend':backend,'cores':rows[0]['forwarders_per_rank'],'mem_schedule':rows[0]['mem_schedule'],'incremental_GBps':slopes}
 for bs,selected in [(256,small),(512,large)]:
  means=[r['slowest_rank']['mean_us'] for r in selected];mean=statistics.mean(means);byte_count=selected[0]['bytes_per_rank']
  result['bs'+str(bs)]={'bytes_per_card':byte_count,'mean_us':mean,'repeat_mean_range_us':[min(means),max(means)],'worst_repeat_p95_us':max(r['slowest_rank']['p95_us'] for r in selected),'per_card_effective_GBps':byte_count/(mean*1000),'aggregate_effective_GBps':16*byte_count/(mean*1000)}
 summary.append(result)
manifest_raw=(json.dumps(manifest,sort_keys=True,indent=2)+'\n').encode()
(root/'final-timing-manifest.json').write_bytes(manifest_raw)
audit={'host':HOST,'cases':cases,'raw_rank_rounds':raw_rows,'measured_rank_rounds':cases*16*50,'trace_directed_paths':trace_paths,'manifest_files':len(manifest),'manifest_sha256':hashlib.sha256(manifest_raw).hexdigest(),'summary':summary}
(root/'final-audit.json').write_text(json.dumps(audit,indent=2))
print(json.dumps(audit))
'''
results=[]
for host in ['90.90.93.79','90.90.93.188']:
 p=subprocess.run([*find_ssh(host),'python3 -'],input='HOST='+repr(host)+'\n'+remote,text=True,capture_output=True,timeout=120)
 Path('sixpeer-audit-'+host+'.stdout').write_text(p.stdout);Path('sixpeer-audit-'+host+'.stderr').write_text(p.stderr)
 assert p.returncode==0,'Evidence audit failed; inspect saved output'
 results.append(json.loads(p.stdout))
assert sum(r['cases'] for r in results)==84
print(json.dumps({'audit':'PASS','total_cases':84,'hosts':results}))
