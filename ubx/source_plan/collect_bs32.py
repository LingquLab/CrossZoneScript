"""Collect verified planning case rounds and final traces and compare all 32 ranks with exact binary hashes."""
import argparse
import concurrent.futures
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import statistics
import re
import shutil
import subprocess
import tarfile

parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
cfg=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
namespace=Path(cfg['namespace']);assert re.fullmatch(r'ep32-source-plan-[a-z0-9-]+',str(namespace))
bs=cfg.get('bs',32);assert bs in (32,64,128,256)
mode='full'
state=json.loads((namespace/'prepare-state.json').read_text())
receipt=json.loads((namespace/('bs'+str(bs)+'-success.json')).read_text())
binding=json.loads((namespace/'device-binding.json').read_text())
inventory=json.loads(Path(__file__).with_name('env_list.json').read_text())
hosts=[r['host'] for r in inventory['environments']]
assert receipt['revision']==binding['revision']==state['revision'] and binding['matching_device_binaries']
assert receipt['status']=='EXITED' and all(r['exit']==0 for r in receipt['results'])
destination=namespace/'collection'/state['revision']/f'bs{bs}'
destination.mkdir(parents=True,exist_ok=True)
pack='''import hashlib,json,tarfile,sys
from pathlib import Path
out=Path(sys.argv[1]); archive=out.with_suffix('.tar.gz')
summary=json.loads((out/'case-summary.json').read_text())
assert summary['passed'] and summary['trace_round']==59
files=[out/'host-result.json',out/'case-summary.json']
files+=list((out/'clock-calibration').glob('*.model'))
for d in out.glob('rank*'):
 for name in ('rounds.jsonl','core-total-records.json','dispatch.last.trace.json','clock-models.json','rdma-queues.json','source-plan-rdma-queues.json','count-rdma-queues.json','last-round.json','acl-summary.json','summary.json','rounds.csv','cores.csv'):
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
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool: collections=list(pool.map(collect,enumerate(hosts)))
summaries=[json.loads((Path(r['target'])/'case-summary.json').read_text()) for r in collections]
device_names=('ubx_dispatch_ep32.o','ubx_dispatch_round_barrier.o','ubx_clock_wait.o')
matching_devices={name:summaries[0]['artifacts'][name]==summaries[1]['artifacts'][name] for name in device_names}
assert all(matching_devices.values())
assert all(s['revision']==state['revision'] and s['mte_counts_verified'] and s['clock_aligned'] for s in summaries)
assert sum(len(s['mte_issue_counts']) for s in summaries)==1536
control_cq_tail=all(s.get('control_cq_tail_verified',False) for s in summaries)
control_cq_checks=sum(s.get('control_cq_checks',0) for s in summaries)
actual_frames=all(s.get('source_plan_frame_layout')=='actual_tokens_v1' for s in summaries)
lengths=[128+64*(bs//24+int(core<bs%24)) for core in range(24)]
if cfg.get('verify_actual_frames'):
 assert actual_frames
 assert all(s['source_plan_wire_bytes']==2*sum(lengths) and s['source_plan_frame_lengths']==lengths for s in summaries)

if cfg.get('verify_control_cq_tail'):
 assert control_cq_tail and control_cq_checks==1280
traces=[]
for s,c in zip(summaries,collections):
 for t in s['traces']:
  p=Path(c['target'])/('rank'+str(t['rank']))/'dispatch.last.trace.json'
  assert hashlib.sha256(p.read_bytes()).hexdigest()==t['sha256']
  trace=json.loads(p.read_bytes());metadata=trace['metadata']
  assert metadata['source_plan_protocol']=='source_plan_v1' and metadata['receiver_schedule']=='count_prefix_sources_v1'
  assert metadata['round']==59 and metadata['revision']==state['revision'] and metadata['clock_aligned']
  if actual_frames:
   assert metadata['source_plan_frame_layout']=='actual_tokens_v1' and metadata['source_plan_frame_lengths']==lengths
   assert metadata['source_plan_wire_bytes']==2*sum(lengths) and metadata['source_plan_slot_bytes']==1152
  traces.append({'rank':t['rank'],'file':str(p.resolve()),'sha256':t['sha256']})
assert sorted(t['rank'] for t in traces)==list(range(32))
def stats(values):
 ordered=sorted(values);position=.95*(len(ordered)-1);lower=int(position);upper=min(lower+1,len(ordered)-1)
 return {'mean_us':statistics.mean(values),'min_us':min(values),'max_us':max(values),'p95_us':ordered[lower]+(ordered[upper]-ordered[lower])*(position-lower)}
slowest=[];spans=[];skews=[];acl=[];rank_durations=[]
for r in range(10,60):
 rows=[row for s in summaries for row in s['rounds'][str(r)]]
 assert sorted(row['rank'] for row in rows)==list(range(32))
 assert len({row['target'] for row in rows})==1
 slowest.append(max(row['duration_us'] for row in rows))
 rank_durations.extend(row['duration_us'] for row in rows)
 starts=[Decimal(row['start']) for row in rows];ends=[Decimal(row['end']) for row in rows]
 spans.append(float((max(ends)-min(starts))/1000));skews.append(float((max(starts)-min(starts))/1000))
 acl.extend(row['acl_us'] for row in rows)
result={'test_harness_revision':state.get('test_harness_revision'),'revision':state['revision'],'bs':bs,'passed':True,'warmup':10,'measured':50,'ranks':32,'rank_rounds':1600,
        'clock_aligned':True,'profile_mode':mode,'last_trace_round':59,'trace_count':32,'traces':traces,
        'rank_span':stats(rank_durations),'slowest_rank':stats(slowest),'global_model_span':stats(spans),'rank_entry_skew':stats(skews),'acl':stats(acl),
        'rank_stats':sorted([r for s in summaries for r in s['ranks']],key=lambda r:r['rank']),
        'collection':str(destination.resolve()),'archives':collections,'artifacts':{c['host']:s['artifacts'] for c,s in zip(collections,summaries)},'matching_device_binaries':matching_devices}
result.update(source_plan_protocol='source_plan_v1',source_plan_qps_per_rank=48,source_plan_frame_bytes=1152,
              mte_counts_verified=True,mte_checks=1536,control_cq_tail_verified=control_cq_tail,control_cq_checks=control_cq_checks,source_plan_actual_frames=actual_frames,source_plan_wire_bytes=summaries[0].get('source_plan_wire_bytes'),device_binding=binding,environment=json.loads((namespace/'preflight.json').read_text()))
(destination/'verified-summary.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
# Export only the final traces and a compact manifest to the user's result directory.
trace_destination=Path(r'D:\ChenBohao\09-Tackle\01-BUX-disp-comb\result-trace')/('ep32-source-plan-'+state['revision'][:7]+'-bs'+str(bs)+'-84-184-round59')
trace_destination.mkdir(parents=True,exist_ok=True)
manifest_entries=[]
for entry in sorted(traces,key=lambda t:t['rank']):
 target=trace_destination/('rank'+str(entry['rank']))/'dispatch.last.trace.json'
 target.parent.mkdir(exist_ok=True)
 if target.exists():
  assert hashlib.sha256(target.read_bytes()).hexdigest()==entry['sha256'],'Existing trace differs; preserve it'
 else: shutil.copyfile(entry['file'],target)
 assert hashlib.sha256(target.read_bytes()).hexdigest()==entry['sha256']
 manifest_entries.append(dict(rank=entry['rank'],file=str(target.relative_to(trace_destination)),sha256=entry['sha256']))
manifest=dict(revision=state['revision'],bs=bs,round=59,trace_count=32,sha256_verified=True,traces=manifest_entries,
              slowest_rank=result['slowest_rank'],source_plan_protocol='source_plan_v1',clock_aligned=True,profile_mode='full')
manifest_path=trace_destination/'ep32-source-plan-last-trace-manifest.json'
manifest_path.write_text(json.dumps(manifest,indent=2),encoding='utf-8')
print(json.dumps(dict(revision=state['revision'],bs=bs,passed=True,warmup=10,measured=50,rank_rounds=1600,
 trace_count=32,last_trace_round=59,clock_aligned=True,profile_mode='full',mte_checks=1536,mte_counts_verified=True,
 rank_span=result['rank_span'],slowest_rank=result['slowest_rank'],rank_entry_skew=result['rank_entry_skew'],matching_device_binaries=matching_devices,
 source_plan_qps_per_rank=48,control_cq_tail_verified=control_cq_tail,control_cq_checks=control_cq_checks,source_plan_actual_frames=actual_frames,source_plan_wire_bytes=summaries[0].get('source_plan_wire_bytes'),destination=str(trace_destination.resolve()),manifest=str(manifest_path.resolve())),separators=(',',':')))
