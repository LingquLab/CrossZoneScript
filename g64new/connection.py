# Copyright (c) 2026 TileXR Project.
# Explicit new-job config and matching runtime discovery only; never old evidence.
from pathlib import Path
import subprocess, shlex, json, os, re, datetime
from settings import load_request, gateway_command, evidence_dir, validate_discovery
args, config = load_request()
gateway = gateway_command(config)  # Missing entry fails before any remote action.
evidence = evidence_dir(config)
info = json.loads((evidence / 'workers.json').read_text())
validate_discovery(config, info)
workers = info['workers']
hosts = [w['ssh_target'] for w in workers]
ports = [w['ssh_port'] for w in workers]
names = [w['hostname'] for w in workers]
operator = os.environ.get('USERNAME') or os.environ.get('USER')
assert operator and re.fullmatch('[A-Za-z0-9_.-]+', operator)
job = info['ma_job_name']
base = '/tmp/tilexr/' + operator + '/' + job
stamp = datetime.datetime.fromtimestamp(info['ma_job_start_time'], datetime.timezone(datetime.timedelta(hours=8))).strftime('%Y%m%d_%H%M%S')
shared = '/mnt/sfsturbo/tilexr/workspaces/' + operator + '/runs/' + stamp + '_' + job
assert any(m['mountpoint'] == '/mnt/sfsturbo' and m['writable'] for m in info['shared_nfs_mounts'])
def cloud(i, command, data=None, timeout=120):
    assert 0 <= i < 8
    remote = ['ssh', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
              '-o', 'ConnectTimeout=10', '-p', str(ports[i]), 'root@' + hosts[i], command]
    return subprocess.run(gateway + [shlex.join(remote)], input=data, capture_output=True, timeout=timeout)
