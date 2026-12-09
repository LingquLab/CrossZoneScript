"""Check authenticated SSH command execution on the two EP32 test hosts."""
import concurrent.futures
import argparse
import ipaddress
import json
from pathlib import Path
import subprocess
import time


def check(host):
    started = time.monotonic()
    try:
        result = subprocess.run(
            ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8',
             '-o', 'ConnectionAttempts=1', '-o', 'StrictHostKeyChecking=accept-new',
             'root@' + host, 'true'],
            capture_output=True, timeout=15)
        error = result.stderr.decode('utf-8', errors='replace').lower()
        status = 'connected' if result.returncode == 0 else (
            'authentication_failed' if 'permission denied' in error else
            'host_key_error' if 'host key' in error else
            'connection_refused' if 'connection refused' in error else
            'timeout' if 'timed out' in error else 'ssh_failed')
        return {'host': host, 'connected': result.returncode == 0,
                'status': status, 'exit_code': result.returncode,
                'elapsed_ms': round((time.monotonic() - started) * 1000)}
    except subprocess.TimeoutExpired:
        return {'host': host, 'connected': False, 'status': 'timeout',
                'elapsed_ms': round((time.monotonic() - started) * 1000)}
    except OSError as error:
        return {'host': host, 'connected': False, 'status': type(error).__name__}


parser = argparse.ArgumentParser()
parser.add_argument('--args-file', type=Path)
args = parser.parse_args()
hosts = (json.loads(args.args_file.read_text(encoding='utf-8'))['hosts'] if args.args_file
         else ['90.90.93.188', '90.90.93.79'])
assert len(hosts) == 2 and all(str(ipaddress.IPv4Address(host)) == host for host in hosts)
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    results = list(pool.map(check, hosts))
assert len(results) == 2
print(json.dumps({'check': 'authenticated SSH true', 'hosts': results}, separators=(',', ':')))
