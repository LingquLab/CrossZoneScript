"""One gateway connection, concurrent worker-local setup or artifact deploy."""
import base64, json, shlex, subprocess
from pathlib import Path
from connection import gateway, hosts, ports, names, job, evidence

REMOTE = r'''
import base64, concurrent.futures, json, os, socket, subprocess, sys
request = json.load(sys.stdin)
assert request['job'] in os.environ.get('VC_WORKER_HOSTS', '')
assert socket.gethostname() == request['control_hostname']
data = base64.b64decode(request['data'])
def run(item):
    command = ['bash', '-c', item['command']] if item['index'] == 0 and not request['initialize_hosts'] else ['ssh', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=' + ('accept-new' if request['initialize_hosts'] else 'yes'), '-o', 'ConnectTimeout=10', '-p', str(item['port']), 'root@' + item['host'], item['command']]
    result = subprocess.run(command, input=data, capture_output=True, timeout=item['timeout'])
    return dict(index=item['index'], code=result.returncode, stdout=base64.b64encode(result.stdout).decode(), stderr=base64.b64encode(result.stderr).decode())
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
    rows = list(pool.map(run, request['items']))
print('__G64_FANOUT_JSON__' + json.dumps(rows, separators=(',', ':')))
'''

def fanout(command, data=b'', timeout=180, label='fanout', indices=range(8), initialize_hosts=False):
    """No retries. Caller handles terminal failure and preserves per-node evidence."""
    items = [dict(index=i, host=hosts[i], port=ports[i], command=command, timeout=timeout) for i in indices]
    request = dict(initialize_hosts=initialize_hosts, job=job, control_hostname=names[0], data=base64.b64encode(data).decode(), items=items)
    strict_gateway = [arg.replace('StrictHostKeyChecking=accept-new', 'StrictHostKeyChecking=yes') for arg in gateway]
    result = subprocess.run(strict_gateway + [shlex.join(['python3', '-c', REMOTE])],
                            input=json.dumps(request).encode(), capture_output=True, timeout=timeout + 30)
    (evidence / (label + '-control.out')).write_bytes(result.stdout)
    (evidence / (label + '-control.err')).write_bytes(result.stderr)
    assert result.returncode == 0, 'control connection failed; no automatic replay'
    marker = b'__G64_FANOUT_JSON__'
    rows = json.loads(result.stdout.rsplit(marker, 1)[1])
    assert sorted(row['index'] for row in rows) == sorted(item['index'] for item in items)
    for row in rows:
        (evidence / (label + '-' + str(row['index']) + '.out')).write_bytes(base64.b64decode(row['stdout']))
        (evidence / (label + '-' + str(row['index']) + '.err')).write_bytes(base64.b64decode(row['stderr']))
    assert all(row['code'] == 0 for row in rows), 'worker stage failed; inspect saved per-node evidence'
    return rows
