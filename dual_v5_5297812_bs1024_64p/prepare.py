"""Offline fetch, build (on Jump-53/megamoe_hzy_p257), and 8-host Pod-C deploy & verify for 5297812 BS1024."""
import json
from pathlib import Path
import sys

import common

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
assert chk_img.returncode == 0, f'Image missing: {image}'
cmd = ['docker', 'run', '-d', '--name', name, '--net=host', '--ipc=host', '--privileged', '--entrypoint', '/usr/bin/sleep']
for dev in [f'/dev/davinci{i}' for i in range(8)] + ['/dev/davinci_manager', '/dev/devmm_svm', '/dev/hisi_hdc']:
    if os.path.exists(dev):
        cmd += ['--device', f'{dev}:{dev}']
for path in ['/dev/ummu', '/dev/uburma', '/etc/hixlep', '/lib/route.conf', '/etc/hccn.conf',
             '/etc/ascend_install.info', '/usr/local/Ascend/driver', '/usr/local/dcmi',
             '/usr/bin/urma_admin', '/usr/local/sbin/npu-smi', '/usr/local/bin/npu-smi', '/share']:
    if os.path.exists(path):
        cmd += ['-v', f'{path}:{path}']
cmd += [image, 'infinity']
r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
assert r.returncode == 0, (r.stderr or '')[-500:]
print(json.dumps({'status': 'created', 'id': r.stdout.strip()[:12]}))
'''

DEPLOY_HOST = r'''import base64, hashlib, inspect, json, os, pathlib, subprocess, tarfile

root = pathlib.Path(H_ROOT)
runtime = root / 'runtime'
container = H_CTR
cann = pathlib.Path(H_CANN)
rec = H_BUILD

p = subprocess.run(['docker', 'inspect', container], capture_output=True, text=True, timeout=12)
assert p.returncode == 0, f'docker inspect {container} failed'
item = json.loads(p.stdout)[0]
assert item['State']['Running'] and item['HostConfig']['NetworkMode'] == 'host'

root.mkdir(parents=True, exist_ok=True)
assert os.statvfs(root).f_bavail * os.statvfs(root).f_frsize > 4 * 1024 * 1024 * 1024
host_ino = os.stat('/dev/shm').st_ino
p_ino = subprocess.run(['docker', 'exec', container, 'python3', '-c', 'import os; print(os.stat("/dev/shm").st_ino)'],
                       capture_output=True, text=True, timeout=12)
assert p_ino.returncode == 0 and int(p_ino.stdout.strip()) == host_ino

runtime.mkdir(parents=True, exist_ok=True)
for name, info in H_RUNTIME_FILES.items():
    data = base64.b64decode(info['data'])
    assert hashlib.sha256(data).hexdigest() == info['sha256']
    target = runtime / name
    if not target.is_file() or hashlib.sha256(target.read_bytes()).hexdigest() != info['sha256']:
        target.write_bytes(data)

arc = root / 'dual_v5-prepared.tar.gz'
assert hashlib.sha256(arc.read_bytes()).hexdigest() == rec['archive_sha256']
ready_file = root / 'dual_v5/jit/prepared.json'
if not (ready_file.is_file() and json.loads(ready_file.read_text()).get('extension_sha256') == rec['native_sha256'] and len(json.loads(ready_file.read_text()).get('entries', [])) == 5):
    with tarfile.open(arc) as archive:
        for member in archive.getmembers():
            mp = pathlib.Path(member.name)
            assert not mp.is_absolute() and '..' not in mp.parts and mp.parts[0] == 'dual_v5'
            if member.issym():
                assert member.linkname.startswith(str(cann) + '/')
            assert not member.islnk()
        kwargs = {'filter': 'fully_trusted'} if 'filter' in inspect.signature(archive.extractall).parameters else {}
        archive.extractall(root, **kwargs)

