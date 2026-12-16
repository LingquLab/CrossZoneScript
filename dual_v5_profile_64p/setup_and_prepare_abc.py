"""Offline CPU-only setup & verification across ALL 16 hosts (Pod-A, Pod-B, Pod-C).

1. Loads dsv41-ascend:1202-r207-132313aa onto Pod-A .53/.54 via direct SSH pipe from .55/.56 if missing.
2. Starts dedicated idle container megamoe_hzy_p257 on Pod-A (.53-.56) and Pod-B (.65-.68) using the exact
   same image and mounts as Pod-C deepep_test, without touching any NPU or existing container.
3. Deploys already-built dual_v5 & m128_v0 5-entry tarballs + runtime files and runs CPU-only verify_server.py
   across all 16 hosts, writing updated offline-state.json for A32/B32/C32/C64.
"""
import json
import sys

import common

ENSURE_CONTAINER_HOST = r'''import json, os, subprocess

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
assert chk_img.returncode == 0, f'Image missing: {image}'

cmd = [
    'docker', 'run', '-d',
    '--name', name,
    '--net=host',
    '--ipc=host',
    '--privileged',
    '--entrypoint', '/usr/bin/sleep',
]
for dev in [f'/dev/davinci{i}' for i in range(8)] + ['/dev/davinci_manager', '/dev/devmm_svm', '/dev/hisi_hdc']:
    if os.path.exists(dev):
        cmd += ['--device', f'{dev}:{dev}']
for path in [
    '/dev/ummu', '/dev/uburma', '/etc/hixlep', '/lib/route.conf', '/etc/hccn.conf',
    '/etc/ascend_install.info', '/usr/local/Ascend/driver', '/usr/local/dcmi',
    '/usr/bin/urma_admin', '/usr/local/sbin/npu-smi', '/usr/local/bin/npu-smi', '/share',
]:
    if os.path.exists(path):
        cmd += ['-v', f'{path}:{path}']
cmd += [image, 'infinity']
r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
assert r.returncode == 0, f'docker run failed: {(r.stderr or "")[-600:]}'
print(json.dumps({'status': 'created', 'id': r.stdout.strip()[:12]}))
'''

DEPLOY_HOST = r'''import base64, hashlib, inspect, json, os, pathlib, subprocess, tarfile

root = pathlib.Path(H_ROOT)
runtime = root / 'runtime'
container = H_CONTAINER
pod_kind = H_POD_KIND
cann = pathlib.Path(H_CANN)
builds = H_BUILDS

p = subprocess.run(['docker', 'inspect', container], capture_output=True, text=True, timeout=12)
assert p.returncode == 0, f'docker inspect {container} failed'
item = json.loads(p.stdout)[0]
assert item['State']['Running'] and item['HostConfig']['NetworkMode'] == 'host', 'container not running or not host net'

root.mkdir(parents=True, exist_ok=True)
assert os.statvfs(root).f_bavail * os.statvfs(root).f_frsize > 4 * 1024 * 1024 * 1024, '/dev/shm low space'
host_ino = os.stat('/dev/shm').st_ino
p_ino = subprocess.run(['docker', 'exec', container, 'python3', '-c', 'import os; print(os.stat("/dev/shm").st_ino)'],
                       capture_output=True, text=True, timeout=12)
assert p_ino.returncode == 0 and int(p_ino.stdout.strip()) == host_ino, '/dev/shm not shared with container'

runtime.mkdir(parents=True, exist_ok=True)
for name, info in H_RUNTIME_FILES.items():
    data = base64.b64decode(info['data'])
    assert hashlib.sha256(data).hexdigest() == info['sha256']
    target = runtime / name
    if not target.is_file() or hashlib.sha256(target.read_bytes()).hexdigest() != info['sha256']:
        target.write_bytes(data)

for branch, rec in builds.items():
    arc = root / f'{branch}-prepared.tar.gz'
    assert hashlib.sha256(arc.read_bytes()).hexdigest() == rec['archive_sha256'], f'bad archive hash {branch}'
    ready_file = root / branch / 'jit/prepared.json'
    if ready_file.is_file() and json.loads(ready_file.read_text()).get('extension_sha256') == rec['native_sha256'] and len(json.loads(ready_file.read_text()).get('entries', [])) == 5:
        continue
    with tarfile.open(arc) as archive:
        for member in archive.getmembers():
            mp = pathlib.Path(member.name)
            assert not mp.is_absolute() and '..' not in mp.parts and mp.parts[0] == branch
            if member.issym():
                assert member.linkname.startswith(str(cann) + '/')
            assert not member.islnk()
        kwargs = {'filter': 'fully_trusted'} if 'filter' in inspect.signature(archive.extractall).parameters else {}
        archive.extractall(root, **kwargs)

p_v = subprocess.run(
    ['docker', 'exec', container, 'bash', '-c',
     f'. {cann}/set_env.sh >/dev/null 2>&1 && unset CCC_OVERRIDE_OPTIONS && exec python3 -B {runtime}/verify_server.py {pod_kind}'],
    capture_output=True, text=True, timeout=150,
)
assert p_v.returncode == 0, 'Verify failed: ' + (p_v.stderr or '')[-1400:] + ' | ' + (p_v.stdout or '')[-300:]
res = json.loads(p_v.stdout)
assert res['pass_'] and res['npu_initialized'] is False
print(json.dumps(dict(**res, container=container, container_id=item['Id'][:12])))
'''

