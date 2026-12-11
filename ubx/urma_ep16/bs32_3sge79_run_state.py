"""Recover the cleanup receipt, calibration state and current ownership; launch no NPU work."""
import argparse
import ast
import json
import os
from pathlib import Path
import runpy
import shlex
import shutil
import subprocess

EXTRA='''
from collections import Counter
from pathlib import Path
import socket
assert socket.gethostname()=='root-79'
root=Path('/root/ubx-ep16-urma-904079d14f44');case=root/'bs32-full-nda0-urma-1'
def load(path):
 if not path.is_file():return None
 assert path.stat().st_size<128000
 return json.loads(path.read_text())
result={'host':'root@90.90.93.79','read_only':True,'npu_work_launched':False,'signals_sent':0}
cleanup=load(root/'bs32-clear-observed-rdma-demo.json')
if cleanup:
 result['cleanup']={key:cleanup.get(key) for key in ('phase','cleanup_completed','ready','idle_samples','completed_epoch_ms','error')}
 result['cleanup']['signals_by_type']=dict(Counter(row['signal'] for row in cleanup['signals']))
result['case']={'exists':case.exists(),'clock_models':len(list((case/'clock-calibration').glob('local*.model'))),
 'worker_logs':len(list(case.glob('rank*/worker.log'))),'verified_records':0}
for path in case.glob('rank*/rounds.jsonl'):
 result['case']['verified_records']+=sum(json.loads(line).get('verified') is True for line in path.read_text().splitlines())
receipt=load(root/'bs32-full-nda0-urma-1-receipt.json')
if receipt:result['case']['receipt']={key:receipt.get(key) for key in ('phase','error','test_passed','occupancy_observations')}
first=sample();time.sleep(1);second=sample()
result['samples']=[{'busy':[[r['device'],r.get('pids',[])] for r in s['devices'] if r['state']=='busy'],
 'unknown':[r['device'] for r in s['devices'] if r['state']=='unknown']} for s in (first,second)]
rows={row['pid']:row for s in (first,second) for chain in s['chains'] for row in chain};assert len(rows)<=64
result['processes']=[]
for pid,row in sorted(rows.items()):
 p=Path('/proc')/str(pid)
 try:
  row['executable_basename']=(p/'exe').resolve(strict=True).name;row['cwd_basename']=(p/'cwd').resolve(strict=True).name
  args=[v.decode(errors='replace') for v in (p/'cmdline').read_bytes().split(b'\\0') if v]
  row['script_basenames']=[Path(arg).name for arg in args if arg.endswith(('.py','.sh'))][:3]
  row['matches_current_ep16_root']=any(str(root) in arg for arg in args)
 except OSError:row['metadata_read_failed']=True
 result['processes'].append(row)
output=json.dumps(result,separators=(',',':'));assert len(output.encode())<18000
print(output)
'''


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    assert json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))=={'host':'root@90.90.93.79'}
    namespace=runpy.run_path(str(Path(__file__).with_name('occupancy.py')))
    parts=namespace['REMOTE'].split('first=sample();');assert len(parts)==2
    payload=parts[0]+EXTRA;ast.parse(payload)
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh=str(win) if win.exists() else shutil.which('ssh');assert ssh
    run=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',
        'root@90.90.93.79',shlex.join(['python3','-I','-'])],input=payload.encode(),capture_output=True,timeout=100)
    Path('ep16-bs32-3sge79-run-state.green.log').write_bytes(run.stdout+run.stderr)
    assert run.returncode==0,'read-only run state collection failed; inspect retained log'
    row=json.loads(run.stdout);assert row['read_only'] and row['signals_sent']==0
    output=json.dumps(row,separators=(',',':'));assert len(output.encode())<18000
    print(output)


if __name__=='__main__':main()
