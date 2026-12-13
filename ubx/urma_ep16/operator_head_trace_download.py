"""Download one candidate's retained BS512 traces into a dedicated green-local folder."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True)
    args = json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    revision, trial = args['revision'], args['trial']
    assert re.fullmatch('[0-9a-f]{40}', revision) and re.fullmatch('trial[0-9]+', trial)
    destination = Path(args['directory'])
    destination.mkdir(parents=True, exist_ok=False)
    windows = Path(os.environ.get('WINDIR', 'C:/Windows'))/'System32/OpenSSH/scp.exe'
    scp = str(windows) if windows.exists() else shutil.which('scp')
    source = (f'root@90.90.93.184:/root/ubx-ep16-urma-{revision[:12]}/'
              f'operator-head-{trial}/groups4-bs512/rank*.jsonl.trace.jsonl')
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
