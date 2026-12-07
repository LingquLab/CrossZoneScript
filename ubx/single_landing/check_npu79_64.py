"""Read per-device occupancy on the requested hosts; preserve full evidence locally."""
import concurrent.futures
import datetime
import json
from pathlib import Path
import subprocess


inventory = json.loads(Path(__file__).with_name('npu79_64_env_list.json').read_text())
assert inventory['version'] == 1
defaults = inventory['defaults']
remote = r'''
import json,re,subprocess,sys
devices=json.loads(sys.argv[1])
rows=[]
for device in devices:
 try:
  p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=7)
  valid=p.returncode==0 and re.search(r'NPU ID\s*:\s*'+str(device)+r'\b',p.stdout)
  processes=[{'pid':int(m[0]),'name':m[1],'memory_mb':int(m[2])} for m in re.findall(r'Process id\s*:\s*(\d+)\s+Process name:\s*(\S+)\s+Process memory\(MB\):\s*(\d+)',p.stdout)]
  state='busy' if valid and 'Process id' in p.stdout else 'idle' if valid and 'No process in device.' in p.stdout else 'unknown'
  rows.append({'device':device,'state':state,'processes':processes,'exit':p.returncode,'stdout':p.stdout,'stderr':p.stderr})
 except subprocess.TimeoutExpired:
  rows.append({'device':device,'state':'unknown','error':'probe_timeout'})
 except OSError as e:
  rows.append({'device':device,'state':'unknown','error':type(e).__name__})
print(json.dumps(rows,separators=(',',':')))
'''


def check(environment):
    host = environment['host']
    devices = environment.get('devices', defaults['devices'])
    command = ['ssh', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=accept-new',
               '-o', 'ConnectTimeout=8', '-o', 'ConnectionAttempts=1',
               '-p', str(defaults['port']), defaults['user'] + '@' + host,
               'python3 - ' + "'" + json.dumps(devices) + "'"]
    try:
        result = subprocess.run(command, input=remote.encode(), capture_output=True, timeout=135)
        rows = json.loads(result.stdout) if result.returncode == 0 else []
        if rows:
            assert [row['device'] for row in rows] == devices
        evidence = {'host': host, 'ssh_exit': result.returncode, 'devices': rows,
                    'stderr': result.stderr.decode(errors='replace')}
    except (subprocess.TimeoutExpired, OSError, ValueError, AssertionError) as error:
        evidence = {'host': host, 'error': type(error).__name__, 'devices': []}
    rows = evidence['devices']
    occupied = [{'device': row['device'], 'processes': row.get('processes', [])}
                for row in rows if row['state'] == 'busy']
    summary = {'host': host, 'idle': [row['device'] for row in rows if row['state'] == 'idle'],
               'busy': occupied, 'unknown': [row['device'] for row in rows if row['state'] == 'unknown']}
    if not rows:
        summary.update(unknown=devices, status='ssh_or_probe_failed')
    return evidence, summary


with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    results = list(pool.map(check, inventory['environments']))
timestamp = datetime.datetime.now(datetime.timezone.utc).isoformat()
artifact = Path('npu79-64-occupancy-20261207.json')
artifact.write_text(json.dumps({'checked_at_utc': timestamp, 'hosts': [r[0] for r in results]},
                               ensure_ascii=False, indent=2), encoding='utf-8')
report = {'checked_at_utc': timestamp, 'hosts': [r[1] for r in results], 'evidence': str(artifact)}
output = json.dumps(report, separators=(',', ':'))
if len(output.encode()) > 3800:
    for host in report['hosts']:
        host['busy'] = [{'device': row['device'], 'process_count': len(row['processes'])}
                        for row in host['busy']]
    output = json.dumps(report, separators=(',', ':'))
assert len(output.encode()) <= 3800
print(output)
