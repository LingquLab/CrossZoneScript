"""Run pinned concurrent URMA/RDMA with 13% cross-token offload after occupancy checks."""
import argparse
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess

REVISION = '141096b65d69861d89dd1cdf3888d19f5ca7546e'
ROOT = '/root/ubx-ep16-urma-'+REVISION[:12]
REMOTE = r'''
set -eo pipefail
root=__ROOT__
source /usr/local/Ascend/cann-9.3.0/set_env.sh
export LD_LIBRARY_PATH="$root/runtime-install/lib:$root/runtime-install/lib64:$LD_LIBRARY_PATH"
# URMA explicit routes require the same proven 16-rank RootInfo used by the standalone run.
export TILEXR_UDMA_ROOTINFO_PATH=/root/ubx-ep16-urma-11ef6f3eb3a9/sgl-probe-topology/same_zone_across_4p-rootinfo.json
test -r "$TILEXR_UDMA_ROOTINFO_PATH"
python3 - "$root" <<'CHECK'
import json,subprocess,re,pathlib,sys
root=pathlib.Path(sys.argv[1])
assert (root/'build-revision').read_text().strip()=='141096b65d69861d89dd1cdf3888d19f5ca7546e','retained revision mismatch'
assert (root/'build-status.txt').read_text().strip()=='complete 0','retained build incomplete'
for device in range(16):
 r=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=15)
 assert r.returncode==0 and 'No process in device' in r.stdout and not re.search(r'Process id\s*:',r.stdout,re.I), 'NPU busy or unknown: '+str(device)
for kind in ('ctx','qp'):
 r=subprocess.run(['rdma','-j','resource','show',kind],capture_output=True,text=True,timeout=15)
 assert r.returncode==0, 'RDMA occupancy query failed: '+kind
 rows=json.loads(r.stdout)
 busy=[x for x in rows if int(x.get('pid',0))>0 and str(x.get('ifname',x.get('dev','hrn5_'))).startswith('hrn5_')]
 assert not busy,'RDMA resources have process owners: '+kind
CHECK
python3 "$root/source/dispatch/dispatch-release/tests/hardware/run_prefilled_dual.py" --worker "$root/dispatch-build/ubx_prefilled_dual" --kernel "$root/dispatch-build/ubx_prefilled_dual.o" --fixture /root/ubx-ep16-urma-810350bb2a90/fixtures/ep16/bs512/expert_ids.bin --output "$root/prefilled-dual13-trial1" --timeout 1800 > "$root/prefilled-dual13-trial1-run.log" 2>&1
'''


def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
 args=json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))
 trial=args.get('trial','trial1');assert re.fullmatch('trial[1-9][0-9]*',trial)
 saved_only=args.get('saved_only',False);assert isinstance(saved_only,bool)
 label='prefilled-dual13-'+trial
 win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
 ssh=str(win) if win.exists() else shutil.which('ssh')
 def call(command,payload=None,timeout=2100):
  return subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes','root@90.90.93.184',shlex.join(command)],input=payload,capture_output=True,timeout=timeout)
 run=None
 if not saved_only:
  run=call(['bash','-s'],REMOTE.replace('__ROOT__',shlex.quote(ROOT)).replace('prefilled-dual13-trial1',label).encode())
  Path(label+'-run.green.log').write_bytes(run.stdout+run.stderr)
 query=r'''import json,pathlib,re
root=pathlib.Path('__ROOT__'); run=root/'prefilled-dual13-trial1'; p=run/'summary.json'
if p.exists():
 s=json.loads(p.read_text());s['ranks']={k:{n:v for n,v in g.items() if n in ('urma','rdma','all','mean_doorbell_skew_us','max_doorbell_skew_us','mean_overlap_us')} for k,g in s['ranks'].items()};out={'summary':s}
else:
 logs={}
 for p in [root/'prefilled-dual13-trial1-run.log',*run.glob('rank*.log')]:
  if p.is_file():
   lines=p.read_text(errors='replace').splitlines();hits=[x[-300:] for x in lines if re.search('error|fail|invalid|timeout|mismatch|requires',x,re.I)]
   logs[p.name]=hits[-5:] or lines[-3:]
 out={'summary':None,'logs':logs,'round_records':{p.name:len(p.read_text().splitlines()) for p in run.glob('rank*.jsonl')}}
out['evidence']=str(run);print(json.dumps(out))
'''
 saved=call(['python3','-c',query.replace('__ROOT__',ROOT).replace('prefilled-dual13-trial1',label)],timeout=60);assert saved.returncode==0
 row=json.loads(saved.stdout);row.update(remote_exit=run.returncode if run else None,revision=REVISION,saved_only=saved_only)
 if run and run.returncode and not (row.get('logs') or {}):row['launch_error']=(run.stdout+run.stderr).decode(errors='replace')[-1200:]
 text=json.dumps(row);assert len(text.encode())<24000;print(text)
 raise SystemExit(0 if saved_only or (run.returncode==0 and row['summary']) else 10)


if __name__=='__main__':main()