SETUP_DEPLOY_JUMP = r'''from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import base64, hashlib, json, pathlib, subprocess

root = pathlib.Path(D_ROOT)
runtime = root / 'runtime'
runtime.mkdir(parents=True, exist_ok=True)
rfiles = D_RUNTIME_FILES
for name, item in rfiles.items():
    data = base64.b64decode(item['data'])
    assert hashlib.sha256(data).hexdigest() == item['sha256']
    (runtime / name).write_bytes(data)

build_state = json.loads((root / 'build-state.json').read_text())
assert build_state.get('pass_'), 'Existing build-state.json not passing'
builds = {r['branch']: r for r in build_state['branches']}
for branch, rec in builds.items():
    arc = root / f'{branch}-prepared.tar.gz'
    assert arc.is_file() and hashlib.sha256(arc.read_bytes()).hexdigest() == rec['archive_sha256'], f'Jump archive mismatch {branch}'

ssh_ports = D_SSH_PORTS
image = D_IMAGE


def ssh_cmd(host, tty=False):
    cmd = ['ssh']
    if tty:
        cmd.append('-T')
    cmd += ['-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8']
    if host in ssh_ports:
        cmd += ['-p', str(ssh_ports[host])]
    cmd.append('root@' + host)
    return cmd


def scp_to(host, src, dst):
    cmd = ['scp', '-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8']
    if host in ssh_ports:
        cmd += ['-P', str(ssh_ports[host])]
    cmd += [str(src), f'root@{host}:{dst}']
    subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=180)


# Step 1: Ensure unified image on Pod-A .53 and .54 by exporting once from .67 (54G free on /) via jump /dev/shm
need_img = []
for dst_host in ('7.248.102.53', '7.248.102.54'):
    chk = subprocess.run(ssh_cmd(dst_host) + [f'docker image inspect {image} >/dev/null 2>&1'],
                         capture_output=True, text=True, timeout=20)
    if chk.returncode != 0:
        need_img.append(dst_host)

img_results = []
if not need_img:
    img_results = [{'host': h, 'image': 'already_present'} for h in ('7.248.102.53', '7.248.102.54')]
else:
    tmp_tar = pathlib.Path('/dev/shm/dsv41-r207-sync.tar')
    try:
        save_cmd = (
            f'set -o pipefail; '
            f'ssh -o BatchMode=yes -o UpdateHostKeys=no -o ConnectTimeout=8 root@7.248.102.67 '
            f'"docker save {image}" > {tmp_tar}'
        )
        ps = subprocess.run(['bash', '-c', save_cmd], capture_output=True, text=True, timeout=600)
        if ps.returncode != 0:
            img_results = [{'host': h, 'image': 'save_failed', 'error': (ps.stderr or ps.stdout or '')[-500:]} for h in need_img]
        else:
            def load_one(dst_host):
                if dst_host == '7.248.102.53':
                    lcmd = f'docker load < {tmp_tar}'
                else:
                    dst_port = f'-p {ssh_ports[dst_host]}' if dst_host in ssh_ports else ''
                    lcmd = f'ssh -o BatchMode=yes -o UpdateHostKeys=no -o ConnectTimeout=8 {dst_port} root@{dst_host} "docker load" < {tmp_tar}'
                pl = subprocess.run(['bash', '-c', lcmd], capture_output=True, text=True, timeout=600)
                if pl.returncode != 0:
                    return {'host': dst_host, 'image': 'load_failed', 'error': (pl.stderr or pl.stdout or '')[-500:]}
                return {'host': dst_host, 'image': 'loaded', 'detail': (pl.stdout or '').strip()[-200:]}

            with ThreadPoolExecutor(max_workers=2) as pool:
                img_results = list(pool.map(load_one, need_img))
    finally:
        try:
            tmp_tar.unlink()
        except FileNotFoundError:
            pass

# Step 2: Ensure megamoe_hzy_p257 container running on Pod-A (.53-.56) and Pod-B (.65-.68)
def ensure_ctr(host):
    if D_POD_KIND[host] == 'C':
        return {'host': host, 'ctr': 'pod_c_existing'}
    code = D_ENSURE_CTR.replace('C_NAME', repr(D_CONTAINERS[host])).replace('C_IMAGE', repr(image))
    p = subprocess.run(ssh_cmd(host, tty=True) + ['python3 -B -'], input=code, capture_output=True, text=True, timeout=60)
    if p.returncode != 0:
        return {'host': host, 'ctr': 'failed', 'error': (p.stderr or p.stdout or '')[-400:]}
    return {'host': host, 'ctr': json.loads(p.stdout)}


with ThreadPoolExecutor(max_workers=8) as pool:
    ctr_results = list(pool.map(ensure_ctr, [h for h in D_HOSTS if D_POD_KIND[h] in ('A', 'B')]))

# Step 3: Deploy tarballs & runtime files and CPU-verify ALL 16 hosts
def one(host):
    try:
        subprocess.run(ssh_cmd(host) + [f'mkdir -p {root}'], check=True, capture_output=True, text=True, timeout=20)
        for branch, rec in builds.items():
            arc = root / f'{branch}-prepared.tar.gz'
            chk = subprocess.run(ssh_cmd(host) + [f'sha256sum {arc} 2>/dev/null || true'],
                                 capture_output=True, text=True, timeout=25)
            if rec['archive_sha256'] not in (chk.stdout or ''):
                scp_to(host, arc, arc)
        code = (
            D_PER_HOST
            .replace('H_CONTAINER', repr(D_CONTAINERS[host]))
            .replace('H_POD_KIND', repr(D_POD_KIND[host]))
            .replace('H_BUILDS', repr(builds))
        )
        p = subprocess.run(ssh_cmd(host, tty=True) + ['python3 -B -'], input=code, capture_output=True, text=True, timeout=240)
        assert p.returncode == 0, (p.stderr or '')[-1600:] + ' | ' + (p.stdout or '')[-300:]
        return dict(host=host, **json.loads(p.stdout))
    except Exception as exc:
        return dict(host=host, pass_=False, error_type=type(exc).__name__, error=str(exc)[-1600:])


with ThreadPoolExecutor(max_workers=16) as pool:
    nodes = list(pool.map(one, D_HOSTS))

valid = {n['host'] for n in nodes if n.get('pass_')}
prepared_groups = {name: hosts for name, hosts in D_GROUPS.items() if set(hosts) <= valid}
can_64p = (
    ('C32-57-58-59-60' in prepared_groups and 'C32-61-62-63-64' in prepared_groups)
    or ('A32' in prepared_groups and 'B32' in prepared_groups)
    or ('B32' in prepared_groups and any(g.startswith('C32-') for g in prepared_groups))
    or ('A32' in prepared_groups and any(g.startswith('C32-') for g in prepared_groups))
)
prepared_pods = [
    p for p, ok in [
        ('Pod-A', 'A32' in prepared_groups),
        ('Pod-B', 'B32' in prepared_groups),
        ('Pod-C', 'C32-57-58-59-60' in prepared_groups and 'C32-61-62-63-64' in prepared_groups),
    ] if ok
]
state = dict(
    stage='bs256_v5_vs_v0_profile64_offline_ready_abc',
    pass_=bool(can_64p),
    all_3_pods_ready=(len(valid) == 16 and len(prepared_pods) == 3),
    commits=D_COMMITS,
    world=64,
    bs=256,
    valid_hosts=sorted(valid),
    failed_hosts=[dict(host=n['host'], error=n.get('error', '')[:300]) for n in nodes if not n.get('pass_')],
    prepared_pods=prepared_pods,
    prepared_groups=prepared_groups,
    containers=D_CONTAINERS,
    pod_kind=D_POD_KIND,
    npu_initialized=False,
    runtime_jit_compilation=False,
    source_modified=False,
    observed_at_utc=datetime.now(timezone.utc).isoformat(),
    runtime_hashes={name: item['sha256'] for name, item in rfiles.items()},
    image_sync=img_results,
    container_setup=ctr_results,
)
(root / 'offline-state.json').write_text(json.dumps(state, indent=2))
summary = dict(
    stage=state['stage'],
    pass_=state['pass_'],
    all_3_pods_ready=state['all_3_pods_ready'],
    prepared_pods=prepared_pods,
    valid_host_count=len(valid),
    failed_hosts=state['failed_hosts'],
    image_sync=img_results,
    container_setup=ctr_results,
    can_64p=can_64p,
    npu_initialized=False,
)
print(json.dumps(summary))
'''


