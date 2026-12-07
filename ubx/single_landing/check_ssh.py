"""Check authenticated SSH command execution on the two EP32 test hosts."""
import concurrent.futures
import json
import subprocess
import time


def check(host):
    started = time.monotonic()
    try:
        result = subprocess.run(
            ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8',
             '-o', 'ConnectionAttempts=1', 'root@' + host, 'true'],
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


with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    results = list(pool.map(check, ('90.90.93.188', '90.90.93.79')))
assert len(results) == 2
print(json.dumps({'check': 'authenticated SSH true', 'hosts': results}, separators=(',', ':')))
