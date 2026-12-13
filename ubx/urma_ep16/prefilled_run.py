"""Run the pinned prefilled diagnostic after a bounded device occupancy check."""
import argparse,json,os,shlex,shutil,subprocess
from pathlib import Path
REMOTE=r'''
set -eo pipefail
root=/root/ubx-ep16-urma-7e38314e1da4
source /usr/local/Ascend/cann-9.3.0/set_env.sh
export LD_LIBRARY_PATH="$root/runtime-install/lib:$root/runtime-install/lib64:$LD_LIBRARY_PATH"
python3 - <<'CHECK'
import subprocess,re
for d in range(16):
 r=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(d)],capture_output=True,text=True,timeout=15)
 assert r.returncode==0 and 'No process in device' in r.stdout and not re.search(r'Process id\s*:',r.stdout,re.I), 'device busy or unknown: '+str(d)
CHECK
python3 "$root/source/dispatch/dispatch-release/tests/hardware/run_prefilled_urma.py" --worker "$root/dispatch-build/ubx_prefilled_urma" --kernel "$root/dispatch-build/ubx_prefilled_urma.o" --rootinfo /root/ubx-ep16-urma-11ef6f3eb3a9/sgl-probe-topology/same_zone_across_4p-rootinfo.json --output "$root/prefilled-trial1" --timeout 1800 > "$root/prefilled-trial1-run.log" 2>&1
'''
def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',required=True);p.parse_args()
 win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe';ssh=str(win) if win.exists() else shutil.which('ssh')
 def call(command,payload=None,timeout=2100):
  return subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes','root@90.90.93.184',shlex.join(command)],input=payload,capture_output=True,timeout=timeout)
 r=call(['bash','-s'],REMOTE.encode());Path('prefilled-run.green.log').write_bytes(r.stdout+r.stderr)
 query="import json,pathlib; p=pathlib.Path('/root/ubx-ep16-urma-7e38314e1da4/prefilled-trial1'); s=p/'summary.json'; print(json.dumps({'summary':{k:{n:v for n,v in g.items() if n in ('mean_GBps','median_GBps')} for k,g in json.loads(s.read_text())['groups'].items() if k.endswith(('_mesh','_clos','_all'))} if s.exists() else None,'logs':{f.name:f.read_text(errors='replace').splitlines()[-4:] for f in p.glob('rank*.log')} if not s.exists() else {},'evidence':str(p)}))"
 q=call(['python3','-c',query],timeout=60);assert q.returncode==0
 row=json.loads(q.stdout);row['remote_exit']=r.returncode;row['revision']='7e38314e1da462218cbc84e501253b6622c08dc5'
 text=json.dumps(row);assert len(text.encode())<12000;print(text)
 raise SystemExit(0 if r.returncode==0 and row['summary'] else 10)
if __name__=='__main__':main()
