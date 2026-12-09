"""Reuse verified current-branch BS32 and run only BS64/128/256; report unsupported BS512 explicitly."""
import argparse
import json
from pathlib import Path
import re
import statistics
import subprocess
import sys

parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
cfg=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
n=Path(cfg['namespace']);assert re.fullmatch(r'ep32-source-plan-[a-z0-9-]+',str(n))
state=json.loads((n/'prepare-state.json').read_text());binding=json.loads((n/'device-binding.json').read_text())
assert state['revision']==cfg['revision']==binding['revision']=='962f62f9ec4a42c8db5282219ce0cd3c1e13e77b'
assert state['status']=='EXITED' and binding['matching_device_binaries']
assert cfg.get('clear_occupancy_authorized') is True
receipt=n/'sizes-matrix-state.json';assert not receipt.exists(),'Inspect existing matrix before repeating'
collected=n/'collection'/state['revision']/'bs32'
prior=json.loads((collected/'verified-summary.json').read_text())
assert prior['passed'] and prior['revision']==state['revision'] and prior['bs']==32 and prior['trace_count']==32
assert prior['clock_aligned'] and prior['profile_mode']=='full' and prior['measured']==50 and prior['warmup']==10
assert prior['control_cq_tail_verified'] and prior['source_plan_actual_frames'] and prior['source_plan_wire_bytes']==10240
for entry in binding['hosts']:
 assert prior['artifacts'][entry['host']]['ubx_dispatch_ep32.o']==entry['hashes']['ubx_dispatch_ep32.o']
def stats(values):
 ordered=sorted(values);position=.95*(len(values)-1);lo=int(position);hi=min(lo+1,len(values)-1)
 return dict(mean_us=statistics.mean(values),min_us=min(values),max_us=max(values),p95_us=ordered[lo]+(ordered[hi]-ordered[lo])*(position-lo))
values=[]
for host in (0,1):
 summary=json.loads((collected/('host'+str(host))/'case-summary.json').read_text())
 assert summary['passed'] and summary['revision']==state['revision'] and summary['bs']==32
 values.extend(row['duration_us'] for rows in summary['rounds'].values() for row in rows)
assert len(values)==1600
record=dict(revision=state['revision'],status='RUNNING',stage='reuse-bs32',cases=[dict(bs=32,passed=True,reused=True,
 rank_span=stats(values),slowest_rank=prior['slowest_rank'],trace_count=32,last_trace_round=59,
 source_plan_wire_bytes=10240,collection=str(collected.resolve()))],
 unsupported=[dict(bs=512,status='unsupported',reason='Current operator, Host and fixtures support at most BS256')])
def save():receipt.write_text(json.dumps(record,indent=2),encoding='utf-8')
save()
def phase(label,entry,args,timeout):
 record['stage']=label;save()
 args_file=n/('matrix-'+label+'-args.json');args_file.write_text(json.dumps(args),encoding='utf-8')
 p=subprocess.run([sys.executable,str(Path(__file__).with_name(entry)),'--args-file',str(args_file)],capture_output=True,timeout=timeout)
 (n/('matrix-'+label+'.stdout')).write_bytes(p.stdout);(n/('matrix-'+label+'.stderr')).write_bytes(p.stderr)
 assert p.returncode==0,label+' failed; inspect retained per-case evidence before repeating'
 return json.loads(p.stdout)
try:
 for bs in (64,128,256):
  run=phase('run-bs'+str(bs),'run_bs32.py',dict(namespace=str(n),bs=bs,attempt=1,clear_occupancy_authorized=True,verify_control_cq_tail=True),1100)
  assert run['revision']==state['revision'] and run['bs']==bs and all(r['exit']==0 for r in run['results'])
  result=phase('collect-bs'+str(bs),'collect_bs32.py',dict(namespace=str(n),bs=bs,verify_control_cq_tail=True,verify_actual_frames=True),600)
  assert result['passed'] and result['revision']==state['revision'] and result['bs']==bs
  record['cases'].append(dict(bs=bs,passed=True,reused=False,rank_span=result['rank_span'],slowest_rank=result['slowest_rank'],
   trace_count=result['trace_count'],last_trace_round=result['last_trace_round'],source_plan_wire_bytes=result['source_plan_wire_bytes'],
   destination=result['destination'],control_cq_checks=result['control_cq_checks'],mte_checks=result['mte_checks']))
  save()
 record.update(status='EXITED',stage='complete');save()
except Exception as error:
 record.update(status='FAILED',error=str(error));save()
 raise
print(json.dumps(record,separators=(',',':')))
