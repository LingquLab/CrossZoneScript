"""Run a pinned seven-size suite and save final traces in the user's green directory."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess

REVISION = '2f4b8870dc202cc9c3dda3497801afe164796539'
ROOT = '/root/ubx-urma-bandwidth-' + REVISION[:12]
HOST = 'root@90.90.93.188'
OPTIONS = ['-o', 'BatchMode=yes', '-o', 'ConnectTimeout=12', '-o', 'StrictHostKeyChecking=yes']


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_bytes())
    mode, attempt = args['mode'], int(args.get('attempt', 1))
    tokens = args.get('tokens', [8, 16, 32, 64, 128, 256, 512])
    assert tokens and all(t in (8, 16, 32, 64, 128, 256, 512) for t in tokens)
    assert mode in ('within_4p', 'same_zone_across_4p') and attempt > 0
    win = Path(os.environ.get('WINDIR', 'C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh = str(win) if win.is_file() else shutil.which('ssh')
    scp = str(win.with_name('scp.exe')) if win.is_file() else shutil.which('scp')
    log = Path(f'urma188-mesh16-{mode}-{attempt}.log')
    def call(argv, timeout=120):
        result = subprocess.run(argv, capture_output=True, timeout=timeout)
        with log.open('ab') as stream:
            stream.write(result.stdout)
            stream.write(result.stderr)
        assert result.returncode == 0, 'mesh16 command failed; inspect local log and saved server evidence'
        return result.stdout
    for name, target in (('remote_run.py', 'mesh16_helpers.py'), ('mesh16_remote.py', 'mesh16_remote.py'),
                         ('mesh16_controller.py', 'mesh16_controller.py')):
        call([scp, *OPTIONS, str(Path(__file__).with_name(name)), HOST+':'+ROOT+'/'+target])
    command = ('source /usr/local/Ascend/cann-9.2.T101/set_env.sh >/dev/null && '
               f'export LD_LIBRARY_PATH={ROOT}/urma-install/lib:{ROOT}/urma-install/lib64:$LD_LIBRARY_PATH && '
               + shlex.join(['python3', ROOT+'/mesh16_remote.py', mode, str(attempt), '--tokens', *map(str, tokens)]))
    raw = call([ssh, *OPTIONS, HOST, shlex.join(['bash', '-lc', command])], 1400)
    receipt = json.loads(raw)
    assert receipt['revision'] == REVISION and [row['tokens'] for row in receipt['results']] == tokens
    folder = Path(r'D:\ChenBohao\09-Tackle\01-BUX-disp-comb\result-trace\urma-bandwidth')/('mesh16-' + REVISION[:7])
    folder = folder / f'{mode}-attempt{attempt}'
    folder.mkdir(parents=True, exist_ok=True)
    for row in receipt['results']:
        target = folder/f'{mode}-tokens{row["tokens"]}.last.trace.json'
        temporary = folder/(target.name+'.part')
        call([scp, *OPTIONS, HOST+':'+row['trace'], str(temporary)])
        assert hashlib.sha256(temporary.read_bytes()).hexdigest() == row['trace_sha256']
        temporary.replace(target)
        row['trace_verified'] = True
    (folder/f'{mode}-receipt.json').write_text(json.dumps(receipt, indent=2)+'\n', encoding='utf-8')
    receipt['local_trace_directory'] = str(folder)
    print(json.dumps(receipt))


if __name__ == '__main__':
    main()
