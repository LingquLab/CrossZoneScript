"""Offline fetch, build (on Jump-53/megamoe_hzy_p257), and 16-host Pod-A/B/C deploy for full5_distributed (f85b52e)."""
import base64
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys

REPO_URL = 'https://github.com/LingquLab/DeepGEMM-Ascend.git'
COMMIT = 'f85b52e238e451401e33733abbd1ff7da86a0f5a'
ROOT = '/dev/shm/full5-f85b52e-20261221'
CANN = '/usr/local/Ascend/cann-9.3.0.P257'
CTR_NAME = 'megamoe_hzy_p257'
UNIFIED_IMAGE = 'dsv41-ascend:1202-r207-132313aa'

A_HOSTS = ['7.248.102.' + str(n) for n in range(53, 57)]
B_HOSTS = ['7.248.102.' + str(n) for n in range(65, 69)]
C_HOSTS = ['7.248.102.' + str(n) for n in range(57, 65)]
HOSTS = A_HOSTS + B_HOSTS + C_HOSTS
SSH_PORTS = {'7.248.102.53': 2222}


def ssh_exe():
    p = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'System32/OpenSSH/ssh.exe'
    return str(p) if p.is_file() else (shutil.which('ssh') or 'ssh')


def run_local(argv, timeout=240, **kwargs):
    env = dict(os.environ, GIT_TERMINAL_PROMPT='0')
    p = subprocess.run(argv, capture_output=True, timeout=timeout, env=env, **kwargs)
    if p.returncode != 0:
        err = p.stderr.decode('utf-8', 'replace') if isinstance(p.stderr, bytes) else (p.stderr or '')
        raise RuntimeError(f'{argv[0]} failed (rc={p.returncode}): {err[-1200:]}')
    return p.stdout


def fetch_source_archive(work):
    work.mkdir(parents=True, exist_ok=True)
    repo = work / 'repo'
    if not (repo / '.git').is_dir():
        run_local(['git', 'init', '-q', str(repo)], timeout=30)
    run_local(
        ['git', '-C', str(repo), 'fetch', '--depth=1', '--no-tags', REPO_URL,
         f'{COMMIT}:refs/candidates/full5-{COMMIT}'],
        timeout=240,
    )
    arc = work / f'full5-{COMMIT[:12]}.tar.gz'
    run_local(
        ['git', '-C', str(repo), 'archive', '--format=tar.gz', '-o', str(arc), COMMIT],
        timeout=120,
    )
    return arc


def upload_to_jump(local_path, remote_path, timeout=180):
    data = Path(local_path).read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    code = (
        'import hashlib, json, pathlib, sys; '
        'p = pathlib.Path(' + repr(remote_path) + '); p.parent.mkdir(parents=True, exist_ok=True); '
        'd = sys.stdin.buffer.read(); '
        'assert hashlib.sha256(d).hexdigest() == ' + repr(digest) + '; '
        'p.write_bytes(d); print(json.dumps({"sha256": ' + repr(digest) + ', "bytes": len(d)}))'
    )
    out = run_local(
        [
            ssh_exe(), '-T',
            '-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8',
            '-p', '8120', 'root@7.221.134.132', 'python3 -B -c ' + shlex.quote(code),
        ],
        timeout=timeout,
        input=data,
    )
    return json.loads(out.decode('utf-8', 'replace'))


