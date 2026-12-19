"""Bounded wait for the sixteen selected NPUs; never terminate a workload."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import shlex
import shutil
import sys
import tempfile
import combine_deploy_ep16 as deploy

CODE = r'''import json, re, subprocess, sys
config = {'version': 1, 'defaults': {'devices': list(range(8)), 'probe_timeout_seconds': 12},
          'environments': [{'name': 'ep16-local', 'ssh': 'local'}]}
p = subprocess.run([sys.executable, '-c', checker, '-', '--wait-timeout', '120', '--interval', '5'],
                   input=json.dumps(config), capture_output=True, text=True, timeout=140)
data = json.loads(p.stdout)
devices = data['environments'][0]['devices']
report = {'host': host, 'status': data['status'], 'safe_to_use': data['safe_to_use'],
          'devices': devices, 'wait': data['wait'], 'npu_launched': False}
busy = []
for device in devices:
    if device['state'] != 'busy':
        continue
    number = device['id']
    try:
        q = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(number)],
                           capture_output=True, text=True, timeout=6)
        ids = re.findall(r'Process id\s*:\s*(\d+)', q.stdout)
        busy.append({'device': number, 'pids': sorted(set(int(x) for x in ids))})
    except (OSError, subprocess.TimeoutExpired):
        busy.append({'device': number, 'pids': [], 'query_failed': True})
report['busy_processes'] = busy
print('CZD_EP16_WAIT ' + json.dumps(report, sort_keys=True))
'''

def wait_host(host):
    checker = Path(__file__).with_name('combine_npu_status.py').read_text(encoding='utf-8')
    payload = ('host=' + repr(host) + '\nchecker=' + repr(checker) + '\n' + CODE).encode('utf-8')
    loader = 'import sys;exec(sys.stdin.buffer.read(int(sys.stdin.buffer.readline())))'
    with tempfile.TemporaryFile() as packet:
        packet.write(str(len(payload)).encode('ascii') + b'\n' + payload)
        packet.seek(0)
        try:
            output = deploy.remote(shutil.which('ssh'), host, 'python3 -c ' + shlex.quote(loader), 205, packet)
        except deploy.StepFailure as error:
            return {'host': host, 'safe_to_use': False, 'error': str(error), 'npu_launched': False}
    lines = [line[len('CZD_EP16_WAIT '):] for line in output.splitlines() if line.startswith('CZD_EP16_WAIT ')]
    if len(lines) != 1:
        raise RuntimeError('WAIT_RESULT_MISSING')
    return json.loads(lines[0])

def main():
    with ThreadPoolExecutor(max_workers=2) as pool:
        hosts = list(pool.map(wait_host, deploy.HOSTS))
    result = {'hosts': hosts, 'all_idle': all(x['safe_to_use'] for x in hosts), 'npu_launched': False}
    Path('combine-ep16-occupancy-wait.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(json.dumps(result, sort_keys=True), file=sys.stdout if result['all_idle'] else sys.stderr)
    return 0 if result['all_idle'] else 1

if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as error:
        print(json.dumps({'status': 'BLOCKED', 'category': type(error).__name__}), file=sys.stderr)
        sys.exit(1)
