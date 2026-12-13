"""Download the retained BS512 final-round traces to the green-local task directory."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True)
    parser.parse_args()
    destination = Path.cwd()/'operator-head-bs512-traces-bc219de'
    destination.mkdir(exist_ok=True)
    windows = Path(os.environ.get('WINDIR', 'C:/Windows'))/'System32/OpenSSH/scp.exe'
    scp = str(windows) if windows.exists() else shutil.which('scp')
    source = ('root@90.90.93.184:/root/ubx-ep16-urma-bc219de017e5/'
              'operator-head-trial3/groups4-bs512/rank*.jsonl.trace.jsonl')
    result = subprocess.run([scp, '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=12',
        '-o', 'StrictHostKeyChecking=yes', '-X', 'buffer=16384', '-X', 'nrequests=1',
        source, str(destination.resolve())], capture_output=True, timeout=240)
    Path('operator-head-trace-download.green.log').write_bytes(result.stdout+result.stderr)
    if result.returncode:
        raise RuntimeError('trace download failed; transfer log retained locally')
    print(json.dumps({'downloaded': True, 'destination': str(destination.resolve()),
                      'source': source, 'verification': 'not requested'}))


if __name__ == '__main__':
    main()
