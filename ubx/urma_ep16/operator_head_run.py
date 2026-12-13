"""Run the raw-input 8P operator head on idle EP16 devices and return bounded summaries."""
import argparse
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess

REMOTE = r'''
set -eo pipefail
root=__ROOT__
source /usr/local/Ascend/cann-9.3.0/set_env.sh
export LD_LIBRARY_PATH="$root/runtime-install/lib:$root/runtime-install/lib64:$LD_LIBRARY_PATH"
export TILEXR_UDMA_ROOTINFO_PATH=/root/ubx-ep16-urma-11ef6f3eb3a9/sgl-probe-topology/same_zone_across_4p-rootinfo.json
test -r "$TILEXR_UDMA_ROOTINFO_PATH"
test -x "$root/dispatch-build/ubx_operator_head"
test -r "$root/dispatch-build/ubx_operator_head.o"
python3 - <<'CHECK'
import json,subprocess,re
for device in range(16):
 r=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=15)
 assert r.returncode==0 and 'No process in device' in r.stdout and not re.search(r'Process id\s*:',r.stdout,re.I),'NPU busy or unknown: '+str(device)
for kind in ('ctx','qp'):
 r=subprocess.run(['rdma','-j','resource','show',kind],capture_output=True,text=True,timeout=15)
 assert r.returncode==0,'RDMA occupancy query failed: '+kind
 assert not [x for x in json.loads(r.stdout) if int(x.get('pid',0))>0 and str(x.get('ifname',x.get('dev','hrn5_'))).startswith('hrn5_')],'RDMA occupied: '+kind
CHECK
python3 "$root/source/dispatch/dispatch-release/tests/hardware/run_operator_head.py" --worker "$root/dispatch-build/ubx_operator_head" --kernel "$root/dispatch-build/ubx_operator_head.o" --fixture /root/ubx-ep16-urma-810350bb2a90/fixtures/ep16/bs512/expert_ids.bin --output "$root/operator-head-__TRIAL__" --timeout 1800 > "$root/operator-head-__TRIAL__-run.log" 2>&1
'''


def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
 args=json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))
 revision=args['revision'];assert re.fullmatch('[0-9a-f]{40}',revision)
 trial=args.get('trial','trial1');assert re.fullmatch('trial[0-9]+',trial)
 saved_only=args.get('saved_only',False);assert isinstance(saved_only,bool)
 root='/root/ubx-ep16-urma-'+revision[:12]
 win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
 ssh=str(win) if win.exists() else shutil.which('ssh')
 def call(command,payload=None,timeout=2100):
  return subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes','root@90.90.93.184',shlex.join(command)],input=payload,capture_output=True,timeout=timeout)
 run=None
 if not saved_only:
  script=REMOTE.replace('__ROOT__',shlex.quote(root)).replace('__TRIAL__',trial)
  run=call(['bash','-s'],script.encode())
  Path('operator-head-'+trial+'.green.log').write_bytes(run.stdout+run.stderr)
 query=r'''import hashlib,json,pathlib,re,importlib.util,statistics
root=pathlib.Path('__ROOT__');run=root/'operator-head-__TRIAL__';p=run/'summary.json'
out={'evidence':str(run)}
if p.exists():
 out['summary']=json.loads(p.read_text())
 out['trace_files']={str(f.relative_to(run)):{'bytes':f.stat().st_size,'sha256':hashlib.sha256(f.read_bytes()).hexdigest()} for f in run.rglob('*trace*.jsonl')}
else:
 out['summary']=None
 cases=[]
 for f in run.glob('*/summary.json'):
  s=json.loads(f.read_text());cases.append({k:s[k] for k in ('groups','bs','aggregate')})
 out['completed_cases']=cases
 logs={}
 for f in [root/'operator-head-__TRIAL__-run.log',*run.rglob('rank*.log')]:
  if not f.is_file():continue
  lines=f.read_text(errors='replace').splitlines();hits=[x[-280:] for x in lines if re.search('error|fail|invalid|timeout|mismatch|requires',x,re.I)]
  if hits:logs[str(f.relative_to(root))]=list(dict.fromkeys(hits[:4]+hits[-3:]))
 out['logs']=dict(list(logs.items())[:17])
 out['round_records']={str(f.relative_to(run)):len(f.read_text().splitlines()) for f in run.rglob('rank*.jsonl') if 'trace' not in f.name}
 spec=importlib.util.spec_from_file_location('head_report',root/'source/dispatch/dispatch-release/tests/hardware/run_operator_head.py')
 report=importlib.util.module_from_spec(spec);spec.loader.exec_module(report)
 latest={}
 for f in sorted(run.glob('groups4-bs512/rank*.jsonl.cq.jsonl')):
  lines=f.read_text().splitlines()
  if lines:latest[f.stem]=report.completion_round(json.loads(lines[-1]))
 out['last_attempt_completion']={'scope':'last attempted round; not a steady-state performance baseline','rank_count':len(latest),'transports':{}}
 for name in ('urma','rdma','all'):
  values=[r[name] for r in latest.values()];valid=[r for r in values if r['transfer_us'] is not None]
  out['last_attempt_completion']['transports'][name]={'completed_ranks':len(valid),'active_queues':sum(r['active_queues'] for r in values),'completed_queues':sum(r['completed_queues'] for r in values),'failed_queues':sum(r['failed_queues'] for r in values),'mean_rank_bytes':statistics.mean(r['bytes'] for r in values) if values else None,'completed_rank_latency_us':report.stats([r['transfer_us'] for r in valid]) if valid else None,'mean_completed_rank_GBps':statistics.mean(r['GBps'] for r in valid) if valid else None}
 out['failure_samples']=[]
 for f in sorted(run.rglob('rank0.jsonl.failure.json')):
  d=json.loads(f.read_text());out['failure_samples'].append(dict(file=str(f.relative_to(run)),phase=d['phase'],rank=d['rank'],round=d['round'],core_words=d['core_words'][:2]+d['core_words'][-1:],queue_words=d['queue_words'][:6]+d['queue_words'][-2:]))
 out['trace_files']={str(f.relative_to(run)):{'bytes':f.stat().st_size} for f in run.rglob('*.jsonl.trace.jsonl')}

print(json.dumps(out))
'''
 saved=call(['python3','-c',query.replace('__ROOT__',root).replace('__TRIAL__',trial)],timeout=90)
 assert saved.returncode==0
 row=json.loads(saved.stdout);row.update(saved_only=saved_only,remote_exit=run.returncode if run else None,revision=revision)
 if run and run.returncode and not row.get('logs'):row['launch_error']=(run.stdout+run.stderr).decode(errors='replace')[-1000:]
 # Full per-core trace remains on the server. Export aggregate timings and trace hashes only.
 traces=row.get('trace_files',{});row['trace_count']=len(traces)
 if traces:row['trace_sample']=dict(list(traces.items())[:4]);del row['trace_files']
 result=json.dumps(row);assert len(result.encode())<26000
 print(result)
 raise SystemExit(0 if saved_only or (run.returncode==0 and row['summary']) else 10)


if __name__=='__main__':main()
