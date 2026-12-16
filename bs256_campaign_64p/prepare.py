"""Offline CPU-only build (on .61/deepep_test) and 12-host deploy/verify for 64P BS256 (m128_v0 + dual_v5)."""
import json
from pathlib import Path
import sys

import common

BUILD_JUMP = r'''import base64, fcntl, hashlib, json, pathlib, subprocess

root = pathlib.Path(J_ROOT)
root.mkdir(parents=True, exist_ok=True)
build_host = J_BUILD_HOST
src_tar = root / 'dual_v5-source.tar.gz'
assert src_tar.is_file(), f'Missing uploaded source archive: {src_tar}'

with open('/tmp/bs256-campaign-64p-build.lock', 'a') as lock:
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8',
                    'root@' + build_host, f'mkdir -p {root}/build'], check=True, capture_output=True, text=True, timeout=20)
    subprocess.run(['scp', '-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8',
                    str(src_tar), f'root@{build_host}:{src_tar}'], check=True, capture_output=True, text=True, timeout=120)

    bfiles = J_BUILD_FILES
    write_files = (
        'import base64, hashlib, pathlib\n'
        f'r = pathlib.Path({str(root / "build")!r}); r.mkdir(parents=True, exist_ok=True)\n'
        f'for name, item in {bfiles!r}.items():\n'
        '    data = base64.b64decode(item["data"])\n'
        '    assert hashlib.sha256(data).hexdigest() == item["sha256"]\n'
        '    (r / name).write_bytes(data)\n'
    )
    run_on_builder = (
        'import json, os, subprocess\n'
        'host_ino = os.stat("/dev/shm").st_ino\n'
        'p_ino = subprocess.run(["docker", "exec", "deepep_test", "python3", "-c", "import os; print(os.stat(\'/dev/shm\').st_ino)"], capture_output=True, text=True, timeout=15)\n'
        'assert p_ino.returncode == 0 and int(p_ino.stdout.strip()) == host_ino, "Builder /dev/shm not shared"\n'
        f'p_w = subprocess.run(["python3", "-B", "-"], input={write_files!r}, capture_output=True, text=True, timeout=30)\n'
        'assert p_w.returncode == 0, p_w.stderr[-800:]\n'
        f'cmd = ". /usr/local/Ascend/cann-9.3.0.P257/set_env.sh >/dev/null 2>&1 && unset CCC_OVERRIDE_OPTIONS && exec python3 -B {root}/build/build_server.py"\n'
        'p_b = subprocess.run(["docker", "exec", "deepep_test", "bash", "-c", cmd], capture_output=True, text=True, timeout=1800)\n'
        'assert p_b.stdout.strip(), f"rc={p_b.returncode} stderr={p_b.stderr[-1600:]}"\n'
        'print(p_b.stdout)\n'
    )
    p = subprocess.run(
        ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8',
         'root@' + build_host, 'python3 -B -'],
        input=run_on_builder, capture_output=True, text=True, timeout=1860,
    )
    assert p.returncode == 0, f'Builder failed: {(p.stderr or "")[-1800:]} | {(p.stdout or "")[-600:]}'
    build = json.loads(p.stdout)
    (root / 'build-state.json').write_text(json.dumps(build, indent=2))
    if build.get('pass_'):
        for rec in build['branches']:
            arc = root / f"{rec['branch']}-prepared.tar.gz"
            subprocess.run(['scp', '-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8',
                            f'root@{build_host}:{arc}', str(arc)], check=True, capture_output=True, text=True, timeout=120)
            assert hashlib.sha256(arc.read_bytes()).hexdigest() == rec['archive_sha256']
    print(json.dumps(build))
'''

DEPLOY_HOST = r'''import base64, hashlib, inspect, json, os, pathlib, subprocess, tarfile

root = pathlib.Path(H_ROOT)
runtime = root / 'runtime'
container = H_CONTAINER
pod_kind = H_POD_KIND
cann = pathlib.Path(H_CANN)
builds = H_BUILDS

p = subprocess.run(['docker', 'inspect', container], capture_output=True, text=True, timeout=12)
assert p.returncode == 0, f'Container missing: {container}'
item = json.loads(p.stdout)[0]
assert item['State']['Running'] and item['HostConfig']['NetworkMode'] == 'host', 'Container not running in host net'

root.mkdir(parents=True, exist_ok=True)
assert os.statvfs(root).f_bavail * os.statvfs(root).f_frsize > 4 * 1024 * 1024 * 1024, 'Insufficient /dev/shm space'
host_ino = os.stat('/dev/shm').st_ino
p_ino = subprocess.run(['docker', 'exec', container, 'python3', '-c', 'import os; print(os.stat("/dev/shm").st_ino)'],
                       capture_output=True, text=True, timeout=12)
assert p_ino.returncode == 0 and int(p_ino.stdout.strip()) == host_ino, 'Container /dev/shm not shared'

runtime.mkdir(parents=True, exist_ok=True)
for name, info in H_RUNTIME_FILES.items():
    data = base64.b64decode(info['data'])
    assert hashlib.sha256(data).hexdigest() == info['sha256']
    target = runtime / name
    if not target.is_file() or hashlib.sha256(target.read_bytes()).hexdigest() != info['sha256']:
        target.write_bytes(data)

for branch, rec in builds.items():
    arc = root / f'{branch}-prepared.tar.gz'
    assert hashlib.sha256(arc.read_bytes()).hexdigest() == rec['archive_sha256'], f'{branch} archive SHA mismatch'
    ready_file = root / branch / 'jit/prepared.json'
    if ready_file.is_file() and json.loads(ready_file.read_text()).get('extension_sha256') == rec['native_sha256']:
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

DEPLOY_JUMP = r'''from concurrent.futures import ThreadPoolExecutor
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

