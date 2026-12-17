import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import time
ROOT = '/tmp/pr3-recvbench-20261217-pr1-reduce-r1'
HOSTS = ['ep64-' + str(n) for n in range(57, 65)]
PORTS = [(59480, 59544), (60480, 60544), (61480, 61544), (62480, 62544)]
RUNC = 'runc --root /run/pr3-portable-state exec deepep-tilexr-pr3 /opt/pr3/venv/bin/python3 -c '
COMPATIBILITY = dict(base_revision='d7a9c0e0bb9272b58fe77649b59d9cbf31d5d64f', tilexr_revision='365cb557d05ffa9d94e5d04b41596d08a3df0385', modified_file='csrc/apis/aclnn.hpp', original_sha256='e5e16c1276ed0efe91292d4999d539fe6fd7d03b4b88851cbb3445fe21fe74d9', compatible_sha256='b1e24c2c31e67887dba4adc274bd8298ce25384c3ee35bfbb973058f8b161825', scope='Host-only optional SYRK guard; unavailable SYRK explicitly rejected')

def records(data):
    result = []
    for line in data.decode(errors='replace').splitlines():
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if isinstance(value, dict):
            result.append(value)
    return result

class Control:

    def __init__(self):
        native = Path(os.environ.get('WINDIR', 'C:\\Windows')) / 'System32/OpenSSH/ssh.exe'
        self.ssh = str(native) if native.is_file() else shutil.which('ssh')
        assert self.ssh, 'SSH unavailable'
        self.directory = Path.cwd() / 'rbp-reduce-goal-control'
        self.directory.mkdir(exist_ok=True)
        here = Path(__file__).resolve().parent
        self.worker = (here / 'worker.py').read_bytes()
        self.node = (here / 'node.py').read_bytes()
        compile(self.worker, 'recvbench-pr1d-worker.py', 'exec')
        compile(self.node, 'recvbench-pr1d-node.py', 'exec')
        self.worker_sha = hashlib.sha256(self.worker).hexdigest()

    def call(self, alias, command, *, payload=None, label, timeout=90):
        options = ['-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', '-o', 'ServerAliveInterval=10', '-o', 'ServerAliveCountMax=3']
        row = dict(alias=alias)
        try:
            process = subprocess.run([self.ssh, *options, alias, command], input=payload, capture_output=True, timeout=timeout)
            (self.directory / (label + '-' + alias + '.stdout')).write_bytes(process.stdout)
            (self.directory / (label + '-' + alias + '.stderr')).write_bytes(process.stderr)
            parsed = records(process.stdout)
            row.update(ssh_exit=process.returncode, result=parsed[-1] if parsed else None)
            if process.returncode:
                row['error_tail'] = [s[:500] for s in process.stderr.decode(errors='replace').splitlines() if s.strip() and (not s.startswith('Authorized users only.'))][-4:]
        except subprocess.TimeoutExpired:
            row.update(ssh_exit=124, result=None, error='SSH timeout; inspect remote effects before recovery')
        return row

    def occupancy(self, label, health):
        code = "\nfrom concurrent.futures import ThreadPoolExecutor\nimport json,re,subprocess\ndef one(d):\n try:\n  p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(d)],capture_output=True,text=True,timeout=12)\n  state='unknown'\n  if p.returncode==0:\n   if re.search(r'Process id\\s*:',p.stdout):state='busy'\n   elif re.search(r'NPU ID\\s*:\\s*'+str(d)+r'(?:\\s|$)',p.stdout):state='idle'\n  return {'device':d,'state':state,'exit':p.returncode}\n except subprocess.TimeoutExpired:return {'device':d,'state':'unknown','exit':124}\nwith ThreadPoolExecutor(max_workers=8) as pool:devices=list(pool.map(one,range(8)))\nwarnings=[]\nif GET_HEALTH:\n def get_health(d):\n  try:\n   p=subprocess.run(['npu-smi','info','-t','health','-i',str(d)],capture_output=True,text=True,timeout=8)\n   return {'device':d,'exit':p.returncode,'lines':[s.strip() for s in p.stdout.splitlines() if any(k in s for k in ('Health Status','Error Code','Error Information'))][:3]}\n  except subprocess.TimeoutExpired:return {'device':d,'exit':124}\n with ThreadPoolExecutor(max_workers=8) as pool:warnings=list(pool.map(get_health,range(8)))\nprint(json.dumps({'devices':devices,'all_idle':all(d['state']=='idle' for d in devices),'health_record_only':warnings}))\n".replace('GET_HEALTH', repr(health))
        with ThreadPoolExecutor(max_workers=8) as pool:
            rows = list(pool.map(lambda host: self.call(host, 'python3 -c ' + shlex.quote(code), label=label, timeout=40), HOSTS))
        return dict(utc=time.time(), hosts=rows, all_64_idle=all((row.get('ssh_exit') == 0 and row.get('result') and row['result'].get('all_idle') for row in rows)))
