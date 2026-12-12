import concurrent.futures
import datetime
import json
from pathlib import Path
import shlex
import subprocess
import sys
import time

from preflight import Gateway, HOSTS

REMOTE = r'''
import datetime
import json
import os
from pathlib import Path
import re
import subprocess

root = Path('/runtime/tilexr-t4-bd222c03')
def timestamp(seconds):
    return datetime.datetime.fromtimestamp(seconds, datetime.timezone.utc).isoformat()
runs = sorted((root / 'runs').glob('t4-smoke-*'), key=lambda p:p.stat().st_mtime)
run = runs[-1] if runs else None
owned = []
boot = next(int(line.split()[1]) for line in Path('/proc/stat').read_text().splitlines() if line.startswith('btime '))
ticks = os.sysconf('SC_CLK_TCK')
for process in Path('/proc').iterdir():
    if not process.name.isdigit():
        continue
    try:
        args = (process / 'cmdline').read_bytes().split(b'\0')
        if args[0] != b'/runtime/tilexr-t4-bd222c03/install/bin/tilexr_combine_ht_test':
            continue
        env = dict(item.split(b'=', 1) for item in (process / 'environ').read_bytes().split(b'\0') if b'=' in item)
        if env.get(b'TILEXR_TEST_TASK_PATH') != str(root).encode() or not env.get(b'TILEXR_TEST_RUN_ID', b'').startswith(b't4-smoke-'):
            continue
        stat = (process / 'stat').read_text().rsplit(')', 1)[1].split()
        owned.append({'pid':int(process.name), 'run_id':env[b'TILEXR_TEST_RUN_ID'].decode(), 'started_utc':timestamp(boot + int(stat[19]) / ticks)})
    except (OSError, ValueError):
        continue
report = {'checked_utc':timestamp(__import__('time').time()), 'run_id':run.name if run else None, 'owned_processes':owned, 'active_lock':bool(run and (run / 'active.lock').exists())}
if run:
    commands = list(run.glob('commands-server-*.json'))
    report['commands_written_utc'] = timestamp(min(p.stat().st_mtime for p in commands)) if commands else None
    logs = list(run.glob('rank-*.log'))
    report['last_native_log_write_utc'] = timestamp(max(p.stat().st_mtime for p in logs)) if logs else None
    reference = datetime.datetime(2026, 12, 12, 4, 31, 23, tzinfo=datetime.timezone.utc).timestamp()
    report['overlap_evidence_at_reference'] = bool(commands and logs and min(p.stat().st_mtime for p in commands) <= reference <= max(p.stat().st_mtime for p in logs))
    result_file = run / 'worker-result.json'
    if result_file.is_file():
        result = json.loads(result_file.read_text())
        report['worker_result'] = {'owned_remaining':result.get('owned_remaining'), 'elapsed_seconds':result.get('elapsed_seconds'), 'error':result.get('error'), 'saved_utc':timestamp(result_file.stat().st_mtime)}
report['released'] = bool(run and report.get('commands_written_utc') and not owned and not report['active_lock'] and report.get('worker_result', {}).get('owned_remaining', 0) == 0)
print(json.dumps(report))
'''


def main():
    state = Path.cwd() / 'ep64-t4'
    observations = []
    deadline = time.monotonic() + 180
    with Gateway() as gateway:
        def probe(host):
            try:
                result = gateway.run(host, shlex.join(['docker', 'exec', 'deepep_test', 'python3', '-c', REMOTE]), timeout=25)
                if result.returncode:
                    return {'host':host, 'error':'RELEASE_PROBE_FAILED', 'released':False}
                return {'host':host, **json.loads(result.stdout)}
            except (ValueError, OSError, subprocess.SubprocessError):
                return {'host':host, 'error':'RELEASE_STATE_INDETERMINATE', 'released':False}
        while True:
            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                hosts = list(pool.map(probe, HOSTS))
            observations.append(hosts)
            (state / 'smoke-release-observations.json').write_text(json.dumps(observations), encoding='utf-8')
            if all(host['released'] for host in hosts) or time.monotonic() >= deadline:
                break
            time.sleep(5)
    first = observations[0]
    last = observations[-1]
    report = {'reference_utc':'2026-12-12T04:31:23+00:00', 'all_released':all(row['released'] for row in last),
              'earliest_observed_native_start_utc':min((process['started_utc'] for sample in observations for row in sample for process in row.get('owned_processes', [])), default=None),
              'first_observed_owned_count':sum(len(row.get('owned_processes', [])) for row in first), 'last_observed_owned_count':sum(len(row.get('owned_processes', [])) for row in last),
              'hosts':[{key:value for key,value in row.items() if key != 'owned_processes'} for row in last]}
    if not report['all_released']:
        sys.exit('RELEASE_NOT_CONFIRMED ' + json.dumps(report)[:2600])
    print(json.dumps(report))


if __name__ == '__main__':
    main()
