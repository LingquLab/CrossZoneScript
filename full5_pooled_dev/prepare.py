"""Offline fetch, build (on .57/CANN 9.3.0.P257), and 16-host Pod-A/B/C deploy for full5_distributed (f85b52e)."""
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys

REPO_URL = 'https://github.com/LingquLab/DeepGEMM-Ascend.git'
COMMIT = '99f2e41e0439eecb7b4f7ccb4c7f0d06afbf9b8b'
ROOT = '/dev/shm/full5-99f2e41-20261221'
BUILD_HOST = '7.248.102.57'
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


ENSURE_HOST_CTR = r'''import json, os, subprocess

pref_ctr = C_NAME
pref_img = C_IMAGE


def probe_cann(ctr):
    cmd = (
        'for d in /usr/local/Ascend/cann-9.3.0.P257 /usr/local/Ascend/cann-9.3.0 /usr/local/Ascend/cann; do '
        'if [ -f "$d/set_env.sh" ] && [ -f "$d/lib64/libascendcl.so" ]; then echo "$d"; exit 0; fi; '
        'done; exit 1'
    )
    p = subprocess.run(['docker', 'exec', ctr, 'bash', '-c', cmd], capture_output=True, text=True, timeout=12)
    if p.returncode != 0:
        return None
    # Verify /dev/shm is shared with host
    host_ino = os.stat('/dev/shm').st_ino
    pi = subprocess.run(['docker', 'exec', ctr, 'python3', '-c', 'import os; print(os.stat("/dev/shm").st_ino)'],
                        capture_output=True, text=True, timeout=10)
    if pi.returncode != 0 or int((pi.stdout or '0').strip() or '0') != host_ino:
        return None
    return p.stdout.strip()


# 1. Reuse or create megamoe_hzy_p257 if preferred image exists
p = subprocess.run(['docker', 'inspect', pref_ctr], capture_output=True, text=True, timeout=12)
if p.returncode == 0:
    info = json.loads(p.stdout)[0]
    if info['HostConfig'].get('NetworkMode') == 'host' and info['HostConfig'].get('IpcMode') == 'host':
        if not info['State'].get('Running'):
            subprocess.run(['docker', 'start', pref_ctr], capture_output=True, text=True, timeout=20)
        cann = probe_cann(pref_ctr)
        if cann:
            print(json.dumps({'ctr': pref_ctr, 'cann': cann, 'mode': 'reused_pref'}))
            raise SystemExit(0)

chk = subprocess.run(['docker', 'image', 'inspect', pref_img], capture_output=True, text=True, timeout=10)
if chk.returncode == 0:
    subprocess.run(['docker', 'rm', '-f', pref_ctr], capture_output=True, text=True, timeout=15)
    cmd = ['docker', 'run', '-d', '--name', pref_ctr, '--net=host', '--ipc=host', '--privileged', '--entrypoint', '/usr/bin/sleep']
    for dev in ['/dev/davinci' + str(i) for i in range(8)] + ['/dev/davinci_manager', '/dev/devmm_svm', '/dev/hisi_hdc']:
        if os.path.exists(dev):
            cmd += ['--device', dev + ':' + dev]
    for path in ['/dev/ummu', '/dev/uburma', '/etc/hixlep', '/lib/route.conf', '/etc/hccn.conf',
                 '/etc/hccl_rootinfo.json', '/etc/ascend_install.info', '/usr/local/Ascend/driver', '/usr/local/dcmi',
                 '/usr/bin/urma_admin', '/usr/local/sbin/npu-smi', '/usr/local/bin/npu-smi', '/share']:
        if os.path.exists(path):
            cmd += ['-v', path + ':' + path]
    cmd += [pref_img, 'infinity']
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    if r.returncode == 0:
        cann = probe_cann(pref_ctr)
        if cann:
            print(json.dumps({'ctr': pref_ctr, 'cann': cann, 'mode': 'created_pref'}))
            raise SystemExit(0)

# 2. Reuse any persistent running host-network container with CANN 9.3.0 & shared /dev/shm
ps = subprocess.run(['docker', 'ps', '--format', '{{.Names}}'], capture_output=True, text=True, timeout=10)
candidates = [c.strip() for c in ps.stdout.splitlines() if c.strip() and c.strip() not in ('usgvpn', 'grafana', 'confident_antonelli')]
priority = ['megamoe_hzy_full5', 'deepep_test', 'cjw-a5-1209', 'pxt_test_v3', 'deepgemm']
persistent = [c for c in priority if c in candidates] + [c for c in candidates if c not in priority and not c.startswith('ep16_')]
for ctr in persistent:
    pi = subprocess.run(['docker', 'inspect', ctr], capture_output=True, text=True, timeout=10)
    if pi.returncode != 0:
        continue
    info = json.loads(pi.stdout)[0]
    if info['HostConfig'].get('NetworkMode') != 'host':
        continue
    cann = probe_cann(ctr)
    if cann:
        print(json.dumps({'ctr': ctr, 'cann': cann, 'mode': 'reused_existing'}))
        raise SystemExit(0)

# 3. Create lightweight idle megamoe_hzy_full5 from any local CANN 9.3.0 image
imgs_p = subprocess.run(['docker', 'images', '--format', '{{.Repository}}:{{.Tag}}'], capture_output=True, text=True, timeout=10)
img_list = [x.strip() for x in imgs_p.stdout.splitlines() if x.strip() and '<none>' not in x]
cann_imgs = [x for x in img_list if 'cann9.3.0' in x or 'vllm-ascend' in x or 'deepep' in x]
fb_ctr = 'megamoe_hzy_full5'
for img in cann_imgs[:4]:
    subprocess.run(['docker', 'rm', '-f', fb_ctr], capture_output=True, text=True, timeout=15)
    cmd = ['docker', 'run', '-d', '--name', fb_ctr, '--net=host', '--ipc=host', '--privileged', '--entrypoint', '/usr/bin/sleep']
    for dev in ['/dev/davinci' + str(i) for i in range(8)] + ['/dev/davinci_manager', '/dev/devmm_svm', '/dev/hisi_hdc']:
        if os.path.exists(dev):
            cmd += ['--device', dev + ':' + dev]
    for path in ['/dev/ummu', '/dev/uburma', '/etc/hixlep', '/lib/route.conf', '/etc/hccn.conf',
                 '/etc/hccl_rootinfo.json', '/etc/ascend_install.info', '/usr/local/Ascend/driver', '/usr/local/dcmi',
                 '/usr/bin/urma_admin', '/usr/local/sbin/npu-smi', '/usr/local/bin/npu-smi', '/share']:
        if os.path.exists(path):
            cmd += ['-v', path + ':' + path]
    cmd += [img, 'infinity']
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    if r.returncode == 0:
        cann = probe_cann(fb_ctr)
        if cann:
            print(json.dumps({'ctr': fb_ctr, 'cann': cann, 'mode': 'created_fallback', 'image': img}))
            raise SystemExit(0)
    subprocess.run(['docker', 'rm', '-f', fb_ctr], capture_output=True, text=True, timeout=15)

raise AssertionError('No suitable CANN container found on host')
'''

