"""Watch .184 for a bounded idle window; launch no tests and send no process signals."""
import argparse
import ast
import json
import os
from pathlib import Path
import runpy
import shlex
import shutil
import subprocess

MONITOR=r'''
started=time.monotonic();deadline=started+600;idle_since=None;samples=0
while True:
 row=sample();samples+=1;now=time.monotonic()
 busy=[[device['device'],device.get('pids',[])] for device in row['devices'] if device['state']=='busy']
 unknown=[device['device'] for device in row['devices'] if device['state']=='unknown']
 if not busy and not unknown:
  if idle_since is None:idle_since=now
 else:idle_since=None
 ready=idle_since is not None and now-idle_since>=30
 if ready or now>=deadline:
  processes={}
  for chain in row['chains']:
   for process_row in chain:processes[process_row['pid']]=process_row
  output={'host':'root@90.90.93.184','read_only':True,'npu_work_launched':False,'signals_sent':0,
          'ready':ready,'sample_count':samples,'elapsed_seconds':round(now-started,3),
          'idle_window_seconds':round(now-idle_since,3) if idle_since is not None else 0,
          'busy':busy,'unknown':unknown,'processes':list(processes.values())[:10],
          'scope':'sampled process occupancy only; no exclusive reservation or baseline pass established'}
  print(json.dumps(output,separators=(',',':')));break
 time.sleep(max(0,min(15,deadline-now)))
'''


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    assert json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))=={'host':'root@90.90.93.184'}
    namespace=runpy.run_path(str(Path(__file__).resolve().parents[1]/'urma_ep16/occupancy.py'))
    parts=namespace['REMOTE'].split('first=sample();')
    assert len(parts)==2
    payload=parts[0]+MONITOR;ast.parse(payload)
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh=str(win) if win.exists() else shutil.which('ssh');assert ssh
    row=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',
                        'root@90.90.93.184',shlex.join(['python3','-'])],
                       input=payload.encode(),capture_output=True,timeout=660)
    Path('ep16-baseline184-wait-idle.green.log').write_bytes(row.stdout+row.stderr)
    assert row.returncode==0,'idle-window query failed; saved ep16-baseline184-wait-idle.green.log'
    result=json.loads(row.stdout);output=json.dumps(result,separators=(',',':'))
    assert len(output.encode())<5000
    print(output)


if __name__=='__main__':main()