ENSURE_CTR_HOST = r'''import json, os, subprocess
name = C_NAME
image = C_IMAGE
p = subprocess.run(['docker', 'inspect', name], capture_output=True, text=True, timeout=12)
if p.returncode == 0:
    info = json.loads(p.stdout)[0]
    if info['Config'].get('Image') == image and info['HostConfig'].get('NetworkMode') == 'host' and info['HostConfig'].get('IpcMode') == 'host':
        if not info['State'].get('Running'):
            subprocess.run(['docker', 'start', name], check=True, capture_output=True, text=True, timeout=20)
        print(json.dumps({'status': 'reused', 'id': info['Id'][:12]}))
        raise SystemExit(0)
    subprocess.run(['docker', 'rm', '-f', name], check=True, capture_output=True, text=True, timeout=20)
chk_img = subprocess.run(['docker', 'image', 'inspect', image], capture_output=True, text=True, timeout=12)
assert chk_img.returncode == 0, 'Image missing: ' + image
cmd = ['docker', 'run', '-d', '--name', name, '--net=host', '--ipc=host', '--privileged', '--entrypoint', '/usr/bin/sleep']
for dev in ['/dev/davinci' + str(i) for i in range(8)] + ['/dev/davinci_manager', '/dev/devmm_svm', '/dev/hisi_hdc']:
    if os.path.exists(dev):
        cmd += ['--device', dev + ':' + dev]
for path in ['/dev/ummu', '/dev/uburma', '/etc/hixlep', '/lib/route.conf', '/etc/hccn.conf',
             '/etc/ascend_install.info', '/usr/local/Ascend/driver', '/usr/local/dcmi',
             '/usr/bin/urma_admin', '/usr/local/sbin/npu-smi', '/usr/local/bin/npu-smi', '/share']:
    if os.path.exists(path):
        cmd += ['-v', path + ':' + path]
cmd += [image, 'infinity']
r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
assert r.returncode == 0, (r.stderr or '')[-500:]
print(json.dumps({'status': 'created', 'id': r.stdout.strip()[:12]}))
'''

DEPLOY_HOST = r'''import hashlib, inspect, json, os, pathlib, subprocess, tarfile

root = pathlib.Path(H_ROOT)
ctr = H_CTR
cann = H_CANN
arc_sha = H_ARC_SHA

p = subprocess.run(['docker', 'inspect', ctr], capture_output=True, text=True, timeout=12)
assert p.returncode == 0, 'docker inspect failed'
info = json.loads(p.stdout)[0]
assert info['State']['Running'] and info['HostConfig']['NetworkMode'] == 'host'

arc = root / 'full5-deploy.tar.gz'
assert hashlib.sha256(arc.read_bytes()).hexdigest() == arc_sha, 'deploy tar sha mismatch'
with tarfile.open(arc) as tf:
    kwargs = {'filter': 'fully_trusted'} if 'filter' in inspect.signature(tf.extractall).parameters else {}
    tf.extractall(root, **kwargs)

verify_cmd = (
    '. ' + cann + '/set_env.sh >/dev/null 2>&1 && '
    'if ldd ' + str(root / 'build/full5_distributed_host') + ' | grep -q "not found"; then exit 1; fi && '
    'python3 -B ' + str(root / 'scripts/run_full5_distributed.py') + ' --dry-run '
    '--build-dir ' + str(root / 'build') + ' --nnodes 8 --node-rank 0 '
    '--master-addr 7.248.102.57 --tokens 1024 --local-experts 6 >/dev/null'
)
pv = subprocess.run(['docker', 'exec', ctr, 'bash', '-c', verify_cmd], capture_output=True, text=True, timeout=30)
assert pv.returncode == 0, 'verify failed: ' + (pv.stderr or '')[-800:] + ' | ' + (pv.stdout or '')[-300:]
print(json.dumps({'pass_': True, 'container': ctr, 'container_id': info['Id'][:12]}))
'''

