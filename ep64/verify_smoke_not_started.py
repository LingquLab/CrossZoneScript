import concurrent.futures
import json
from pathlib import Path
import shlex
import subprocess
import sys

from preflight import Gateway, HOSTS
from watch_smoke_release import REMOTE


def main():
    with Gateway() as gateway:
        def probe(host):
            try:
                result = gateway.run(host, shlex.join(['docker', 'exec', 'deepep_test', 'python3', '-c', REMOTE]), timeout=25)
                if result.returncode:
                    return {'host':host, 'error':'OWNERSHIP_CHECK_FAILED'}
                report = json.loads(result.stdout)
                return {'host':host, 'run_id':report['run_id'], 'owned_count':len(report['owned_processes']), 'active_lock':report['active_lock'],
                        'native_started_utc':[item['started_utc'] for item in report['owned_processes']],
                        'overlap_evidence_at_reference':report.get('overlap_evidence_at_reference', False)}
            except (ValueError, OSError, subprocess.SubprocessError):
                return {'host':host, 'error':'OWNERSHIP_STATE_INDETERMINATE'}
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            hosts = list(pool.map(probe, HOSTS))
    report = {'smoke_execution':'idle_gate_failed_before_setup', 'hosts':hosts, 'owned_remaining':sum(host.get('owned_count', 0) for host in hosts)}
    (Path.cwd() / 'ep64-t4/smoke-not-started-verification.json').write_text(json.dumps(report), encoding='utf-8')
    if any('error' in host or host.get('owned_count') != 0 or host.get('active_lock') for host in hosts):
        sys.exit('OWNERSHIP_RELEASE_NOT_CONFIRMED ' + json.dumps(report)[:2600])
    print(json.dumps(report))


if __name__ == '__main__':
    main()
