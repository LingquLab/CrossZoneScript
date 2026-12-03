"""Select an idle host and run the pinned Combine HT benchmark over SSH."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import shlex
import subprocess
import sys
import time

from source_bundle import prepare


HERE = Path(__file__).resolve().parent
REVISION = 'a6e06416dc6650d2668cb7bcc25cd95ddf420a09'
BRANCH = 'codex/combine-ht-mixed-send'
HOSTS = ('public_fp8', 'public_fp8_1', 'public_fp8_2')
PRIMARY = 'public_fp8_2'
RUN = 'combine-ht-mixed-b0a7af9b'
SSH_OPTIONS = ['-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
               '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=3']


def ssh(host, command, limit, **kwargs):
    return subprocess.run(['ssh', *SSH_OPTIONS, host, shlex.join(command)], timeout=limit, **kwargs)


def probe(host):
    try:
        result = ssh(host, ['python3', '-c', (HERE / 'probe.py').read_text(encoding='utf-8')],
                     23, capture_output=True, text=True, encoding='utf-8', errors='replace')
        if result.returncode:
            detail = result.stderr.lower()
            options = ('connection refused', 'permission denied', 'connection timed out', 'could not resolve')
            return next((item for item in options if item in detail), 'ssh_failure')
        states = json.loads(result.stdout)
        if len(states) == 8 and all(item in ('idle', 'busy', 'unknown') for item in states):
            return states
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return 'probe_unavailable'


def select_host(directory, seconds, staged):
    expires = time.monotonic() + seconds
    next_full = 0
    latest = {}
    with (directory / 'occupancy.jsonl').open('a', encoding='utf-8') as log:
        while time.monotonic() < expires:
            if staged.done() and staged.result()[0] is None:
                return None, latest
            now = time.monotonic()
            targets = HOSTS if now >= next_full else (PRIMARY,)
            if targets == HOSTS:
                next_full = now + 3600
            with ThreadPoolExecutor(max_workers=len(targets)) as pool:
                snapshot = dict(zip(targets, pool.map(probe, targets)))
            latest.update(snapshot)
            log.write(json.dumps({'time': int(time.time()), 'hosts': snapshot}) + '\n')
            log.flush()
            for host, status in snapshot.items():
                if status == ['idle'] * 8:
                    return host, latest
            time.sleep(5)
    return None, latest


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    outer = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    args = outer.get('args', outer)
    wait_seconds = int(args.get('wait_seconds', 172800))
    device_wait_seconds = int(args.get('device_wait_seconds', 172800))
    directory = Path.cwd() / RUN
    directory.mkdir()
    with ThreadPoolExecutor(max_workers=1) as pool:
        staged = pool.submit(prepare, HERE / 'remote.py', directory, revision=REVISION,
                             branch=BRANCH, support=(HERE / 'probe.py',))
        host, occupancy = select_host(directory, wait_seconds, staged)
        bundle, source = staged.result()
    if not host or bundle is None:
        raise RuntimeError(json.dumps({'stage': 'source' if bundle is None else 'wait',
                                       'source': source, 'occupancy': occupancy}))
    archive = directory / 'source.tar.gz'
    archive.write_bytes(bundle)
    checksum = hashlib.sha256(bundle).hexdigest()
    remote = f'/tmp/{RUN}'
    state = {'host': host, 'revision': REVISION, 'directory': remote, 'source_sha256': checksum,
             'occupancy': occupancy}
    (directory / 'selection.json').write_text(json.dumps(state), encoding='utf-8')
    setup = ['sh', '-c', 'umask 077; mkdir -- "$1"', 'sh', remote]
    with (directory / 'transfer.log').open('wb') as log:
        result = ssh(host, setup, 25, stdout=log, stderr=subprocess.STDOUT)
        if result.returncode:
            raise RuntimeError(f'remote mkdir exit {result.returncode} on {host}; see transfer.log')
        result = subprocess.run(['scp', '-q', *SSH_OPTIONS, str(archive), f'{host}:{remote}/source.tar.gz'],
                                timeout=180, stdout=log, stderr=subprocess.STDOUT)
        if result.returncode:
            raise RuntimeError(f'source upload exit {result.returncode} on {host}; see transfer.log')
    unpack = ('umask 077; cd "$1" && printf "%s  source.tar.gz\n" "$2" | sha256sum -c - '
              '&& tar -xzf source.tar.gz && exec timeout --kill-after=20 "$3" '
              'python3 -u remote.py "$4"')
    remote_budget = device_wait_seconds + 7200
    command = ['bash', '-c', unpack, 'bash', remote, checksum, str(remote_budget), str(device_wait_seconds)]
    run_log = directory / 'remote.log'
    with run_log.open('wb') as log:
        result = ssh(host, command, remote_budget + 60, stdout=log, stderr=subprocess.STDOUT)
    reports = [json.loads(line.removeprefix('RESULT_JSON='))
               for line in run_log.read_text(encoding='utf-8', errors='replace').splitlines()
               if line.startswith('RESULT_JSON=')]
    state.update(ssh_exit=result.returncode, report=reports[-1] if reports else None)
    (directory / 'result.json').write_text(json.dumps(state), encoding='utf-8')
    if result.returncode or not reports or reports[-1].get('status') != 'PASS':
        print(json.dumps(state), file=sys.stderr)
        return 1
    print(json.dumps(state))
    return 0


if __name__ == '__main__':
    sys.exit(main())