PREPARE_JUMP = r'''from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib, inspect, json, os, pathlib, shutil, subprocess, tarfile, time

root = pathlib.Path(J_ROOT)
src_dir = root / 'src'
build_dir = root / 'build'
sdk_dst = root / 'tilexr-sdk'
scripts_dir = root / 'scripts'
root.mkdir(parents=True, exist_ok=True)

# 1. Select TileXR SDK with required 32-QP symbols
candidates = [
    '/share/deepep-test-r207-fydzY3or/workspace/tilexr-sdk-main-2fc73dd',
    '/share/deepep-test-r207-fydzY3or/workspace/tilexr-sdk-row27',
]
chosen_sdk = None
for cand in candidates:
    cp = pathlib.Path(cand)
    so = cp / 'lib64/libtile-comm.so'
    if not (so.is_file() and (cp / 'include/tilexr/comm/api.h').is_file() and (cp / 'include/tilexr/comm/udma/device/api.h').is_file()):
        continue
    nm = subprocess.run(['nm', '-D', str(so)], capture_output=True, text=True, timeout=15)
    if 'TileXRCommInitRankWithSharedQpDomain' in nm.stdout and 'TileXRCommHostAllGatherTimeout' in nm.stdout:
        chosen_sdk = cand
        break
assert chosen_sdk is not None, 'No compatible TileXR SDK found on /share'

if sdk_dst.exists():
    shutil.rmtree(sdk_dst)
shutil.copytree(chosen_sdk, sdk_dst)

# 2. Extract source archive
if src_dir.exists():
    shutil.rmtree(src_dir)
src_dir.mkdir(parents=True, exist_ok=True)
with tarfile.open(root / 'full5-source.tar.gz') as tf:
    kwargs = {'filter': 'data'} if 'filter' in inspect.signature(tf.extractall).parameters else {}
    tf.extractall(src_dir, **kwargs)

# 3. Ensure local Jump-53 container is running
p_ctr = subprocess.run(['python3', '-B', '-'], input=J_ENSURE_CTR, capture_output=True, text=True, timeout=60)
assert p_ctr.returncode == 0, 'local ctr failed: ' + (p_ctr.stderr or p_ctr.stdout or '')[-400:]

# 4. Build full5_distributed.o and full5_distributed_host inside megamoe_hzy_p257 (CPU-only)
t0 = time.monotonic()
build_cmd = (
    'set -euo pipefail; '
    '. ' + J_CANN + '/set_env.sh >/dev/null 2>&1; '
    'export TILEXR_PREFIX=' + str(sdk_dst) + '; '
    'if command -v g++ >/dev/null 2>&1; then export CXX=g++; '
    'else export CXX=' + J_CANN + '/tools/hcc/bin/aarch64-target-linux-gnu-g++; fi; '
    'bash ' + str(src_dir / 'tests/megamoe_pooled/run_full5_distributed.sh') + ' build ' + str(build_dir)
)
pb = subprocess.run(['docker', 'exec', J_CTR, 'bash', '-c', build_cmd], capture_output=True, text=True, timeout=600)
assert pb.returncode == 0, 'build failed rc=' + str(pb.returncode) + ' stderr=' + (pb.stderr or '')[-1500:] + ' stdout=' + (pb.stdout or '')[-800:]
build_seconds = round(time.monotonic() - t0, 2)

assert (build_dir / 'full5_distributed.o').is_file()
assert (build_dir / 'full5_distributed_host').is_file()

# Verify ldd on Jump-53 container
ldd_cmd = '. ' + J_CANN + '/set_env.sh >/dev/null 2>&1 && ldd ' + str(build_dir / 'full5_distributed_host')
pl = subprocess.run(['docker', 'exec', J_CTR, 'bash', '-c', ldd_cmd], capture_output=True, text=True, timeout=20)
assert pl.returncode == 0 and 'not found' not in pl.stdout, 'ldd missing deps: ' + pl.stdout

# 5. Pack deployable bundle (build artifacts + tilexr-sdk lib64 + launcher script)
scripts_dir.mkdir(parents=True, exist_ok=True)
shutil.copy2(src_dir / 'tests/megamoe_pooled/run_full5_distributed.py', scripts_dir / 'run_full5_distributed.py')
deploy_arc = root / 'full5-deploy.tar.gz'
with tarfile.open(deploy_arc, 'w:gz') as tf:
    tf.add(build_dir / 'full5_distributed.o', arcname='build/full5_distributed.o')
    tf.add(build_dir / 'full5_distributed_host', arcname='build/full5_distributed_host')
    tf.add(sdk_dst / 'lib64', arcname='tilexr-sdk/lib64')
    tf.add(scripts_dir / 'run_full5_distributed.py', arcname='scripts/run_full5_distributed.py')
arc_sha = hashlib.sha256(deploy_arc.read_bytes()).hexdigest()

ssh_ports = J_SSH_PORTS


def ssh_cmd(host, tty=False):
    c = ['ssh']
    if tty:
        c.append('-T')
    c += ['-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8']
    if host in ssh_ports:
        c += ['-p', str(ssh_ports[host])]
    c.append('root@' + host)
    return c


def scp_to(host, src, dst):
    c = ['scp', '-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8']
    if host in ssh_ports:
        c += ['-P', str(ssh_ports[host])]
    c += [str(src), 'root@{}:{}'.format(host, dst)]
    subprocess.run(c, check=True, capture_output=True, text=True, timeout=120)


# 6. Ensure containers and deploy across all 16 hosts
def deploy_one(host):
    try:
        pe = subprocess.run(ssh_cmd(host, tty=True) + ['python3 -B -'], input=J_ENSURE_CTR, capture_output=True, text=True, timeout=60)
        assert pe.returncode == 0, 'ctr: ' + (pe.stderr or pe.stdout or '')[-300:]
        subprocess.run(ssh_cmd(host) + ['mkdir -p ' + str(root)], check=True, capture_output=True, text=True, timeout=20)
        chk = subprocess.run(ssh_cmd(host) + ['sha256sum ' + str(deploy_arc) + ' 2>/dev/null || true'], capture_output=True, text=True, timeout=20)
        if arc_sha not in (chk.stdout or ''):
            scp_to(host, deploy_arc, deploy_arc)
        code = J_DEPLOY_HOST.replace('H_ARC_SHA', repr(arc_sha))
        pd = subprocess.run(ssh_cmd(host, tty=True) + ['python3 -B -'], input=code, capture_output=True, text=True, timeout=60)
        assert pd.returncode == 0, (pd.stderr or pd.stdout or '')[-500:]
        return dict(host=host, **json.loads(pd.stdout))
    except Exception as exc:
        return dict(host=host, pass_=False, error=str(exc)[-500:])


with ThreadPoolExecutor(max_workers=16) as pool:
    nodes = list(pool.map(deploy_one, J_HOSTS))

valid = sorted(n['host'] for n in nodes if n.get('pass_'))
failed = [dict(host=n['host'], error=n.get('error', '')) for n in nodes if not n.get('pass_')]
state = dict(
    stage='full5_f85b52e_offline_ready',
    pass_=(len(valid) >= 8),
    all_16_ready=(len(valid) == 16),
    commit=J_COMMIT,
    chosen_tilexr_sdk=chosen_sdk,
    build_seconds=build_seconds,
    deploy_tar_bytes=deploy_arc.stat().st_size,
    deploy_tar_sha256=arc_sha,
    valid_host_count=len(valid),
    valid_hosts=valid,
    failed_hosts=failed,
    container=J_CTR,
    npu_initialized=False,
    observed_at_utc=datetime.now(timezone.utc).isoformat(),
)
(root / 'offline-state.json').write_text(json.dumps(state, indent=2))
print(json.dumps(state))
raise SystemExit(0 if state['pass_'] else 1)
'''


