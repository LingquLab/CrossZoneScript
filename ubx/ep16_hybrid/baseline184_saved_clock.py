"""Read the completed .184 audit's task records, clock models and Runtime API comment; launch no work."""
import argparse
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    assert args['host']=='root@90.90.93.184'
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh=str(win) if win.exists() else shutil.which('ssh')
    result=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',
                           args['host'],shlex.join(['python3','-'])],
                          input=Path(__file__).with_name('baseline184_saved_clock_remote.py').read_bytes(),
                          capture_output=True,timeout=60)
    Path('ep16-baseline184-saved-clock.green.log').write_bytes(result.stdout+result.stderr)
    assert result.returncode==0,result.stderr.decode(errors='replace')[-1200:]
    print(result.stdout.decode().strip())


if __name__=='__main__':main()