p_v = subprocess.run(
    ['docker', 'exec', container, 'bash', '-c',
     f'. {cann}/set_env.sh >/dev/null 2>&1 && unset CCC_OVERRIDE_OPTIONS && exec python3 -B {runtime}/verify_server.py'],
    capture_output=True, text=True, timeout=150,
)
assert p_v.returncode == 0, 'Verify failed: ' + (p_v.stderr or '')[-1400:] + ' | ' + (p_v.stdout or '')[-300:]
res = json.loads(p_v.stdout)
assert res['pass_'] and res['npu_initialized'] is False
print(json.dumps(dict(**res, container=container, container_id=item['Id'][:12])))
'''

PREPARE_JUMP = r'''from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import base64, hashlib, json, pathlib, subprocess

root = pathlib.Path(J_ROOT)
bdir = root / 'build'
rdir = root / 'runtime'
bdir.mkdir(parents=True, exist_ok=True)
rdir.mkdir(parents=True, exist_ok=True)
assert (root / 'dual_v5-source.tar.gz').is_file(), 'Missing dual_v5-source.tar.gz'

for name, item in J_BUILD_FILES.items():
    data = base64.b64decode(item['data'])
    assert hashlib.sha256(data).hexdigest() == item['sha256']
    (bdir / name).write_bytes(data)

for name, item in J_RUNTIME_FILES.items():
    data = base64.b64decode(item['data'])
    assert hashlib.sha256(data).hexdigest() == item['sha256']
    (rdir / name).write_bytes(data)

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
    c += [str(src), f'root@{host}:{dst}']
    subprocess.run(c, check=True, capture_output=True, text=True, timeout=180)


# Step 1: Ensure megamoe_hzy_p257 is running on all 16 hosts
def ensure_ctr(host):
    p = subprocess.run(ssh_cmd(host, tty=True) + ['python3 -B -'], input=J_ENSURE_CTR, capture_output=True, text=True, timeout=60)
    if p.returncode != 0:
        return host, {'ok': False, 'error': (p.stderr or p.stdout or '')[-300:]}
    return host, {'ok': True, **json.loads(p.stdout)}


with ThreadPoolExecutor(max_workers=16) as pool:
    ctr_map = dict(pool.map(ensure_ctr, J_HOSTS))

# Step 2: Ensure local Jump-53 build container is running, then build host _C*.so + 5 offline kernels (pure CPU, zero NPU)
p_local_ctr = subprocess.run(['python3', '-B', '-'], input=J_ENSURE_CTR, capture_output=True, text=True, timeout=60)
assert p_local_ctr.returncode == 0, 'local build ctr failed: ' + (p_local_ctr.stderr or p_local_ctr.stdout or '')[-500:]
cmd = '. ' + J_CANN + '/set_env.sh >/dev/null 2>&1 && unset CCC_OVERRIDE_OPTIONS && exec python3 -B ' + str(bdir / 'build_server.py')
p_b = subprocess.run(['docker', 'exec', J_CTR, 'bash', '-c', cmd], capture_output=True, text=True, timeout=1200)
assert p_b.stdout.strip(), 'build failed rc=' + str(p_b.returncode) + ' stderr=' + (p_b.stderr or '')[-1400:]
build = json.loads(p_b.stdout)
assert build.get('pass_'), 'build failed: ' + json.dumps(build)[-1400:]


# Step 3: Deploy & verify across all 16 hosts
def one(host):
    try:
        subprocess.run(ssh_cmd(host) + [f'mkdir -p {root}'], check=True, capture_output=True, text=True, timeout=20)
        arc = root / 'dual_v5-prepared.tar.gz'
        chk = subprocess.run(ssh_cmd(host) + [f'sha256sum {arc} 2>/dev/null || true'], capture_output=True, text=True, timeout=25)
        if build['archive_sha256'] not in (chk.stdout or ''):
            scp_to(host, arc, arc)
        code = J_PER_HOST.replace('H_BUILD', repr(build))
        p = subprocess.run(ssh_cmd(host, tty=True) + ['python3 -B -'], input=code, capture_output=True, text=True, timeout=220)
        assert p.returncode == 0, (p.stderr or '')[-1400:] + ' | ' + (p.stdout or '')[-300:]
        return dict(host=host, **json.loads(p.stdout))
    except Exception as exc:
        return dict(host=host, pass_=False, error_type=type(exc).__name__, error=str(exc)[-1400:])