def main():
    work = Path.cwd() / '.full5-f85b52e-work'
    src_arc = fetch_source_archive(work)
    upload_to_jump(src_arc, ROOT + '/full5-source.tar.gz', timeout=180)
    ensure_ctr = (
        ENSURE_CTR_HOST
        .replace('C_NAME', repr(CTR_NAME))
        .replace('C_IMAGE', repr(UNIFIED_IMAGE))
    )
    deploy_host = (
        DEPLOY_HOST
        .replace('H_ROOT', repr(ROOT))
        .replace('H_CTR', repr(CTR_NAME))
        .replace('H_CANN', repr(CANN))
    )
    src = (
        PREPARE_JUMP
        .replace('J_ROOT', repr(ROOT))
        .replace('J_CANN', repr(CANN))
        .replace('J_CTR', repr(CTR_NAME))
        .replace('J_COMMIT', repr(COMMIT))
        .replace('J_ENSURE_CTR', repr(ensure_ctr))
        .replace('J_DEPLOY_HOST', repr(deploy_host))
        .replace('J_SSH_PORTS', repr(SSH_PORTS))
        .replace('J_HOSTS', repr(HOSTS))
    )
    p = subprocess.run(
        [
            ssh_exe(), '-T',
            '-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8',
            '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=3',
            '-p', '8120', 'root@7.221.134.132', 'python3 -B -',
        ],
        input=src, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=900,
    )
    if p.returncode != 0:
        sys.stderr.write((p.stderr or '')[-1800:] + '\n' + (p.stdout or '')[-1200:])
        return 1
    sys.stdout.write(p.stdout)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