DEPLOY_HOST = r'''import hashlib, inspect, json, os, pathlib, subprocess, tarfile

root = pathlib.Path(H_ROOT)
ctr = H_CTR
cann = H_CANN
arc_sha = H_ARC_SHA

arc = root / 'full5-deploy.tar.gz'
assert hashlib.sha256(arc.read_bytes()).hexdigest() == arc_sha, 'deploy tar sha mismatch'
with tarfile.open(arc) as tf:
    kwargs = {'filter': 'fully_trusted'} if 'filter' in inspect.signature(tf.extractall).parameters else {}
    tf.extractall(root, **kwargs)

if os.path.isfile('/etc/hccl_rootinfo.json'):
    chk_ri = subprocess.run(['docker', 'exec', ctr, 'test', '-f', '/etc/hccl_rootinfo.json'], capture_output=True, timeout=10)
    if chk_ri.returncode != 0:
        subprocess.run(['docker', 'cp', '/etc/hccl_rootinfo.json', ctr + ':/etc/hccl_rootinfo.json'], capture_output=True, timeout=15)

verify_cmd = (
    '. ' + cann + '/set_env.sh >/dev/null 2>&1 && '
    'export LD_LIBRARY_PATH=' + str(root / 'tilexr-sdk/lib64') + ':' + cann + '/lib64:${LD_LIBRARY_PATH:-} && '
    'test -f ' + str(root / 'build/full5_distributed.o') + ' && '
    'test -f ' + str(root / 'build/full5_distributed_profiled.o') + ' && '
    'if ldd ' + str(root / 'build/full5_distributed_host') + ' | grep -q "not found"; then '
    'ldd ' + str(root / 'build/full5_distributed_host') + ' >&2; exit 1; fi && '
    'python3 -B ' + str(root / 'scripts/run_full5_distributed.py') + ' --dry-run --profile 1 '
    '--build-dir ' + str(root / 'build') + ' --nnodes 4 --node-rank 0 '
    '--master-addr 7.248.102.57 --tokens 1024 --local-experts 12 >/dev/null'
)
pv = subprocess.run(['docker', 'exec', ctr, 'bash', '-c', verify_cmd], capture_output=True, text=True, timeout=30)
assert pv.returncode == 0, 'verify failed: ' + (pv.stderr or '')[-800:] + ' | ' + (pv.stdout or '')[-300:]
print(json.dumps({'pass_': True, 'container': ctr, 'cann': cann}))
'''

