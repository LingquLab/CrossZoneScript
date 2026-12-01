"""Read official HCCL CLI options and check existing gateway SSH access without changing credentials."""
import json
import pathlib
import re
import subprocess

root = pathlib.Path.home() / 'work/tilexr_moonep_validation/hccl-qualification/cann-9.2.2'
source = root / 'source'
readme = (source / 'README_en.md').read_text(errors='replace')
options = []
for line in readme.splitlines():
    if '|' in line and re.search(r'(?<!\w)-[A-Za-z](?=[,\s`|])', line):
        cells = [value.strip() for value in line.strip().strip('|').split('|')]
        if len(cells) >= 2:
            options.append({'parameter': cells[0][:100], 'description': cells[1][:350]})
mpi = subprocess.run(['/usr/local/openmpi/bin/mpirun', '--version'],
    capture_output=True, text=True, timeout=5)
gateway = subprocess.run(['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=5',
    '-o', 'StrictHostKeyChecking=accept-new', '-o', 'UserKnownHostsFile=' + str(root / 'known_hosts'),
    '-p', '31815', 'ma-user@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com', 'hostname'],
    capture_output=True, text=True, timeout=10)
error = gateway.stderr.lower()
reason = 'authentication' if 'permission denied' in error else 'dns' if 'resolve hostname' in error else \
         'timeout' if 'timed out' in error else 'connection_refused' if 'refused' in error else 'other' if gateway.returncode else None
print(json.dumps({'read_only': True, 'cli_options': options[:32],
    'mpi_version': mpi.stdout.strip().splitlines()[:3],
    'gateway_ssh': {'exit_code': gateway.returncode, 'reason': reason,
        'hostname': gateway.stdout.strip() if gateway.returncode == 0 else None},
    'device_work_launched': False, 'credentials_changed': False}))
