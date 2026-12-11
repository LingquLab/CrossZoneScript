"""Read only the explicitly selected baseline host's NIC QoS configuration."""
import argparse
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    assert args == {'host': 'root@90.90.93.184'}
    win = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'System32/OpenSSH/ssh.exe'
    ssh = str(win) if win.exists() else shutil.which('ssh')
    assert ssh, 'SSH executable unavailable'
    payload = Path(__file__).with_name('baseline184_qos_remote.py').read_bytes()
    result = subprocess.run(
        [ssh, '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=12', '-o', 'StrictHostKeyChecking=yes',
         args['host'], shlex.join(['python3', '-'])],
        input=payload, capture_output=True, timeout=110)
    Path('ep16-baseline184-qos.green.log').write_bytes(result.stdout + result.stderr)
    assert result.returncode == 0, 'read-only QoS query failed; saved ep16-baseline184-qos.green.log'
    data = json.loads(result.stdout)
    assert data['hostname'] == 'root-184' and len(data['nics']) == 8
    output = json.dumps(data, separators=(',', ':'))
    assert len(output.encode('utf-8')) < 30000
    print(output)


if __name__ == '__main__':
    main()