BUILD_ON_NODE = r'''import hashlib, inspect, json, os, pathlib, shutil, subprocess, tarfile, time

root = pathlib.Path(B_ROOT)
ctr = B_CTR
cann = B_CANN
src_dir = root / 'src'
build_dir = root / 'build'
sdk_dst = root / 'tilexr-sdk'
scripts_dir = root / 'scripts'

if src_dir.exists():
    shutil.rmtree(src_dir)
src_dir.mkdir(parents=True, exist_ok=True)
with tarfile.open(root / 'full5-source.tar.gz') as tf:
    kwargs = {'filter': 'data'} if 'filter' in inspect.signature(tf.extractall).parameters else {}
    tf.extractall(src_dir, **kwargs)

for rel in ('tests/megamoe_pooled/run_full5_distributed.sh', 'tests/megamoe_pooled/run_full5_distributed.py', 'tests/megamoe_pooled/full5_profiled_npu.asc'):
    fp = src_dir / rel
    if fp.is_file():
        fp.write_bytes(fp.read_bytes().replace(b'\r\n', b'\n'))

# Apply AIV sub_block_id + lid < psz fix to full5_profiled_npu.asc (99f2e41 bug fix)
prof_asc = src_dir / 'tests/megamoe_pooled/full5_profiled_npu.asc'
txt = prof_asc.read_text(encoding='utf-8')
old_blk = """    if ASCEND_IS_AIC {
        const uint32_t phys = static_cast<uint32_t>(asc_get_block_idx());
        if (phys < kMaxAICores) {
            const uint32_t pool = run.pool_map.aic_pool[phys];
            const uint32_t lid = run.pool_map.aic_local_id[phys];
            if (pool == static_cast<uint32_t>(PoolId::kG) && lid < kMaxAICores) {
                const uint32_t psz = run.pool_map.pool_size[pool];
                run_gmm_pool(run, lid, psz);
                const uint64_t t_exit = DeviceMemOps::now_cycle();
                auto* slot = (prof != nullptr) ? &prof->env[pool][lid] : nullptr;
                record_envelope_exit(slot, PoolId::kG, lid, run.epoch, t_entry, t_exit);
            }
        }
        return;
    }

    if ASCEND_IS_AIV {
        const uint32_t phys = static_cast<uint32_t>(asc_get_block_idx());
        if (phys >= kMaxAIVCores) return;
        const uint32_t pool = run.pool_map.aiv_pool[phys];
        const uint32_t lid = run.pool_map.aiv_local_id[phys];
        if (pool >= kNumPools || lid >= kMaxAIVCores) return;"""
new_blk = """    if ASCEND_IS_AIC {
        const uint32_t phys = static_cast<uint32_t>(block_idx);
        if (phys < kMaxAICores) {
            const uint32_t pool = run.pool_map.aic_pool[phys];
            const uint32_t lid = run.pool_map.aic_local_id[phys];
            if (pool == static_cast<uint32_t>(PoolId::kG)) {
                const uint32_t psz = run.pool_map.pool_size[pool];
                if (lid < psz) {
                    run_gmm_pool(run, lid, psz);
                    const uint64_t t_exit = DeviceMemOps::now_cycle();
                    auto* slot = (prof != nullptr) ? &prof->env[pool][lid] : nullptr;
                    record_envelope_exit(slot, PoolId::kG, lid, run.epoch, t_entry, t_exit);
                }
            }
        }
        return;
    }

    if ASCEND_IS_AIV {
        const uint32_t core_idx = static_cast<uint32_t>(block_idx);
        const uint32_t sub = static_cast<uint32_t>(asc_get_sub_block_id());
        const uint32_t phys = 2u * core_idx + sub;
        if (phys >= kMaxAIVCores) return;
        const uint32_t pool = run.pool_map.aiv_pool[phys];
        const uint32_t lid = run.pool_map.aiv_local_id[phys];
        if (pool >= kNumPools || lid >= run.pool_map.pool_size[pool]) return;"""
assert old_blk in txt, 'expected AIV block not found in full5_profiled_npu.asc'
prof_asc.write_text(txt.replace(old_blk, new_blk, 1), encoding='utf-8')

t0 = time.monotonic()
build_cmd = (
    'set -euo pipefail; '
    '. ' + cann + '/set_env.sh >/dev/null 2>&1; '
    'export TILEXR_PREFIX=' + str(sdk_dst) + '; '
    'if command -v g++ >/dev/null 2>&1; then export CXX=g++; '
    'else export CXX=' + cann + '/tools/hcc/bin/aarch64-target-linux-gnu-g++; fi; '
    'bash ' + str(src_dir / 'tests/megamoe_pooled/run_full5_distributed.sh') + ' build ' + str(build_dir)
)
pb = subprocess.run(['docker', 'exec', ctr, 'bash', '-c', build_cmd], capture_output=True, text=True, timeout=600)
assert pb.returncode == 0, 'build failed rc=' + str(pb.returncode) + ' stderr=' + (pb.stderr or '')[-1500:] + ' stdout=' + (pb.stdout or '')[-800:]
build_seconds = round(time.monotonic() - t0, 2)

assert (build_dir / 'full5_distributed.o').is_file()
assert (build_dir / 'full5_distributed_profiled.o').is_file()
assert (build_dir / 'full5_distributed_host').is_file()

scripts_dir.mkdir(parents=True, exist_ok=True)
shutil.copy2(src_dir / 'tests/megamoe_pooled/run_full5_distributed.py', scripts_dir / 'run_full5_distributed.py')
deploy_arc = root / 'full5-deploy.tar.gz'
with tarfile.open(deploy_arc, 'w:gz') as tf:
    tf.add(build_dir / 'full5_distributed.o', arcname='build/full5_distributed.o')
    tf.add(build_dir / 'full5_distributed_profiled.o', arcname='build/full5_distributed_profiled.o')
    tf.add(build_dir / 'full5_distributed_host', arcname='build/full5_distributed_host')
    tf.add(sdk_dst / 'lib64', arcname='tilexr-sdk/lib64')
    tf.add(scripts_dir / 'run_full5_distributed.py', arcname='scripts/run_full5_distributed.py')
arc_sha = hashlib.sha256(deploy_arc.read_bytes()).hexdigest()
print(json.dumps({
    'pass_': True,
    'build_seconds': build_seconds,
    'deploy_tar_bytes': deploy_arc.stat().st_size,
    'deploy_tar_sha256': arc_sha,
}))
'''

