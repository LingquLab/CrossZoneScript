"""Collect verified planning case rounds and final traces and compare all 32 ranks with exact binary hashes."""
import argparse
import concurrent.futures
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import statistics
import subprocess
import tarfile

parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
cfg=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
bs=cfg['bs'];assert bs in (32,64,128,256)
mode=cfg['profile_mode'];assert mode in ('full','core-total')
state=json.loads(Path('single-active-state.json').read_text())
receipt=json.loads(Path(f'single-bs{bs}-success.json').read_text())
assert receipt['status']=='EXITED' and all(r['exit']==0 for r in receipt['results'])
destination=Path('ep32-single-results')/state['revision']/f'bs{bs}'
destination.mkdir(parents=True,exist_ok=True)
pack='''import hashlib,json,tarfile,sys
from pathlib import Path
out=Path(sys.argv[1]); archive=out.with_suffix('.tar.gz')
summary=json.loads((out/'case-summary.json').read_text())
assert summary['passed'] and summary['trace_round']==59
files=[out/'host-result.json',out/'case-summary.json']
files+=list((out/'clock-calibration').glob('*.model'))
for d in out.glob('rank*'):
 for name in ('rounds.jsonl','core-total-records.json','dispatch.last.trace.json','clock-models.json','rdma-queues.json','route-rdma-queue.json','count-rdma-queues.json','last-round.json','acl-summary.json','summary.json','rounds.csv','cores.csv'):
  p=d/name
  if p.is_file(): files.append(p)
assert len([p for p in files if p.name=='dispatch.last.trace.json'])==16
with tarfile.open(archive,'w:gz') as tar:
 for p in files:
  assert p.is_file() and not p.is_symlink()
  tar.add(p,arcname=str(p.relative_to(out)))
print(json.dumps({'archive':str(archive),'sha256':hashlib.sha256(archive.read_bytes()).hexdigest(),'bytes':archive.stat().st_size,'files':len(files)}))
'''
def collect(item):
 index,host=item;root=state['hosts'][host]['root'];remote=receipt['results'][index]['summary']['output']
 p=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=10','root@'+host,'python3 - '+remote],input=pack,capture_output=True,text=True,timeout=180)
 assert p.returncode==0,'Read saved server collection failure'
 entry=json.loads(p.stdout)
 archive=destination/f'host{index}.tar.gz'
 q=subprocess.run(['scp','-o','BatchMode=yes','root@'+host+':'+entry['archive'],str(archive)],capture_output=True,timeout=150)
 assert q.returncode==0 and hashlib.sha256(archive.read_bytes()).hexdigest()==entry['sha256']
 target=destination/f'host{index}';target.mkdir(exist_ok=True)
 with tarfile.open(archive) as tar:
  for member in tar.getmembers():
   assert member.isfile() and not Path(member.name).is_absolute() and '..' not in Path(member.name).parts
  tar.extractall(target)
 return {'host':host,**entry,'green_archive':str(archive.resolve()),'target':str(target)}
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool: collections=list(pool.map(collect,enumerate(('90.90.93.188','90.90.93.79'))))
summaries=[json.loads((Path(r['target'])/'case-summary.json').read_text()) for r in collections]
device_names=('ubx_dispatch_ep32.o','ubx_dispatch_round_barrier.o','ubx_clock_wait.o')
matching_devices={name:summaries[0]['artifacts'][name]==summaries[1]['artifacts'][name] for name in device_names}
assert all(s['revision']==state['revision'] for s in summaries)
traces=[]
for s,c in zip(summaries,collections):
 for t in s['traces']:
  p=Path(c['target'])/('rank'+str(t['rank']))/'dispatch.last.trace.json'
  assert hashlib.sha256(p.read_bytes()).hexdigest()==t['sha256']
  traces.append({'rank':t['rank'],'file':str(p.resolve()),'sha256':t['sha256']})
assert sorted(t['rank'] for t in traces)==list(range(32))
def stats(values):
 ordered=sorted(values);position=.95*(len(ordered)-1);lower=int(position);upper=min(lower+1,len(ordered)-1)
 return {'mean_us':statistics.mean(values),'min_us':min(values),'max_us':max(values),'p95_us':ordered[lower]+(ordered[upper]-ordered[lower])*(position-lower)}
slowest=[];spans=[];skews=[];acl=[]
for r in range(10,60):
 rows=[row for s in summaries for row in s['rounds'][str(r)]]
 assert sorted(row['rank'] for row in rows)==list(range(32))
 assert len({row['target'] for row in rows})==1
 slowest.append(max(row['duration_us'] for row in rows))
 starts=[Decimal(row['start']) for row in rows];ends=[Decimal(row['end']) for row in rows]
 spans.append(float((max(ends)-min(starts))/1000));skews.append(float((max(starts)-min(starts))/1000))
 acl.extend(row['acl_us'] for row in rows)
result={'test_harness_revision':state.get('test_harness_revision'),'revision':state['revision'],'bs':bs,'passed':True,'warmup':10,'measured':50,'ranks':32,'rank_rounds':1600,
        'clock_aligned':True,'profile_mode':mode,'last_trace_round':59,'trace_count':32,'traces':traces,
        'slowest_rank':stats(slowest),'global_model_span':stats(spans),'rank_entry_skew':stats(skews),'acl':stats(acl),
        'rank_stats':sorted([r for s in summaries for r in s['ranks']],key=lambda r:r['rank']),
        'collection':str(destination.resolve()),'archives':collections,'artifacts':{c['host']:s['artifacts'] for c,s in zip(collections,summaries)},'matching_device_binaries':matching_devices}
(destination/'verified-summary.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
print(json.dumps({k:v for k,v in result.items() if k not in ('traces','archives','artifacts')},separators=(',',':')))
