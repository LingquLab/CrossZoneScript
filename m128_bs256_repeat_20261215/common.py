"""One fresh BS256 run; reuse verified code, kernels, leases and all128 probes."""
import ast
import base64
import hashlib
import itertools
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'pod_mixed_smallbs64'))
import mixed_config as cfg
import runtime_files
sys.path.insert(0, str(HERE))

ROOT = '/dev/shm/pr43-m128-bs256-repeat-20261215-948612e9'
ARTIFACT_ROOT = '/home/hzy/test-runs/pr43-faststart-a627e73-profile64-20261214'
WORK = Path('D:/7_server_check/crose-zone/m128-bs256-repeat-20261215-948612e9')
C_HOSTS = ['7.248.102.' + str(n) for n in range(57, 65)]
GROUPS = {
    'A32': ['7.248.102.' + str(n) for n in range(53, 57)],
    'B32': ['7.248.102.' + str(n) for n in range(65, 69)],
    **{'C32-' + '-'.join(h.rsplit('.', 1)[1] for h in hosts): list(hosts)
       for hosts in itertools.combinations(C_HOSTS, 4)},
}
HOSTS = list(dict.fromkeys(h for hosts in GROUPS.values() for h in hosts))
CONTAINERS = {h: 'deepep_test' if h in C_HOSTS else
              'openeuler-vllm-ascend-26.3.0.B063' if h in GROUPS['B32'] else
              'deepep_test_zzy' for h in HOSTS}
PORTS = {h: 2222 if h.endswith('.53') else 22 for h in HOSTS}


def bundle():
    cfg.ROOT, cfg.ARTIFACT_ROOT = ROOT, ARTIFACT_ROOT
    cfg.GROUPS, cfg.HOSTS = GROUPS, HOSTS
    cfg.CONTAINERS, cfg.PORTS = CONTAINERS, PORTS
    files = runtime_files.files()
    for name in files:
        files[name] = files[name].replace('32,64,128', '256,512,1024').replace(
            '32, 64, 128', '256, 512, 1024').replace(
            "('32','64','128')", "('256','512','1024')").replace(
            'RESOURCE_WAIT_SECONDS=1800', 'RESOURCE_WAIT_SECONDS=300')
    envs = json.loads((HERE.parent / 'green_pods/status_payload/all-pods-env-list.json').read_text())['environments']
    files['global_occupancy.py'] = (HERE.parent / 'pod_mixed_smallbs64/global_occupancy.py').read_text().replace(
        'ALL_ENVIRONMENTS_VALUE', repr(envs))
    checker = (HERE.parent / 'green_pods/status_payload/scripts/check_npu_status.py').read_text()
    assert "REMOTE_PROBE = r'''set -u\n" in checker
    files['check_global128.py'] = checker.replace(
        "REMOTE_PROBE = r'''set -u\n", "REMOTE_PROBE = r'''set -u\nexport TMPDIR=/dev/shm\n", 1)
    files['repeat_server.py'] = (HERE / 'repeat_server.py').read_text()
    for name, code in files.items():
        ast.parse(code, filename=name)
    assert "('256','512','1024')" in files['lease.py']
    assert "ready['batch_sizes']==[256,512,1024]" in files['verify_server.py']
    return files


def encoded_files():
    return {name: dict(data=base64.b64encode(code.encode()).decode(),
                      sha256=hashlib.sha256(code.encode()).hexdigest())
            for name, code in bundle().items()}


def jump(source, timeout):
    import shutil
    import subprocess
    ssh = Path('C:/Windows/System32/OpenSSH/ssh.exe')
    p = subprocess.run([str(ssh) if ssh.is_file() else shutil.which('ssh'), '-T',
        '-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8',
        '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=3',
        '-p', '8120', 'root@7.221.134.132', 'python3 -B -'], input=source,
        capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=timeout+20)
    if p.returncode:
        raise RuntimeError('Command failed; inspect saved effects before retry: ' + p.stderr[-1600:])
    return json.loads(p.stdout)


def save(name, value):
    WORK.mkdir(parents=True, exist_ok=True)
    (WORK / name).write_text(json.dumps(value, indent=2), encoding='utf-8')