PREPARE_JUMP = r'''from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json, pathlib, shutil, subprocess, tarfile

root = pathlib.Path(J_ROOT)
sdk_dst = root / 'tilexr-sdk'
ssh_ports = J_SSH_PORTS
build_host = J_BUILD_HOST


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


def scp_from(host, src, dst):
    c = ['scp', '-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8']
    if host in ssh_ports:
        c += ['-P', str(ssh_ports[host])]
    c += ['root@{}:{}'.format(host, src), str(dst)]
    subprocess.run(c, check=True, capture_output=True, text=True, timeout=120)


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

sdk_tar = root / 'tilexr-sdk.tar.gz'
if sdk_dst.exists():
    shutil.rmtree(sdk_dst)
shutil.copytree(chosen_sdk, sdk_dst)
with tarfile.open(sdk_tar, 'w:gz') as tf:
    tf.add(sdk_dst, arcname='tilexr-sdk')

# 2. Discover/ensure CANN container on all 16 hosts
def ensure_one(host):
    p = subprocess.run(ssh_cmd(host, tty=True) + ['python3 -B -'], input=J_ENSURE_CTR, capture_output=True, text=True, timeout=60)
    if p.returncode != 0:
        return host, {'ok': False, 'error': (p.stderr or p.stdout or '')[-300:]}
    return host, {'ok': True, **json.loads(p.stdout)}


with ThreadPoolExecutor(max_workers=16) as pool:
    ctr_map = dict(pool.map(ensure_one, J_HOSTS))

assert ctr_map[build_host]['ok'], 'Build host container not ready: ' + str(ctr_map[build_host])
b_ctr = ctr_map[build_host]['ctr']
b_cann = ctr_map[build_host]['cann']

# 3. Upload source + TileXR SDK to build_host (.57) and build offline (CPU-only)
subprocess.run(ssh_cmd(build_host) + ['mkdir -p ' + str(root)], check=True, capture_output=True, text=True, timeout=20)
scp_to(build_host, root / 'full5-source.tar.gz', root / 'full5-source.tar.gz')
scp_to(build_host, sdk_tar, root / 'tilexr-sdk.tar.gz')
subprocess.run(ssh_cmd(build_host) + ['tar -xzf ' + str(root / 'tilexr-sdk.tar.gz') + ' -C ' + str(root)],
               check=True, capture_output=True, text=True, timeout=30)

bcode = (
    J_BUILD_ON_NODE
    .replace('B_ROOT', repr(str(root)))
    .replace('B_CTR', repr(b_ctr))
    .replace('B_CANN', repr(b_cann))
)
pb = subprocess.run(ssh_cmd(build_host, tty=True) + ['python3 -B -'], input=bcode, capture_output=True, text=True, timeout=620)
assert pb.returncode == 0, 'remote build on ' + build_host + ' failed: ' + (pb.stderr or pb.stdout or '')[-1500:]
build_res = json.loads(pb.stdout)
deploy_arc = root / 'full5-deploy.tar.gz'
scp_from(build_host, deploy_arc, deploy_arc)
arc_sha = build_res['deploy_tar_sha256']


# 4. Deploy and verify across all hosts with a ready CANN container
def deploy_one(host):
    cinfo = ctr_map[host]
    if not cinfo.get('ok'):
        return dict(host=host, pass_=False, error=cinfo.get('error', 'no ctr'))
    try:
        subprocess.run(ssh_cmd(host) + ['mkdir -p ' + str(root)], check=True, capture_output=True, text=True, timeout=20)
        chk = subprocess.run(ssh_cmd(host) + ['sha256sum ' + str(deploy_arc) + ' 2>/dev/null || true'], capture_output=True, text=True, timeout=20)
        if arc_sha not in (chk.stdout or ''):
            scp_to(host, deploy_arc, deploy_arc)
        code = (
            J_DEPLOY_HOST
            .replace('H_CTR', repr(cinfo['ctr']))
            .replace('H_CANN', repr(cinfo['cann']))
            .replace('H_ARC_SHA', repr(arc_sha))
        )
        pd = subprocess.run(ssh_cmd(host, tty=True) + ['python3 -B -'], input=code, capture_output=True, text=True, timeout=60)
        assert pd.returncode == 0, (pd.stderr or pd.stdout or '')[-500:]
        return dict(host=host, **json.loads(pd.stdout))
    except Exception as exc:
        return dict(host=host, pass_=False, error=str(exc)[-500:])


with ThreadPoolExecutor(max_workers=16) as pool:
    nodes = list(pool.map(deploy_one, J_HOSTS))

host_env = {n['host']: {'ctr': n['container'], 'cann': n['cann']} for n in nodes if n.get('pass_')}
valid = sorted(host_env.keys())
failed = [dict(host=n['host'], error=n.get('error', '')) for n in nodes if not n.get('pass_')]
state = dict(
    stage='full5_99f2e41_aiv_fix_offline_ready',
    patched_aiv_sub_block_id=True,
    pass_=(len(valid) >= 8),
    all_16_ready=(len(valid) == 16),
    commit=J_COMMIT,
    build_host=build_host,
    build_ctr=b_ctr,
    build_cann=b_cann,
    chosen_tilexr_sdk=chosen_sdk,
    build_seconds=build_res['build_seconds'],
    deploy_tar_bytes=build_res['deploy_tar_bytes'],
    deploy_tar_sha256=arc_sha,
    valid_host_count=len(valid),
    valid_hosts=valid,
    host_env=host_env,
    failed_hosts=failed,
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
        ENSURE_HOST_CTR
        .replace('C_NAME', repr(CTR_NAME))
        .replace('C_IMAGE', repr(UNIFIED_IMAGE))
    )
    deploy_host = DEPLOY_HOST.replace('H_ROOT', repr(ROOT))
    src = (
        PREPARE_JUMP
        .replace('J_ROOT', repr(ROOT))
        .replace('J_COMMIT', repr(COMMIT))
        .replace('J_BUILD_HOST', repr(BUILD_HOST))
        .replace('J_ENSURE_CTR', repr(ensure_ctr))
        .replace('J_BUILD_ON_NODE', repr(BUILD_ON_NODE))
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