def main():
    rfiles = common.encoded(common.RUNTIME_FILES)
    per_host = (
        DEPLOY_HOST
        .replace('H_ROOT', repr(common.ROOT))
        .replace('H_CANN', repr(common.CANN))
        .replace('H_RUNTIME_FILES', repr(rfiles))
    )
    source = (
        SETUP_DEPLOY_JUMP
        .replace('D_ROOT', repr(common.ROOT))
        .replace('D_RUNTIME_FILES', repr(rfiles))
        .replace('D_PER_HOST', repr(per_host))
        .replace('D_ENSURE_CTR', repr(ENSURE_CONTAINER_HOST))
        .replace('D_CONTAINERS', repr(common.CONTAINERS))
        .replace('D_POD_KIND', repr(common.POD_KIND))
        .replace('D_HOSTS', repr(common.HOSTS))
        .replace('D_SSH_PORTS', repr(common.SSH_PORTS))
        .replace('D_GROUPS', repr(common.GROUPS_32P))
        .replace('D_COMMITS', repr(common.COMMITS))
        .replace('D_IMAGE', repr(common.UNIFIED_IMAGE))
    )
    res = common.jump(source, 1100)
    if not res.get('all_3_pods_ready'):
        sys.stderr.write(json.dumps(res)[-2500:] + '\n')
        return 1
    print(json.dumps(res))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
