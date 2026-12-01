"""Read official HCCL CLI options and check existing gateway SSH access without changing credentials."""
import json
import ipaddress
import pathlib
import re
import subprocess
import sys

root = pathlib.Path.home() / 'work/tilexr_moonep_validation/hccl-qualification/cann-9.2.2'
source = root / 'source'
readme = (source / 'README_en.md').read_text(errors='replace')
options = []
for line in readme.splitlines():
    if '|' in line and re.search(r'(?<!\w)-[A-Za-z](?=[,\s`|])', line):
        cells = [value.strip() for value in line.strip().strip('|').split('|')]
        if len(cells) >= 2:
            options.append({'parameter': cells[0][:100], 'description': cells[1][:350]})
selected_lines = []
for number, line in enumerate(readme.splitlines(), 1):
    if len(selected_lines) < 8 and re.search(r'--acclmode|--check|--minbytes|--npus|--nthreads|--warmup|--iters|--opname', line):
        selected_lines.append({'line': number, 'text': line[:450]})
mpi = subprocess.run(['/usr/local/openmpi/bin/mpirun', '--version'],
    capture_output=True, text=True, timeout=5)
gateway_host = 'csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com'
gateway_port = 31815
if len(sys.argv) == 3:
    gateway_host = str(ipaddress.IPv4Address(sys.argv[1]))
    gateway_port = int(sys.argv[2])
    assert 1 <= gateway_port <= 65535
gateway = subprocess.run(['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=5',
    '-o', 'StrictHostKeyChecking=accept-new', '-o', 'UserKnownHostsFile=' + str(root / 'known_hosts'),
    '-p', str(gateway_port), 'ma-user@' + gateway_host, 'hostname'],
    capture_output=True, text=True, timeout=10)
error = gateway.stderr.lower()
reason = 'authentication' if 'permission denied' in error else 'dns' if 'resolve hostname' in error else \
         'timeout' if 'timed out' in error else 'connection_refused' if 'refused' in error else 'other' if gateway.returncode else None
print(json.dumps({'read_only': True, 'cli_options': options[:32],
    'selected_usage_documentation': selected_lines,
    'mpi_version': mpi.stdout.strip().splitlines()[:3],
    'gateway_ssh': {'exit_code': gateway.returncode, 'reason': reason,
        'numeric_address_used': len(sys.argv) == 3,
        'hostname': gateway.stdout.strip() if gateway.returncode == 0 else None},
    'device_work_launched': False, 'credentials_changed': False}))
