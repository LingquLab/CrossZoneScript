"""Inspect the installed hiroce5 module without loading code or launching NPU work."""
import argparse
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess


def main(remote_name='baseline184_driver_static_remote.py', log_name='ep16-baseline184-driver-static.green.log'):
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    assert args == {'host': 'root@90.90.93.184'}
    win = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'System32/OpenSSH/ssh.exe'
    ssh = str(win) if win.exists() else shutil.which('ssh')
    assert ssh
    result = subprocess.run(
        [ssh, '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=12', '-o', 'StrictHostKeyChecking=yes',
         args['host'], shlex.join(['python3', '-'])],
        input=Path(__file__).with_name(remote_name).read_bytes(),
        capture_output=True, timeout=140)
    Path(log_name).write_bytes(result.stdout + result.stderr)
    assert result.returncode == 0, 'static module audit failed; saved ' + log_name
    data = json.loads(result.stdout)
    assert data['hostname'] == 'root-184' and data['read_only']
    output = json.dumps(data, separators=(',', ':'))
    assert len(output.encode()) < 20000
    print(output)


if __name__ == '__main__':
    main()
