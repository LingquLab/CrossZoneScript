"""Offline CPU-only deploy & verify across all 12 verified P257 hosts (Pod-B + Pod-C)."""
import json

import common

PREPARE_HOST = r'''import base64, hashlib, inspect, json, os, pathlib, shutil, subprocess, tarfile

root = pathlib.Path(ROOT_VALUE)
runtime = root / 'runtime'
container = HOST_CONTAINER_PLACEHOLDER
pod_kind = HOST_POD_KIND_PLACEHOLDER
archive_path = root / 'm128-prepared.tar.gz'
cann = pathlib.Path(CANN_VALUE)

p = subprocess.run(['docker', 'inspect', container], capture_output=True, text=True, timeout=12)
assert p.returncode == 0, f'Container missing: {container}'
item = json.loads(p.stdout)[0]
assert item['State']['Running'] and item['HostConfig']['NetworkMode'] == 'host', 'Container not running in host net'

root.mkdir(parents=True, exist_ok=True)
assert os.statvfs(root).f_bavail * os.statvfs(root).f_frsize > 2 * 1024 * 1024 * 1024, 'Insufficient /dev/shm space'
assert hashlib.sha256(archive_path.read_bytes()).hexdigest() == ARCHIVE_SHA_VALUE, 'Archive SHA mismatch'

# Check whether container shares /dev/shm with host
host_ino = os.stat('/dev/shm').st_ino
p_ino = subprocess.run(['docker', 'exec', container, 'python3', '-c', 'import os; print(os.stat("/dev/shm").st_ino)'],
                       capture_output=True, text=True, timeout=12)
assert p_ino.returncode == 0 and int(p_ino.stdout.strip()) == host_ino, 'Container /dev/shm is not shared with host'

runtime.mkdir(parents=True, exist_ok=True)
for name, info in FILES_VALUE.items():
    data = base64.b64decode(info['data'])
    assert hashlib.sha256(data).hexdigest() == info['sha256']
    target = runtime / name
    if not target.is_file() or hashlib.sha256(target.read_bytes()).hexdigest() != info['sha256']:
        target.write_bytes(data)

task = root / 'm128'
if not (task / 'jit' / 'prepared.json').is_file():
    with tarfile.open(archive_path) as archive:
        for member in archive.getmembers():
            mp = pathlib.Path(member.name)
            assert not mp.is_absolute() and '..' not in mp.parts and mp.parts[0] == 'm128'
            if member.issym():
                assert member.linkname.startswith(str(cann) + '/')
            assert not member.islnk()
        kwargs = {'filter': 'fully_trusted'} if 'filter' in inspect.signature(archive.extractall).parameters else {}
        archive.extractall(root, **kwargs)

# Rewrite snapshot / include paths in meta.json & prepared.json to new ROOT and rebuild runtime-cann guard
snapshot = task / 'snapshot'
jit = task / 'jit'
ready = json.loads((jit / 'prepared.json').read_text())
for row in ready['entries']:
    meta_path = jit / 'cache' / row['entry'] / 'meta.json'
    meta = json.loads(meta_path.read_text())
    meta['config']['python_library_root'] = str(snapshot / 'deep_gemm')
    meta['config']['include_dirs'] = [str(snapshot / 'deep_gemm' / 'include')]
    meta_path.write_text(json.dumps(meta, indent=2))
ready['snapshot'] = str(snapshot)
ready['runtime_cann'] = str(jit / 'runtime-cann')
(jit / 'prepared.json').write_text(json.dumps(ready, indent=2))

# Ensure runtime-cann guard exists and points to CANN
guard_cmd = (
    'import pathlib, sys; sys.path.insert(0, ' + repr(str(runtime)) + '); '
    'import cache_tools; cache_tools.make_guard(pathlib.Path(' + repr(str(cann)) + '), pathlib.Path(' + repr(str(jit)) + '))'
)
p_g = subprocess.run(['docker', 'exec', container, 'python3', '-B', '-c', guard_cmd],
                     capture_output=True, text=True, timeout=20)
assert p_g.returncode == 0, 'make_guard failed: ' + (p_g.stderr or '')[-500:]

# Run full CPU-only verifier inside container
p_v = subprocess.run(
    ['docker', 'exec', container, 'bash', '-c',
     f'. {cann}/set_env.sh >/dev/null 2>&1 && exec python3 -B {runtime}/verify_server.py {pod_kind}'],
    capture_output=True, text=True, timeout=120,
)
assert p_v.returncode == 0, 'Verifier failed: ' + (p_v.stderr or '')[-1500:] + ' | ' + (p_v.stdout or '')[-300:]
res = json.loads(p_v.stdout)
assert res['pass_'] and res['npu_initialized'] is False
print(json.dumps(dict(**res, container=container, container_id=item['Id'][:12])))
'''


