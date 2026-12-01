# Copyright (c) 2026 TileXR Project.
"""Send bounded build and simulation requests through the verified SSH host key."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from bootstrap_green import REVISIONS, SESSION, source_request

HERE = Path(__file__).parent
TARGET = '141.61.94.26'
CREDENTIAL = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$path = Join-Path $env:LOCALAPPDATA 'CrossZone\credentials\141.61.94.26.clixml'
$credential = Import-Clixml -LiteralPath $path
if ($credential -isnot [System.Management.Automation.PSCredential] -or $credential.UserName -ne 'root') { exit 3 }
[Console]::Write($credential.GetNetworkCredential().Password)
"""


def connect(client):
    client.load_host_keys(str(Path(os.environ['USERPROFILE']) / '.ssh' / 'known_hosts'))
    saved = subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-Command', CREDENTIAL],
                           capture_output=True, timeout=14)
    if saved.returncode != 0 or not saved.stdout:
        raise RuntimeError('saved_credential_unavailable')
    client.connect(TARGET, port=22, username='root', password=saved.stdout.decode('utf-8-sig'),
                   allow_agent=False, look_for_keys=False, timeout=10, auth_timeout=12,
                   banner_timeout=10)
    client.get_transport().set_keepalive(15)


def run_remote(client, entry, args, seconds, logs):
    code = (HERE / entry).read_text(encoding='utf-8')
    code += '\nraise SystemExit(main(' + repr(args) + '))\n'
    stdin, stdout, stderr = client.exec_command(f'timeout --kill-after=25 {seconds} python3 -',
                                               timeout=seconds + 35)
    with ThreadPoolExecutor(max_workers=2) as pool:
        out = pool.submit(stdout.read, 65537)
        err = pool.submit(stderr.read, 16385)
        stdin.write(code)
        stdin.channel.shutdown_write()
        output, errors = out.result(), err.result()
    (logs / 'remote.stdout').write_bytes(output)
    (logs / 'remote.stderr').write_bytes(errors)
    status = stdout.channel.recv_exit_status()
    if not output or len(output) > 65536:
        return status or 1, {'ssh_exit': status, 'stdout_bytes': len(output),
                             'stderr_bytes': len(errors), 'reason': 'remote_report_unavailable'}
    return status, json.loads(output)


def main():
    import paramiko

    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8-sig'))
    candidate = args.get('candidate', '46979feb')
    action = args['action']
    logs = (Path(os.environ['LOCALAPPDATA']) / 'CrossZone' / 'tilexr' / SESSION /
            f'{action}-{time.time_ns()}')
    logs.mkdir(parents=True)
    try:
        return dispatch(paramiko, args, action, candidate, logs)
    except Exception as exc:
        stage = ('remote_execution' if (logs / 'ssh-ready.json').is_file() else
                 'ssh_connection' if (logs / 'source-ready.json').is_file() else 'source_fetch')
        report = {'stage': stage, 'error_class': type(exc).__name__}
        (logs / 'wrapper-error.json').write_text(json.dumps(report), encoding='utf-8')
        print(json.dumps(report), file=sys.stderr)
        return 1


def dispatch(paramiko, args, action, candidate, logs):
    if action == 'build':
        request = source_request(candidate, REVISIONS[candidate], logs)
        request['host'] = 'host-94-26'
        entry, seconds = 'bootstrap_host.py', 1450
    elif action in ('run', 'status', 'stop-stalled', 'snapshot'):
        request = {'action': action, 'bs': args['bs'], 'attempt': args['attempt'], 'candidate': candidate,
                   'revision': REVISIONS[candidate]}
        entry, seconds = 'run_host.py', 45
        if action == 'stop-stalled':
            request['last_cq_cycle'] = args['last_cq_cycle']
            seconds = 90
        if action == 'status':
            wait_seconds = args.get('wait_seconds', 0)
            assert type(wait_seconds) is int and 0 <= wait_seconds <= 900
            request['wait_seconds'] = wait_seconds
            seconds += wait_seconds
            request['live_probe'] = args.get('live_probe', False)
            if request['live_probe']:
                seconds += 40
                request['component_status'] = args.get('component_status', False)
            if args.get('snapshot_evidence'):
                request['snapshot_evidence'] = (HERE / 'snapshot_evidence.py').read_text(encoding='utf-8')
                request['decoder_source'] = (HERE / 'addressed_exports.py').read_text(encoding='utf-8')
        if action in ('run', 'snapshot'):
            request['timeout'] = args['timeout']
            request['sst_threads'] = args.get('sst_threads', 8)
            if action == 'run':
                request['return_qp_base'] = args.get('return_qp_base', 0)
                request['chunk_tokens'] = args.get('chunk_tokens')
            if action == 'snapshot':
                request['stop_at_us'] = args['stop_at_us']
            seconds = args['timeout'] + (1590 if args['bs'] == 128 else 690)
            request['files'] = {name: (HERE / name).read_text(encoding='utf-8') for name in (
                'fixture.py', 'prefill.cpp', 'sim_case.py', 'return_case.py', 'addressed_exports.py')}
    else:
        raise ValueError('unsupported_action')
    (logs / 'source-ready.json').write_text(json.dumps({'revision': request['revision']}), encoding='utf-8')
    with paramiko.SSHClient() as client:
        client.set_missing_host_key_policy(paramiko.RejectPolicy())
        connect(client)
        (logs / 'ssh-ready.json').write_text(json.dumps({'connected': True}), encoding='utf-8')
        status, report = run_remote(client, entry, request, seconds, logs)
    if status:
        print(json.dumps(report, separators=(',', ':'))[:3000], file=sys.stderr)
    else:
        print(json.dumps(report, separators=(',', ':')))
    return status


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({'stage': 'green_wrapper', 'error_class': type(exc).__name__,
                          'detail': str(exc) if str(exc) == 'source_git_failed_see_green_log' else None}),
              file=sys.stderr)
        raise SystemExit(1) from None
