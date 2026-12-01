"""Read-only NPU occupancy with both inline and multiline npu-smi records."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import datetime
import json
from pathlib import Path
import re
import subprocess


PARSER = r'''
def parse_device(device, code, output):
    records = []
    for match in re.finditer(r'\bProcess\s+id\s*:\s*(\d+)(.*?)(?=\bProcess\s+id\s*:|\Z)', output, re.S | re.I):
        tail = match.group(2)
        name = re.search(r'\bProcess\s+name\s*:\s*(\S+)', tail, re.I)
        memory = re.search(r'\bProcess\s+memory(?:\s+usage)?\s*\(([^)]+)\)\s*:\s*([0-9.]+)', tail, re.I)
        record = {'pid': int(match.group(1))}
        if name:
            record['name'] = name.group(1)[:80]
        if memory:
            record.update(memoryValue=float(memory.group(2)), memoryUnit=memory.group(1))
        records.append(record)
    header = bool(re.search(r'^\s*NPU ID\s*:\s*' + str(device) + r'\s*$', output, re.M | re.I))
    marker = bool(re.search(r'\bProcess\s+id\b', output, re.I))
    error = bool(re.search(r'\b(error|failed|invalid|unsupported)\b', output, re.I))
    state = 'indeterminate'
    if code == 0:
        if records:
            state = 'busy'
        elif header and not marker and not error:
            state = 'idle'
    return {'device': device, 'queryExitCode': code, 'state': state, 'processes': records,
            'exactDeviceHeader': header, 'processMarkerPresent': marker}
'''

REMOTE = r'''
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import datetime,fcntl,json,os,re,subprocess,sys
''' + PARSER + r'''

def lock_state(path):
    fd = None
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return {'exists': True, 'availableAtCheck': True}
        except BlockingIOError:
            return {'exists': True, 'availableAtCheck': False}
    except FileNotFoundError:
        return {'exists': False, 'availableAtCheck': None}
    except OSError as error:
        return {'availableAtCheck': None, 'errorClass': type(error).__name__}
    finally:
        if fd is not None:
            os.close(fd)

def query(device):
    try:
        p = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(device)],
                           capture_output=True, text=True, timeout=12)
        row = parse_device(device, p.returncode, p.stdout)
    except Exception as error:
        row = {'device': device, 'state': 'indeterminate', 'processes': [],
               'errorClass': type(error).__name__}
    row['standardDeviceLock'] = lock_state('/tmp/shmem-benchmark-npu-locks/npu-%d.lock' % device)
    return row

with ThreadPoolExecutor(max_workers=8) as pool:
    devices = list(pool.map(query, range(8)))
owners = []
for pid in sorted({process['pid'] for row in devices for process in row['processes']}):
    owner = {'pid': pid, 'visibleInCurrentPidNamespace': False}
    try:
        p = subprocess.run(['ps', '-p', str(pid), '-o', 'user=,etimes=,comm='],
                           capture_output=True, text=True, timeout=3)
        fields = p.stdout.split(None, 2)
        if p.returncode == 0 and len(fields) == 3:
            owner.update(visibleInCurrentPidNamespace=True, user=fields[0],
                         elapsedSeconds=int(fields[1]), processName=fields[2].strip()[:80])
            try:
                args = (Path('/proc') / str(pid) / 'cmdline').read_bytes().decode(errors='replace').split('\0')
                owner['scriptBasenames'] = [Path(arg).name for arg in args if arg.endswith('.py')][:3]
                owner['workDirectory'] = os.readlink('/proc/%d/cwd' % pid)
            except OSError:
                owner['commandMetadataAvailable'] = False
    except Exception as error:
        owner['errorClass'] = type(error).__name__
    owners.append(owner)
mem = {}
for line in Path('/proc/meminfo').read_text().splitlines():
    match = re.match(r'^(MemTotal|MemAvailable):\s*(\d+)\s+kB', line)
    if match:
        mem[match.group(1) + 'KiB'] = int(match.group(2))
result = {'host': sys.argv[1], 'inspectionStatus': 'observed',
          'timeUtc': datetime.datetime.now(datetime.timezone.utc).isoformat(),
          'devices': devices, 'processOwners': owners, 'deviceTestsRun': False,
          'cpuCount': os.cpu_count(), 'loadAverage1_5_15': list(os.getloadavg()),
          'systemMemory': mem, 'standardCcuHostLock': lock_state('/tmp/tilexr-ccu-host.lock')}
for state in ('idle', 'busy', 'indeterminate'):
    result[state + 'Devices'] = [row['device'] for row in devices if row['state'] == state]
if sys.argv[1] == 'ma-0':
    path = Path('/home/ma-user/work/pr252-b12d6fac/ma-0/runs/ccu-retest-20261201-small-r4/result.json')
    if path.is_file():
        saved = json.loads(path.read_text())
        result['savedAttempt4'] = {key: saved[key] for key in
                                  ('deviceTestsRun', 'errorClass', 'detail', 'preOccupancy') if key in saved}
print(json.dumps(result))
'''


def check_parser():
    scope = {'re': re}
    exec(PARSER, scope)
    parse = scope['parse_device']
    inline = 'NPU ID : 0\nProcess id:567300 Process name:python3.11 Process memory(MB):2479\n'
    row = parse(0, 0, inline)
    assert row['state'] == 'busy' and row['processes'] == [
        {'pid': 567300, 'name': 'python3.11', 'memoryValue': 2479.0, 'memoryUnit': 'MB'}]
    multiline = 'NPU ID : 0\nProcess id:12\nProcess name:python\nProcess memory usage(MB):100\n'
    assert parse(0, 0, multiline)['processes'][0]['memoryValue'] == 100
    assert len(parse(0, 0, inline + 'Process id:13 Process name:worker Process memory(MB):12')['processes']) == 2
    assert parse(0, 0, 'NPU ID : 0\n')['state'] == 'idle'
    assert parse(0, 0, 'NPU ID : 0\nProcess id: unknown')['state'] == 'indeterminate'
    assert parse(0, 1, inline)['state'] == 'indeterminate'
    assert parse(0, 0, 'NPU ID : 1')['state'] == 'indeterminate'
    assert parse(0, 0, 'NPU ID : 0\nError: query failed')['state'] == 'indeterminate'
    assert parse(0, 0, '')['state'] == 'indeterminate'
    compile(REMOTE, 'remote-occupancy', 'exec')


def inspect_host(host):
    try:
        p = subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8',
                            '-o', 'ConnectionAttempts=1', host, 'python3', '-', host],
                           input=REMOTE, capture_output=True, text=True, encoding='utf-8',
                           errors='replace', timeout=75)
        if p.returncode:
            return {'host': host, 'inspectionStatus': 'unavailable', 'sshExitCode': p.returncode,
                    'deviceState': 'indeterminate'}
        result = json.loads(p.stdout)
        assert result['host'] == host and len(result['devices']) == 8
        return result
    except Exception as error:
        return {'host': host, 'inspectionStatus': 'unavailable', 'deviceState': 'indeterminate',
                'errorClass': type(error).__name__}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file', required=True)
    options = parser.parse_args()
    assert json.loads(Path(options.args_file).read_text(encoding='utf-8')) == {}
    check_parser()
    hosts = ['ma-0', 'ma-1', 'ma-2']
    inventory = {'version': 1, 'defaults': {'devices': list(range(8))},
                 'environments': [{'name': host, 'host': host} for host in hosts]}
    Path('ma-cluster-occupancy-r2-env-list.json').write_text(json.dumps(inventory), encoding='utf-8')
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(inspect_host, hosts))
    assert [result['host'] for result in results] == hosts
    report = {'operation': 'corrected read-only three-host occupancy inspection',
              'parserChecksPassed': 9, 'deviceTestsRun': False,
              'results': results, 'supersedesPriorOccupancySummary': True}
    Path('ma-cluster-occupancy-r2-result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report))


if __name__ == '__main__':
    main()