builds = D_BUILDS


def one(host):
    try:
        subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8',
                        'root@' + host, f'mkdir -p {root}'], check=True, capture_output=True, text=True, timeout=20)
        for branch, rec in builds.items():
            arc = root / f'{branch}-prepared.tar.gz'
            chk = subprocess.run(
                ['ssh', '-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8',
                 'root@' + host, f'sha256sum {arc} 2>/dev/null || true'],
                capture_output=True, text=True, timeout=25,
            )
            if rec['archive_sha256'] not in (chk.stdout or ''):
                subprocess.run(['scp', '-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8',
                                str(arc), f'root@{host}:{arc}'], check=True, capture_output=True, text=True, timeout=120)
        code = (
            D_PER_HOST
            .replace('H_CONTAINER', repr(D_CONTAINERS[host]))
            .replace('H_POD_KIND', repr(D_POD_KIND[host]))
        )
        p = subprocess.run(
            ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8',
             'root@' + host, 'python3 -B -'],
            input=code, capture_output=True, text=True, timeout=240,
        )
        assert p.returncode == 0, (p.stderr or '')[-1600:] + ' | ' + (p.stdout or '')[-300:]
        return dict(host=host, **json.loads(p.stdout))
    except Exception as exc:
        return dict(host=host, pass_=False, error_type=type(exc).__name__, error=str(exc)[-1600:])


with ThreadPoolExecutor(max_workers=12) as pool:
    nodes = list(pool.map(one, D_HOSTS))

valid = {n['host'] for n in nodes if n.get('pass_')}
prepared_groups = {name: hosts for name, hosts in D_GROUPS.items() if set(hosts) <= valid}
can_64p = (
    ('C32-57-58-59-60' in prepared_groups and 'C32-61-62-63-64' in prepared_groups)
    or ('B32' in prepared_groups and any(g.startswith('C32-') for g in prepared_groups))
)
state = dict(
    stage='bs256_campaign_64p_offline_ready',
    pass_=bool(can_64p),
    commits=D_COMMITS,
    world=64,
    bs=256,
    valid_hosts=sorted(valid),
    failed_hosts=[dict(host=n['host'], error=n.get('error', '')[:300]) for n in nodes if not n.get('pass_')],
    prepared_groups=prepared_groups,
    containers=D_CONTAINERS,
    pod_kind=D_POD_KIND,
    npu_initialized=False,
    runtime_jit_compilation=False,
    source_modified=False,
    observed_at_utc=datetime.now(timezone.utc).isoformat(),
    runtime_hashes={name: item['sha256'] for name, item in rfiles.items()},
)
(root / 'offline-state.json').write_text(json.dumps(state, indent=2))
summary = dict(
    stage=state['stage'],
    pass_=state['pass_'],
    commits=state['commits'],
    world=64,
    bs=256,
    valid_host_count=len(valid),
    valid_hosts=state['valid_hosts'],
    failed_hosts=state['failed_hosts'],
    prepared_group_count=len(prepared_groups),
    can_64p=can_64p,
    npu_initialized=False,
)
print(json.dumps(summary))
'''


def build_stage_source():
    bfiles = common.encoded(common.BUILD_FILES)
    return (
        BUILD_JUMP
        .replace('J_ROOT', repr(common.ROOT))
        .replace('J_BUILD_HOST', repr(common.BUILD_HOST))
        .replace('J_BUILD_FILES', repr(bfiles))
    )


def deploy_stage_source(build_result):
    rfiles = common.encoded(common.RUNTIME_FILES)
    builds = {r['branch']: r for r in build_result['branches']}
    per_host = (
        DEPLOY_HOST
        .replace('H_ROOT', repr(common.ROOT))
        .replace('H_CANN', repr(common.CANN))
        .replace('H_BUILDS', repr(builds))
        .replace('H_RUNTIME_FILES', repr(rfiles))
    )
    return (
        DEPLOY_JUMP
        .replace('D_ROOT', repr(common.ROOT))
        .replace('D_RUNTIME_FILES', repr(rfiles))
        .replace('D_BUILDS', repr(builds))
        .replace('D_PER_HOST', repr(per_host))
        .replace('D_CONTAINERS', repr(common.CONTAINERS))
        .replace('D_POD_KIND', repr(common.POD_KIND))
        .replace('D_HOSTS', repr(common.HOSTS))
        .replace('D_GROUPS', repr(common.GROUPS_32P))
        .replace('D_COMMITS', repr(common.COMMITS))
    )


def main():
    work = Path.cwd() / '.bs256-campaign-64p-work'
    src_arc = common.fetch_source_archive('dual_v5', common.COMMITS['dual_v5'], work)
    common.upload_to_jump(src_arc, common.ROOT + '/dual_v5-source.tar.gz', timeout=180)
    build_res = common.jump(build_stage_source(), 1900)
    if not build_res.get('pass_'):
        sys.stderr.write(json.dumps(build_res)[-2500:] + '\n')
        return 1
    deploy_res = common.jump(deploy_stage_source(build_res), 480)
    out = dict(build=dict(pass_=True, branches=[
        dict(branch=b['branch'], commit=b['commit'][:12], seconds=b['seconds'], cache_entries=b['cache_entries'])
        for b in build_res['branches']
    ]), deploy=deploy_res)
    if not deploy_res.get('pass_'):
        sys.stderr.write(json.dumps(out)[-2500:] + '\n')
        return 1
    print(json.dumps(out))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
