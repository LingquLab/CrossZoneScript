"""Read completed clean-control evidence and two live occupancy samples without signals or tests."""
import argparse
import ast
import json
import os
from pathlib import Path
import runpy
import shlex
import shutil
import subprocess


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    assert json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))=={'host':'root@90.90.93.184'}
    namespace=runpy.run_path(str(Path(__file__).resolve().parents[1]/'urma_ep16/occupancy.py'))
    parts=namespace['REMOTE'].split('first=sample();');assert len(parts)==2
    payload=parts[0]+Path(__file__).with_name('baseline184_clean_path_recovery_remote.py').read_text();ast.parse(payload)
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh=str(win) if win.exists() else shutil.which('ssh');assert ssh
    completed=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',
                             'root@90.90.93.184',shlex.join(['python3','-I','-'])],
                            input=payload.encode(),capture_output=True,timeout=100)
    Path('ep16-baseline184-clean-path-recovery.green.log').write_bytes(completed.stdout+completed.stderr)
    assert completed.returncode==0,'read-only recovery failed; inspect saved log before another action'
    row=json.loads(completed.stdout)
    assert row['read_only'] and row['signals_sent']==0 and not row['npu_work_launched']
    output=json.dumps(row,separators=(',',':'));assert len(output.encode())<18000
    print(output)


if __name__=='__main__':main()
