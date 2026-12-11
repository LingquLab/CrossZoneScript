"""Reuse the built baseline Host for one BS512 run and collect NIC counter changes."""
import argparse
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    path=parser.parse_args().args_file.resolve();args=json.loads(path.read_text(encoding='utf-8'))
    assert args['host']=='root@90.90.93.184' and args['bs']==512
    assert args['revision']=='ccfe74629aad0a1dc612fec11df6ac2bca5269b6'
    assert args['task_audit_revision']=='44fd4add3bed52f91c7ef5206e0ea8efbccb60db'
    assert args['audit_attempt']==5 and args['capture_nic_counters'] is True
    result=subprocess.run([sys.executable,str(Path(__file__).with_name('baseline512.py')),'--args-file',str(path)],
                          capture_output=True,timeout=720)
    Path('ep16-baseline184-counter-delta-run.green.log').write_bytes(result.stdout+result.stderr)
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh=str(win) if win.exists() else shutil.which('ssh')
    captured=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',
                             args['host'],shlex.join(['python3','-','5'])],
                            input=Path(__file__).with_name('baseline184_launch_audit_results.py').read_bytes(),
                            capture_output=True,timeout=90)
    Path('ep16-baseline184-counter-delta-results.green.log').write_bytes(captured.stdout+captured.stderr)
    assert captured.returncode==0,captured.stderr.decode(errors='replace')[-1200:]
    row=json.loads(captured.stdout);row['baseline_runner_exit_code']=result.returncode
    print(json.dumps(row,separators=(',',':')))


if __name__=='__main__':main()
