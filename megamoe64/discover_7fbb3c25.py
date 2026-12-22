"""Bounded read-only SSH/NPU discovery for the operator-provided clock job."""
import ast
import concurrent.futures
import datetime
import json
import os
from pathlib import Path
import subprocess
import tempfile

JOB = '7fbb3c25-9e50-4d3d-bed9-3e20cdfb7923'
GATEWAY = 'csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com'
PORT = 31811
WORKERS = ['10.129.108.192', '10.129.107.164', '10.129.111.95',
           '10.129.111.111', '10.129.111.151', '10.129.110.35',
           '10.129.104.41', '10.129.107.34']

NODE = r'''
import datetime,json,os,pathlib,re,socket,subprocess
assert os.environ.get('MA_JOB_NAME') == 'ma-job-' + JOB, 'Job identity mismatch'
assert os.environ.get('VC_TASK_INDEX') == str(INDEX), 'Worker identity mismatch'
p = subprocess.run(['npu-smi', 'info'], capture_output=True, text=True, timeout=20)
assert p.returncode == 0, 'NPU status query failed'
idle = sorted({int(x) for x in re.findall(r'No running processes found in NPU (\d+)', p.stdout)})
health = re.findall(r'^\|\s*\d+\s*\|\s*Ascend\S*\s*\|\s*(\S+)', p.stdout, re.M)
devices = [x for x in pathlib.Path('/dev').glob('davinci[0-9]*') if re.fullmatch(r'davinci\d+', x.name)]
print('__NODE__' + json.dumps({
    'worker': INDEX, 'hostname': socket.gethostname(), 'job_verified': True,
    'observed_at_utc': datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds'),
    'npu_count': len(devices), 'idle_count': len(idle),
    'health_entries': len(health), 'healthy_count': health.count('OK'),
    'npu_query_exit': p.returncode,
    'cann': os.path.realpath(os.environ.get('ASCEND_HOME_PATH', '/usr/local/Ascend/ascend-toolkit/latest')),
}))
'''

REMOTE_BODY = r'''
import concurrent.futures,json,os,pathlib,socket,subprocess
assert os.environ.get('MA_JOB_NAME') == 'ma-job-' + JOB, 'Gateway job identity mismatch'
assert os.environ.get('VC_TASK_INDEX') == '0', 'Gateway must be worker-0'
conn = os.environ.get('SSH_CONNECTION', '').split()
self_port = int(conn[3]) if len(conn) == 4 and conn[3].isdigit() else None
assert self_port, 'Missing internal SSH port'

def banner(ip, port):
    try:
        with socket.create_connection((ip, port), timeout=.2) as sock:
            sock.settimeout(.2)
            return sock.recv(16).startswith(b'SSH-')
    except OSError:
        return False

def discover(ip):
    # Restrict discovery to the eight explicitly supplied worker IPs.
    for port in dict.fromkeys([self_port, 22, 2222]):
        if banner(ip, port):
            return port
    with concurrent.futures.ThreadPoolExecutor(max_workers=48) as pool:
        found = list(pool.map(lambda p: p if banner(ip, p) else None, range(30000, 31001)))
    return next((p for p in found if p is not None), None)

def check_worker(item):
    idx, ip = item
    result = {'worker': idx, 'ip': ip, 'ok': False}
    try:
        port = self_port if idx == 0 else discover(ip)
        result['ssh_port'] = port
        if port is None:
            result['error'] = 'No SSH banner in bounded port search'
            return result
        code = 'JOB=' + repr(JOB) + '\nINDEX=' + str(idx) + '\n' + NODE
        argv = ['python3', '-'] if idx == 0 else [
            'ssh', '-T', '-F', '/dev/null', '-o', 'BatchMode=yes',
            '-o', 'ConnectTimeout=8', '-o', 'ConnectionAttempts=1',
            '-o', 'StrictHostKeyChecking=accept-new', '-p', str(port),
            'root@' + ip, 'python3 -']
        p = subprocess.run(argv, input=code, capture_output=True, text=True, timeout=35)
        rows = [json.loads(line[len('__NODE__'):]) for line in p.stdout.splitlines() if line.startswith('__NODE__')]
        if p.returncode != 0 or len(rows) != 1:
            result.update(error='SSH, job identity or NPU query failed', exit_code=p.returncode)
            return result
        result.update(rows[0], ok=True)
    except subprocess.TimeoutExpired:
        result['error'] = 'Worker query deadline reached'
    except Exception as exc:
        result['error'] = type(exc).__name__
    return result

with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
    workers = list(pool.map(check_worker, enumerate(WORKERS)))
storage = []
p = subprocess.run(['df', '-Th'], capture_output=True, text=True, timeout=10)
for line in p.stdout.splitlines()[1:]:
    cols = line.split()
    if len(cols) >= 7 and cols[1] in ('nfs', 'nfs4'):
        storage.append({'mountpoint': cols[6], 'size': cols[2], 'available': cols[4],
                        'writable_permission': os.access(cols[6], os.W_OK)})
print('__JOB__' + json.dumps({'job_id': JOB, 'workers': workers,
      'all_queried': len(workers) == 8 and all(w.get('ok') for w in workers),
      'shared_storage': storage, 'tests_started': False}))
'''


def remote_code():
    return ('JOB=' + repr(JOB) + '\nWORKERS=' + repr(WORKERS) +
            '\nNODE=' + repr(NODE) + '\n' + REMOTE_BODY)


def main():
    ssh = Path(os.environ.get('SystemRoot', 'C:/Windows')) / 'System32/OpenSSH/ssh.exe'
    profile = Path(os.environ.get('USERPROFILE', 'C:/Users/d00943142'))
    keys = [profile / '.ssh/public_huabei3_fp8.pem', profile / '.ssh/public_huabei3_fp8']
    key = next((p for p in keys if p.is_file()), None)
    assert ssh.is_file() and key is not None, 'Windows OpenSSH or specified key unavailable'
    with tempfile.TemporaryDirectory() as tmp:
        cfg = Path(tmp) / 'empty-config'
        cfg.write_text('', encoding='utf-8')
        argv = [str(ssh), '-T', '-F', str(cfg), '-o', 'BatchMode=yes',
                '-o', 'IdentitiesOnly=yes', '-o', 'ConnectTimeout=10',
                '-o', 'ConnectionAttempts=1', '-o', 'ServerAliveInterval=10',
                '-o', 'ServerAliveCountMax=3', '-o', 'ProxyCommand=none',
                '-o', 'ProxyJump=none', '-o', 'StrictHostKeyChecking=accept-new',
                '-i', str(key), '-p', str(PORT), 'root@' + GATEWAY, 'python3 -']
        p = subprocess.run(argv, input=remote_code(), capture_output=True, text=True, timeout=150)
    # Keep raw evidence local; export only selected structured fields.
    Path('discovery.stdout').write_text(p.stdout, encoding='utf-8')
    Path('discovery.stderr').write_text(p.stderr, encoding='utf-8')
    rows = [json.loads(line[len('__JOB__'):]) for line in p.stdout.splitlines() if line.startswith('__JOB__')]
    assert p.returncode == 0 and len(rows) == 1, 'Gateway SSH or discovery failed; raw evidence saved locally'
    result = rows[0]
    Path('connections-' + JOB + '.json').write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    assert result['all_queried'], 'Not all eight job-verified worker queries succeeded; see saved connections JSON'
    output = json.dumps(result, separators=(',', ':'))
    assert len(output.encode('utf-8')) < 10000
    print(output)


if __name__ == '__main__':
    main()
