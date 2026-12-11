"""Apply user-authorized occupant cleanup, then run the already-built NDA probe."""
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
    assert args.get('cleanup_occupants') is True and args['host']=='root@90.90.93.79'
    assert args['revision']=='9aff0811a168f312e9dd939db3bdeb54e305666e'
    root='/root/ubx-ep16-urma-'+args['revision'][:12]
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe';ssh=str(win) if win.exists() else shutil.which('ssh')
    command=['python3','-',root,str(args['attempt'])]
    cleanup=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',args['host'],shlex.join(command)],
        input=Path(__file__).with_name('nda_cleanup_remote.py').read_bytes(),capture_output=True,timeout=160)
    log=Path('ep16-nda-authorized-cleanup-'+str(args['attempt'])+'.green.log');log.write_bytes(cleanup.stdout+cleanup.stderr)
    if cleanup.returncode:raise RuntimeError('cleanup failed; evidence '+str(log))
    cleanup_row=json.loads(cleanup.stdout)
    probe=subprocess.run([sys.executable,str(Path(__file__).with_name('nda_probe.py')),'--args-file',str(path)],capture_output=True,timeout=900)
    log=Path('ep16-nda-cleaned-probe-'+str(args['attempt'])+'.green.log');log.write_bytes(probe.stdout+probe.stderr)
    if probe.returncode:raise RuntimeError('probe failed after cleanup; evidence '+str(log))
    row=json.loads(probe.stdout);assert row['collection_complete']
    row['cleanup']={key:cleanup_row[key] for key in ('initial','term_sent','kill_sent','remaining','idle_samples')}
    print(json.dumps(row,separators=(',',':')))


if __name__=='__main__':main()
