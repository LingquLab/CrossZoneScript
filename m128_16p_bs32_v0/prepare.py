"""Offline CPU-only build (on Jump-53/megamoe_hzy_p257) and 8-host Pod-A/B deploy & verify for 16P BS32 E96 V0."""
import json
import sys

import common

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

arc = root / 'm128_v0-prepared.tar.gz'
assert hashlib.sha256(arc.read_bytes()).hexdigest() == rec['archive_sha256']
ready_file = root / 'm128_v0/jit/prepared.json'
if not (ready_file.is_file() and json.loads(ready_file.read_text()).get('extension_sha256') == rec['native_sha256'] and len(json.loads(ready_file.read_text()).get('entries', [])) == 5):
    with tarfile.open(arc) as archive:
        for member in archive.getmembers():
            mp = pathlib.Path(member.name)
            assert not mp.is_absolute() and '..' not in mp.parts and mp.parts[0] == 'm128_v0'
            if member.issym():
                assert member.linkname.startswith(str(cann) + '/')
            assert not member.islnk()
        kwargs = {'filter': 'fully_trusted'} if 'filter' in inspect.signature(archive.extractall).parameters else {}
        archive.extractall(root, **kwargs)

p_v = subprocess.run(
    ['docker', 'exec', container, 'bash', '-c',
     f'. {cann}/set_env.sh >/dev/null 2>&1 && unset CCC_OVERRIDE_OPTIONS && exec python3 -B {runtime}/verify_server.py'],
    capture_output=True, text=True, timeout=120,
)
assert p_v.returncode == 0, 'Verify failed: ' + (p_v.stderr or '')[-1400:] + ' | ' + (p_v.stdout or '')[-300:]
res = json.loads(p_v.stdout)
assert res['pass_'] and res['npu_initialized'] is False
print(json.dumps(dict(**res, container=container, container_id=item['Id'][:12])))
'''

PREPARE_JUMP = r'''from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import base64, hashlib, json, os, pathlib, signal, subprocess

# Cleanly stop any lingering jump-host r7 wait loop from cancelled task
ps = subprocess.run(['ps', '-eo', 'pid=,args='], capture_output=True, text=True, timeout=10)
me = os.getpid()
for line in (ps.stdout or '').splitlines():
    parts = line.strip().split(None, 1)
    if len(parts) == 2 and parts[0].isdigit():
        pid = int(parts[0])
        if pid != me and 'bs256-v5-vs-v0-profile64-fast-r7' in parts[1]:
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass

root = pathlib.Path(J_ROOT)
bdir = root / 'build'
rdir = root / 'runtime'
bdir.mkdir(parents=True, exist_ok=True)
rdir.mkdir(parents=True, exist_ok=True)

for name, item in J_BUILD_FILES.items():
    data = base64.b64decode(item['data'])
    assert hashlib.sha256(data).hexdigest() == item['sha256']
    (bdir / name).write_bytes(data)

for name, item in J_RUNTIME_FILES.items():
    data = base64.b64decode(item['data'])
    assert hashlib.sha256(data).hexdigest() == item['sha256']
    (rdir / name).write_bytes(data)

# Build locally on Jump-53 inside megamoe_hzy_p257 (pure CPU, zero NPU)
cmd = '. ' + J_CANN + '/set_env.sh >/dev/null 2>&1 && unset CCC_OVERRIDE_OPTIONS && exec python3 -B ' + str(bdir / 'build_server.py')
p_b = subprocess.run(['docker', 'exec', J_CTR, 'bash', '-c', cmd], capture_output=True, text=True, timeout=600)
assert p_b.stdout.strip(), f'build failed rc={p_b.returncode} stderr={(p_b.stderr or "")[-1400:]}'
build = json.loads(p_b.stdout)
assert build.get('pass_'), f'build failed: {json.dumps(build)[-1400:]}'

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


def one(host):
    try:
        subprocess.run(ssh_cmd(host) + [f'mkdir -p {root}'], check=True, capture_output=True, text=True, timeout=20)
        arc = root / 'm128_v0-prepared.tar.gz'
        chk = subprocess.run(ssh_cmd(host) + [f'sha256sum {arc} 2>/dev/null || true'], capture_output=True, text=True, timeout=25)
        if build['archive_sha256'] not in (chk.stdout or ''):
            scp_to(host, arc, arc)
        code = J_PER_HOST.replace('H_BUILD', repr(build))
        p = subprocess.run(ssh_cmd(host, tty=True) + ['python3 -B -'], input=code, capture_output=True, text=True, timeout=200)
        assert p.returncode == 0, (p.stderr or '')[-1400:] + ' | ' + (p.stdout or '')[-300:]
        return dict(host=host, **json.loads(p.stdout))
    except Exception as exc:
        return dict(host=host, pass_=False, error_type=type(exc).__name__, error=str(exc)[-1400:])


with ThreadPoolExecutor(max_workers=8) as pool:
    nodes = list(pool.map(one, J_HOSTS))

valid = sorted(n['host'] for n in nodes if n.get('pass_'))
failed = [dict(host=n['host'], error=n.get('error', '')[:300]) for n in nodes if not n.get('pass_')]
b_valid = [h for h in J_B_HOSTS if h in valid]
a_valid = [h for h in J_A_HOSTS if h in valid]
can_16p = (len(b_valid) >= 2 or len(a_valid) >= 2)
state = dict(
    stage='m128_16p_bs32_e96_v0_offline_ready',
    pass_=bool(can_16p),
    commit=J_COMMIT,
    world=16,
    num_experts=96,
    bs=32,
    topk=6,
    interleave_nz=build.get('interleave_nz'),
    block_m=build.get('block_m'),
    build_seconds=build.get('seconds'),
    compiled_new=build.get('compiled_new'),
    cache_entries=build.get('cache_entries'),
    valid_hosts=valid,
    valid_b=b_valid,
    valid_a=a_valid,
    failed_hosts=failed,
    container=J_CTR,
    npu_initialized=False,
    observed_at_utc=datetime.now(timezone.utc).isoformat(),
)
(root / 'offline-state.json').write_text(json.dumps(state, indent=2))
print(json.dumps(state))
'''


def main():
    bfiles = common.encoded(common.BUILD_FILES)
    rfiles = common.encoded(common.RUNTIME_FILES)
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
        .replace('J_PER_HOST', repr(per_host))
        .replace('J_SSH_PORTS', repr(common.SSH_PORTS))
        .replace('J_HOSTS', repr(common.HOSTS))
        .replace('J_B_HOSTS', repr(common.B_HOSTS))
        .replace('J_A_HOSTS', repr(common.A_HOSTS))
        .replace('J_COMMIT', repr(common.COMMIT))
    )
    res = common.jump(src, 900)
    if not res.get('pass_'):
        sys.stderr.write(json.dumps(res)[-2500:] + '\n')
        return 1
    print(json.dumps(res))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
