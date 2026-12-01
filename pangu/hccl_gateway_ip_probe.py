"""Resolve the existing SSH gateway on green and test that same endpoint numerically from ma-2."""
import shutil
import socket
from common import report, run, ssh_script

effective = run([shutil.which('ssh'), '-G', 'ma-0'], 'hccl-gateway-effective', timeout=15)
settings = dict(line.split(' ', 1) for line in effective.splitlines() if ' ' in line)
addresses = socket.getaddrinfo(settings['hostname'], int(settings['port']), socket.AF_INET, socket.SOCK_STREAM)
address = addresses[0][4][0]
report('hccl-numeric-gateway-probe', ssh_script('ma-2', 'remote_hccl_launch_inspect.py',
    address, settings['port'], timeout=25))
