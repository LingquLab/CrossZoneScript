"""Recover the failed targeted cleanup's error, action receipt and live identities without sending signals."""
import argparse
import ast
import json
import os
from pathlib import Path
import re
import runpy
import shlex
import shutil
import subprocess


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    assert json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))=={'host':'root@90.90.93.184'}
    namespace=runpy.run_path(str(Path(__file__).resolve().parents[1]/'urma_ep16/occupancy.py'))
    parts=namespace['REMOTE'].split('first=sample();');assert len(parts)==2
    payload=parts[0]+Path(__file__).with_name('baseline184_cleanup_recovery_remote.py').read_text();ast.parse(payload)
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh=str(win) if win.exists() else shutil.which('ssh');assert ssh
    completed=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',
                             'root@90.90.93.184',shlex.join(['python3','-I','-'])],
                            input=payload.encode(),capture_output=True,timeout=100)
    Path('ep16-baseline184-cleanup-recovery.green.log').write_bytes(completed.stdout+completed.stderr)
    assert completed.returncode==0,'read-only cleanup recovery failed; saved ep16-baseline184-cleanup-recovery.green.log'
    row=json.loads(completed.stdout)
    cwd=Path.cwd().resolve();roots=[p for p in (cwd,*cwd.parents)
        if p.name=='85a94db2-3a94-40ae-9a34-715a35632a19' and (p/'runs').is_dir()]
    assert len(roots)==1
    candidates=[roots[0]/'ep16-baseline184-clear-blocking-test-v2.green.log',
        roots[0]/'ep16-baseline184-clear-blocking-test.green.log',
        roots[0]/'runs/ep16-baseline184-clear-identified-hccl-test/2/execution/ep16-baseline184-clear-blocking-test-v2.green.log',
        roots[0]/'runs/ep16-baseline184-clear-identified-hccl-test/1/execution/ep16-baseline184-clear-blocking-test.green.log']
    logs=[p for p in candidates if p.is_file()];assert logs
    text=max(logs,key=lambda p:p.stat().st_mtime).read_bytes()[-16000:].decode(errors='replace')
    row['original_cleanup_errors']=[re.sub(r'[\x00-\x1f\x7f]',' ',line)[:400]
        for line in text.splitlines() if re.search(r'Traceback|Error|assert|signals|tree|identity|receipt',line,re.I)][-8:]
    output=json.dumps(row,separators=(',',':'));assert len(output.encode())<18000
    print(output)


if __name__=='__main__':main()
