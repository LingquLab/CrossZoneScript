"""Read recorded baseline occupancy failures and current ownership without repeating the test."""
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
root=Path('/root/ubx-ep16-urma-ccfe74629aad');case=root/('bs512-full-rdma31.5-server79-'+sys.argv[1])
result={'host':'root@90.90.93.79','read_only':True,'npu_work_launched':False,'signals_sent':0,
 'build_status':(root/'build-status.txt').read_text().strip(),'clock_models':len(list((case/'clock-calibration').glob('local*.model'))),
 'worker_logs':len(list(case.glob('rank*/worker.log'))),'recorded_checks':{}}
receipt=root/(case.name+'-receipt.json')
if receipt.is_file():
 row=json.loads(receipt.read_text())
 result['receipt']={key:row.get(key) for key in ('phase','error','test_passed','verified_rounds_per_rank','provenance')}
historical_unknown=set()
for phase in ('before-calibration','after-calibration'):
 path=root/(case.name+'-'+phase+'-idle-observations.json')
 if not path.is_file():continue
 samples=json.loads(path.read_text());entries=[entry for sample in samples for entry in sample['devices']]
 processes={}
 for entry in entries:
  for process_row in entry.get('processes',[]):processes[process_row['pid']]=process_row
 historical_unknown.update(entry['device'] for entry in entries if not entry['valid'])
 result['recorded_checks'][phase]={'samples':len(samples),
  'first_epoch_ms':samples[0]['epoch_ms'],'last_epoch_ms':samples[-1]['epoch_ms'],
  'busy_devices':sorted({entry['device'] for entry in entries if entry['pids']}),
  'unknown_devices':sorted({entry['device'] for entry in entries if not entry['valid']}),
  'errors':dict(Counter(entry.get('error','unrecognized response') for entry in entries if not entry['valid'])),
  'processes':list(processes.values())[:24]}
first=sample();time.sleep(1);second=sample()
result['current_samples']=[{'busy':[[r['device'],r.get('pids',[])] for r in s['devices'] if r['state']=='busy'],
 'unknown':[r['device'] for r in s['devices'] if r['state']=='unknown']} for s in (first,second)]
rows={row['pid']:row for s in (first,second) for chain in s['chains'] for row in chain}
# Include recognizable HCCL launchers even during a gap between NPU workloads.
for directory in Path('/proc').iterdir():
 if not directory.name.isdecimal():continue
 try:
  name=(directory/'comm').read_text().strip()
  selected=name in ('all_gather_test','all_reduce_test','mpirun','hydra_pmi_proxy')
  if not selected and name.startswith('python'):
   selected=(directory/'cwd').resolve(strict=True).name in ('hccl_test','batchsendrecv')
  if not selected:continue
  current=int(directory.name)
  for _ in range(5):
   if current<=1:break
   row=process(current)
   if 'ppid' not in row:break
   rows[current]=row;current=row['ppid']
 except (OSError,ValueError):continue
assert len(rows)<=160
result['current_processes']=[]
for pid,row in sorted(rows.items())[:48]:
 p=Path('/proc')/str(pid)
 try:
  row['executable_basename']=(p/'exe').resolve(strict=True).name;row['cwd_basename']=(p/'cwd').resolve(strict=True).name
  args=[part.decode(errors='replace') for part in (p/'cmdline').read_bytes().split(b'\\0') if part]
  row['script_basenames']=[Path(arg).name for arg in args if arg.endswith(('.py','.sh'))][:3]
  row['matches_this_baseline']=any(str(root) in arg for arg in args)
 except OSError:row['metadata_read_failed']=True
 result['current_processes'].append(row)
result['current_query_diagnostics']=[]
for device in sorted(historical_unknown)[:4]:
 p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=12)
 lines=[line.strip() for line in (p.stdout+p.stderr).splitlines() if re.search(r'error|failed|NPU ID|No process|Process id',line,re.I)]
 result['current_query_diagnostics'].append({'device':device,'returncode':p.returncode,'lines':lines[:5]})
output=json.dumps(result,separators=(',',':'));assert len(output.encode())<18000
print(output)
'''


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    assert args.get('host')=='root@90.90.93.79' and set(args)<= {'host','attempt'}
    attempt=args.get('attempt',1);assert type(attempt) is int and attempt in (1,2)
    helper=Path(__file__).parent.parent/'urma_ep16/occupancy.py'
    parts=runpy.run_path(str(helper))['REMOTE'].split('first=sample();');assert len(parts)==2
    payload=parts[0]+EXTRA;ast.parse(payload)
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh=str(win) if win.exists() else shutil.which('ssh');assert ssh
    run=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',
        'root@90.90.93.79',shlex.join(['python3','-I','-',str(attempt)])],input=payload.encode(),capture_output=True,timeout=150)
    Path('ep16-baseline79-bs512-state-attempt'+str(attempt)+'.green.log').write_bytes(run.stdout+run.stderr)
    assert run.returncode==0,'read-only baseline state collection failed; inspect saved log'
    row=json.loads(run.stdout);assert row['read_only'] and row['signals_sent']==0
    text=json.dumps(row,separators=(',',':'));assert len(text.encode())<18000
    print(text)


if __name__=='__main__':main()