with ThreadPoolExecutor(max_workers=16) as pool:
    nodes = list(pool.map(one, J_HOSTS))

valid = {n['host'] for n in nodes if n.get('pass_')}
prepared_groups = {name: hosts for name, hosts in J_GROUPS.items() if set(hosts) <= valid}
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
    stage='dual_v5_5297812_64p_bs1024_podc_offline_ready',
    pass_=bool(can_64p),
    podc_ready=(len(valid) == 8 and 'Pod-C' in prepared_pods),
    commit=J_COMMIT,
    world=64,
    bs=1024,
    build_seconds=build.get('seconds'),
    block_m=build.get('block_m'),
    progress_blocks=build.get('progress_blocks'),
    cache_entries=build.get('cache_entries'),
    compiled_new=build.get('compiled_new'),
    valid_host_count=len(valid),
    valid_hosts=sorted(valid),
    prepared_pods=prepared_pods,
    failed_hosts=[dict(host=n['host'], error=n.get('error', '')[:300]) for n in nodes if not n.get('pass_')],
    prepared_groups=prepared_groups,
    container=J_CTR,
    npu_initialized=False,
    observed_at_utc=datetime.now(timezone.utc).isoformat(),
)
(root / 'offline-state.json').write_text(json.dumps(state, indent=2))
summary = {k: state[k] for k in (
    'stage', 'pass_', 'podc_ready', 'commit', 'world', 'bs',
    'build_seconds', 'block_m', 'progress_blocks', 'cache_entries', 'compiled_new',
    'valid_host_count', 'prepared_pods', 'failed_hosts', 'container', 'npu_initialized',
)}
print(json.dumps(summary))
'''


def main():
    work = Path.cwd() / '.dual-v5-5297812-bs1024-work'
    src_arc = common.fetch_source_archive(common.COMMIT, work)
    common.upload_to_jump(src_arc, common.ROOT + '/dual_v5-source.tar.gz', timeout=180)
    bfiles = common.encoded(common.BUILD_FILES)
    rfiles = common.encoded(common.RUNTIME_FILES)
    ensure_ctr = (
        ENSURE_CTR_HOST
        .replace('C_NAME', repr(common.CTR_NAME))
        .replace('C_IMAGE', repr(common.UNIFIED_IMAGE))
    )
    per_host = (
        DEPLOY_HOST
        .replace('H_ROOT', repr(common.ROOT))
        .replace('H_CTR', repr(common.CTR_NAME))
        .replace('H_CANN', repr(common.CANN))
        .replace('H_RUNTIME_FILES', repr(rfiles))
    )
    src = (
        PREPARE_JUMP
        .replace('J_ROOT', repr(common.ROOT))
        .replace('J_CANN', repr(common.CANN))
        .replace('J_CTR', repr(common.CTR_NAME))
        .replace('J_BUILD_FILES', repr(bfiles))
        .replace('J_RUNTIME_FILES', repr(rfiles))
        .replace('J_ENSURE_CTR', repr(ensure_ctr))
        .replace('J_PER_HOST', repr(per_host))
        .replace('J_SSH_PORTS', repr(common.SSH_PORTS))
        .replace('J_HOSTS', repr(common.HOSTS))
        .replace('J_GROUPS', repr(common.GROUPS_32P))
        .replace('J_COMMIT', repr(common.COMMIT))
    )
    res = common.jump(src, 1500)
    if not res.get('pass_'):
        sys.stderr.write(json.dumps(res)[-2500:] + '\n')
        return 1
    print(json.dumps(res))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