def build_jump_source():
    files = common.encoded_files()
    per_host = (
        PREPARE_HOST
        .replace('ROOT_VALUE', repr(common.ROOT))
        .replace('CANN_VALUE', repr(common.CANN))
        .replace('FILES_VALUE', repr(files))
    )
    return r'''from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import base64, fcntl, hashlib, json, pathlib, subprocess

root = pathlib.Path(ROOT_VALUE)
runtime = root / 'runtime'
src_archive = pathlib.Path(SOURCE_ARCHIVE_VALUE)
assert src_archive.is_file(), f'Missing source archive on jump host: {src_archive}'
archive_sha = hashlib.sha256(src_archive.read_bytes()).hexdigest()

root.mkdir(parents=True, exist_ok=True)
assert not (root / 'once.json').exists(), 'Run already accepted in this ROOT; use a new ROOT'

with open('/tmp/m128-409f609-32p-bs256-prepare.lock', 'a') as lock:
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    runtime.mkdir(parents=True, exist_ok=True)
    files = FILES_VALUE
    for name, item in files.items():
        data = base64.b64decode(item['data'])
        assert hashlib.sha256(data).hexdigest() == item['sha256']
        (runtime / name).write_bytes(data)

    def one(host):
        try:
            subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8',
                            'root@' + host, 'mkdir -p ' + str(root)],
                           check=True, capture_output=True, text=True, timeout=20)
            # Check if archive already present with matching SHA
            chk = subprocess.run(
                ['ssh', '-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8',
                 'root@' + host, f'sha256sum {root}/m128-prepared.tar.gz 2>/dev/null || true'],
                capture_output=True, text=True, timeout=25,
            )
            if archive_sha not in (chk.stdout or ''):
                subprocess.run(['scp', '-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8',
                                str(src_archive), f'root@{host}:{root}/m128-prepared.tar.gz'],
                               check=True, capture_output=True, text=True, timeout=120)
            code = (
                PER_HOST_VALUE
                .replace('HOST_CONTAINER_PLACEHOLDER', repr(CONTAINERS_VALUE[host]))
                .replace('HOST_POD_KIND_PLACEHOLDER', repr(POD_KIND_VALUE[host]))
                .replace('ARCHIVE_SHA_VALUE', repr(archive_sha))
            )
            p = subprocess.run(
                ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8',
                 'root@' + host, 'python3 -B -'],
                input=code, capture_output=True, text=True, timeout=210,
            )
            assert p.returncode == 0, (p.stderr or '')[-1800:] + ' | ' + (p.stdout or '')[-400:]
            return dict(host=host, **json.loads(p.stdout))
        except Exception as exc:
            return dict(host=host, pass_=False, error_type=type(exc).__name__, error=str(exc)[-1800:])

    with ThreadPoolExecutor(max_workers=12) as pool:
        nodes = list(pool.map(one, HOSTS_VALUE))

    valid = {n['host'] for n in nodes if n.get('pass_')}
    prepared_groups = {name: hosts for name, hosts in GROUPS_VALUE.items() if set(hosts) <= valid}
    state = dict(
        stage='m128_32p_bs256_offline_ready',
        pass_=bool(prepared_groups),
        commit=COMMIT_VALUE,
        world=32,
        bs=256,
        archive_sha256=archive_sha,
        valid_hosts=sorted(valid),
        failed_hosts=[dict(host=n['host'], error=n.get('error', '')[:300]) for n in nodes if not n.get('pass_')],
        prepared_groups=prepared_groups,
        containers=CONTAINERS_VALUE,
        pod_kind=POD_KIND_VALUE,
        npu_initialized=False,
        runtime_jit_compilation=False,
        source_modified=False,
        observed_at_utc=datetime.now(timezone.utc).isoformat(),
        runtime_hashes={name: item['sha256'] for name, item in files.items()},
    )
    (root / 'offline-state.json').write_text(json.dumps(state, indent=2))
    # Print compact summary
    summary = dict(
        stage=state['stage'],
        pass_=state['pass_'],
        commit=state['commit'],
        world=state['world'],
        bs=state['bs'],
        valid_host_count=len(valid),
        valid_hosts=state['valid_hosts'],
        failed_hosts=state['failed_hosts'],
        prepared_group_count=len(prepared_groups),
        sample_groups=list(prepared_groups.keys())[:5],
        npu_initialized=False,
    )
    print(json.dumps(summary))
'''.replace('ROOT_VALUE', repr(common.ROOT)).replace('SOURCE_ARCHIVE_VALUE', repr(common.SOURCE_ARCHIVE)).replace(
        'FILES_VALUE', repr(files)).replace('PER_HOST_VALUE', repr(per_host)).replace(
        'CONTAINERS_VALUE', repr(common.CONTAINERS)).replace('POD_KIND_VALUE', repr(common.POD_KIND)).replace(
        'HOSTS_VALUE', repr(common.HOSTS)).replace('GROUPS_VALUE', repr(common.GROUPS)).replace(
        'COMMIT_VALUE', repr(common.COMMIT))


if __name__ == '__main__':
    result = common.jump(build_jump_source(), 300)
    print(json.dumps(result))
    raise SystemExit(0 if result['pass_'] else 1)
