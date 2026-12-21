"""Run TileXR codex/SilentEmotion-sim 32P single-rank batch profiling on 8 precompiled .o files."""
import hashlib
import inspect
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tarfile

REPO_URL = 'https://github.com/LingquLab/TileXR.git'
COMMIT = '7988b1173678c77d264714893ab9f25e9bca866b'
ROOT = '/dev/shm/silentemotion-sim-20261221'
CTR_NAME = 'megamoe_hzy_p257'
CANN_HOME = '/usr/local/Ascend/cann-9.3.0.P257'

GREEN_OBJ_DIR = Path(r'D:\5_项目路径\仿真标定server 去重\算子.o文件')
GREEN_RES_DIR = Path(r'D:\5_项目路径\仿真标定server 去重\result')


def ssh_exe():
    p = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'System32/OpenSSH/ssh.exe'
    return str(p) if p.is_file() else (shutil.which('ssh') or 'ssh')


def scp_exe():
    p = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'System32/OpenSSH/scp.exe'
    return str(p) if p.is_file() else (shutil.which('scp') or 'scp')


def run_local(argv, timeout=240, **kwargs):
    env = dict(os.environ, GIT_TERMINAL_PROMPT='0')
    p = subprocess.run(argv, capture_output=True, timeout=timeout, env=env, **kwargs)
    if p.returncode != 0:
        err = p.stderr.decode('utf-8', 'replace') if isinstance(p.stderr, bytes) else (p.stderr or '')
        raise RuntimeError(f'{argv[0]} failed (rc={p.returncode}): {err[-1200:]}')
    return p.stdout


def build_local_archives(work):
    work.mkdir(parents=True, exist_ok=True)
    # 1. Fetch TileXR commit and archive required runner subset
    repo = work / 'tilexr-repo'
    if not (repo / '.git').is_dir():
        run_local(['git', 'init', '-q', str(repo)], timeout=30)
    run_local(
        ['git', '-C', str(repo), 'fetch', '--depth=1', '--no-tags', REPO_URL,
         f'{COMMIT}:refs/candidates/sim-{COMMIT}'],
        timeout=240,
    )
    repo_arc = work / f'tilexr-sim-{COMMIT[:12]}.tar.gz'
    run_local(
        ['git', '-C', str(repo), 'archive', '--format=tar.gz', '-o', str(repo_arc), COMMIT,
         'run-single-rank.sh', 'src/include', 'src/ep/common', 'tests/ep', 'tools/ep'],
        timeout=120,
    )

    # 2. Pack the 8 precompiled .o files from Green PC
    assert GREEN_OBJ_DIR.is_dir(), f'Object dir missing: {GREEN_OBJ_DIR}'
    objs = sorted(p for p in GREEN_OBJ_DIR.iterdir() if p.is_file() and p.suffix == '.o')
    assert len(objs) == 8, f'Expected 8 .o files, found {len(objs)}'
    obj_arc = work / 'objects-8.tar.gz'
    with tarfile.open(obj_arc, 'w:gz') as tf:
        for p in objs:
            tf.add(p, arcname=p.name)
    obj_meta = [{'name': p.name, 'bytes': p.stat().st_size, 'sha256': hashlib.sha256(p.read_bytes()).hexdigest()} for p in objs]
    return repo_arc, obj_arc, obj_meta


def upload_to_jump(local_path, remote_path, timeout=240):
    data = Path(local_path).read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    # Skip upload if remote file already matches exact sha256
    chk_code = (
        'import hashlib, pathlib; p = pathlib.Path(' + repr(remote_path) + '); '
        'print("MATCH" if (p.is_file() and hashlib.sha256(p.read_bytes()).hexdigest() == ' + repr(digest) + ') else "MISS")'
    )
    chk = run_local(
        [
            ssh_exe(), '-T',
            '-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8',
            '-p', '8120', 'root@7.221.134.132', 'python3 -B -c ' + shlex.quote(chk_code),
        ],
        timeout=30,
    ).decode('utf-8', 'replace').strip()
    if chk == 'MATCH':
        return {'sha256': digest, 'bytes': len(data), 'reused': True}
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


WORKER_SCRIPT = r'''import hashlib, inspect, json, os, pathlib, shlex, shutil, subprocess, tarfile, time

root = pathlib.Path(W_ROOT)
ctr = W_CTR
cann = W_CANN
dev_id = W_DEV
src_dir = root / 'repo'
obj_dir = root / 'objects'
res_dir = root / 'result'
plog_dir = root / 'plog'

for d in (src_dir, obj_dir, res_dir, plog_dir):
    if d.exists():
        shutil.rmtree(d)
src_dir.mkdir(parents=True, exist_ok=True)
obj_dir.mkdir(parents=True, exist_ok=True)
plog_dir.mkdir(parents=True, exist_ok=True)

with tarfile.open(root / 'repo-subset.tar.gz') as tf:
    kw = {'filter': 'data'} if 'filter' in inspect.signature(tf.extractall).parameters else {}
    tf.extractall(src_dir, **kw)
with tarfile.open(root / 'objects-8.tar.gz') as tf:
    kw = {'filter': 'data'} if 'filter' in inspect.signature(tf.extractall).parameters else {}
    tf.extractall(obj_dir, **kw)

# Normalize line endings on shell & python scripts
for fp in [src_dir / 'run-single-rank.sh'] + list((src_dir / 'tools/ep').rglob('*.py')):
    if fp.is_file():
        fp.write_bytes(fp.read_bytes().replace(b'\r\n', b'\n'))

# Pick best CANN + msprof inside container
probe_cmd = (
    '. ' + cann + '/set_env.sh >/dev/null 2>&1; '
    'MSPROF=$(command -v msprof || true); '
    'if [ -z "$MSPROF" ]; then '
    '  for c in ' + cann + '/tools/profiler/bin/msprof /usr/local/Ascend/ascend-toolkit/latest/bin/msprof; do '
    '    if [ -x "$c" ]; then MSPROF="$c"; break; fi; '
    '  done; '
    'fi; '
    'PYVER=$(python3 -c "import sys; print(sys.version_info[:2])"); '
    'echo "MSPROF=$MSPROF"; echo "PYVER=$PYVER"; echo "ASCEND_HOME_PATH=${ASCEND_HOME_PATH:-}"'
)
pr = subprocess.run(['docker', 'exec', ctr, 'bash', '-c', probe_cmd], capture_output=True, text=True, timeout=20)
assert pr.returncode == 0, 'probe failed: ' + (pr.stderr or pr.stdout)
msprof_bin = ''
for ln in pr.stdout.splitlines():
    if ln.startswith('MSPROF='):
        msprof_bin = ln.split('=', 1)[1].strip()
assert msprof_bin, 'msprof not found inside ' + ctr + ': ' + pr.stdout

# Run collect (32P, 8 objects x BS 16/64/128/256, loops=100, PipeUtilization)
t0 = time.monotonic()
collect_cmd = (
    'set -euo pipefail; '
    '. ' + cann + '/set_env.sh >/dev/null 2>&1; '
    'export LINGQULAB_TAG=lingquLab; '
    'export ASCEND_PROCESS_LOG_PATH=' + str(plog_dir) + '; '
    'cd ' + str(src_dir) + '; '
    'bash run-single-rank.sh collect ' + str(obj_dir) + ' ' + str(res_dir) + ' '
    '--device ' + str(dev_id) + ' --loops 100 --timeout 300 --msprof ' + shlex.quote(msprof_bin)
)
pc = subprocess.run(['docker', 'exec', ctr, 'bash', '-c', collect_cmd], capture_output=True, text=True, timeout=1800)
collect_sec = round(time.monotonic() - t0, 2)

# Run analyze (even if collect partially failed, capture whatever exists; if collect succeeded, analyze all 32 cases)
analyze_rc = -1
analyze_out = ''
if (res_dir / 'cases.json').is_file():
    analyze_cmd = (
        '. ' + cann + '/set_env.sh >/dev/null 2>&1; '
        'cd ' + str(src_dir) + '; '
        'bash run-single-rank.sh analyze ' + str(res_dir)
    )
    pa = subprocess.run(['docker', 'exec', ctr, 'bash', '-c', analyze_cmd], capture_output=True, text=True, timeout=300)
    analyze_rc = pa.returncode
    analyze_out = ((pa.stdout or '') + '\n' + (pa.stderr or '')).strip()[-1200:]

# Pack export archive: summary.csv/json, cases.json, build.log, plus per-case metadata, logs, and all mindstudio_profiler_output traces/CSVs
export_arc = root / 'result-export.tar.gz'
trace_count = 0
csv_count = 0
with tarfile.open(export_arc, 'w:gz') as tf:
    for top_name in ('summary.csv', 'summary.json', 'cases.json', 'build.log'):
        fp = res_dir / top_name
        if fp.is_file():
            tf.add(fp, arcname=top_name)
    for case_json in sorted(res_dir.glob('object-*/bs-*/case.json')):
        cdir = case_json.parent
        rel_case = cdir.relative_to(res_dir)
        for fn in ('case.json', 'collect.log', 'intput_info.log'):
            fp = cdir / fn
            if fp.is_file():
                tf.add(fp, arcname=str(rel_case / fn))
        prof_root = cdir / 'profile'
        if prof_root.is_dir():
            for out_dir in sorted(prof_root.rglob('mindstudio_profiler_output')):
                if not out_dir.is_dir():
                    continue
                for fp in sorted(out_dir.iterdir()):
                    if fp.is_file():
                        tf.add(fp, arcname=str(rel_case / 'profile_output' / fp.name))
                        if fp.suffix == '.json':
                            trace_count += 1
                        elif fp.suffix == '.csv':
                            csv_count += 1

exp_sha = hashlib.sha256(export_arc.read_bytes()).hexdigest()
exp_bytes = export_arc.stat().st_size

summary_rows = []
if (res_dir / 'summary.json').is_file():
    raw_rows = json.loads((res_dir / 'summary.json').read_text(encoding='utf-8'))
    for r in raw_rows:
        summary_rows.append({
            'object': pathlib.Path(r.get('object', '')).name,
            'bs': r.get('bs'),
            'status': r.get('status'),
            'min_us': round(r['minimum_us'], 3) if r.get('minimum_us') is not None else None,
            'avg_us': round(r['average_us'], 3) if r.get('average_us') is not None else None,
            'max_us': round(r['maximum_us'], 3) if r.get('maximum_us') is not None else None,
            'vec_us': round(r['aiv_vec_time(us)'], 3) if r.get('aiv_vec_time(us)') is not None else None,
            'vec_ratio': round(r['aiv_vec_ratio'], 4) if r.get('aiv_vec_ratio') is not None else None,
            'mte2_us': round(r['aiv_mte2_time(us)'], 3) if r.get('aiv_mte2_time(us)') is not None else None,
            'mte2_ratio': round(r['aiv_mte2_ratio'], 4) if r.get('aiv_mte2_ratio') is not None else None,
            'mte3_us': round(r['aiv_mte3_time(us)'], 3) if r.get('aiv_mte3_time(us)') is not None else None,
            'mte3_ratio': round(r['aiv_mte3_ratio'], 4) if r.get('aiv_mte3_ratio') is not None else None,
            'case_dir': r.get('case_dir'),
            'timing_error': r.get('timing_error'),
        })

# Clean plog to keep /dev/shm tidy
shutil.rmtree(plog_dir, ignore_errors=True)

res = {
    'collect_rc': pc.returncode,
    'collect_seconds': collect_sec,
    'collect_tail': ((pc.stdout or '') + '\n' + (pc.stderr or '')).strip()[-1200:],
    'analyze_rc': analyze_rc,
    'analyze_out': analyze_out,
    'msprof_bin': msprof_bin,
    'trace_json_count': trace_count,
    'summary_csv_count': csv_count,
    'export_tar_bytes': exp_bytes,
    'export_tar_sha256': exp_sha,
    'summary_rows': summary_rows,
}
if pc.returncode != 0:
    # Include build.log or first failing collect.log tail
    if (res_dir / 'build.log').is_file():
        res['build_log_tail'] = (res_dir / 'build.log').read_text(encoding='utf-8', errors='replace')[-1000:]
    for cj in sorted(res_dir.glob('object-*/bs-*/case.json')):
        cinfo = json.loads(cj.read_text(encoding='utf-8'))
        if cinfo.get('status') != 'collected':
            cl = cj.parent / 'collect.log'
            res['first_failed_case'] = cinfo.get('case_dir')
            if cl.is_file():
                res['first_failed_log'] = cl.read_text(encoding='utf-8', errors='replace')[-1200:]
            break
print(json.dumps(res))
'''


JUMP_SCRIPT = r'''import json, pathlib, subprocess, time

root = pathlib.Path(J_ROOT)
ctr = J_CTR
cann = J_CANN
ssh_ports = {'7.248.102.53': '2222'}


def ssh_cmd(host, tty=False):
    c = ['ssh']
    if tty:
        c.append('-T')
    c += ['-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8']
    if host in ssh_ports:
        c += ['-p', ssh_ports[host]]
    c.append('root@' + host)
    return c


def scp_to(host, src, dst):
    c = ['scp', '-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8']
    if host in ssh_ports:
        c += ['-P', ssh_ports[host]]
    c += [str(src), 'root@{}:{}'.format(host, dst)]
    subprocess.run(c, check=True, capture_output=True, text=True, timeout=180)


def scp_from(host, src, dst):
    c = ['scp', '-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8']
    if host in ssh_ports:
        c += ['-P', ssh_ports[host]]
    c += ['root@{}:{}'.format(host, src), str(dst)]
    subprocess.run(c, check=True, capture_output=True, text=True, timeout=240)


# 1. Poll up to 600s for an idle whole host (preferred) or any single idle NPU card with megamoe_hzy_p257 running
deadline = time.monotonic() + 600.0
target_host = None
target_dev = 0
last_summary = {}

def has_ctr(h):
    chk = subprocess.run(ssh_cmd(h) + ['docker inspect -f "{{.State.Running}}" ' + ctr + ' 2>/dev/null || true'],
                         capture_output=True, text=True, timeout=15)
    return chk.stdout.strip() == 'true'

while time.monotonic() < deadline:
    p = subprocess.run(['timeout', '45', '/home/hzy/check-npu-status.sh'], capture_output=True, text=True, timeout=50)
    assert p.returncode in (0, 1, 3), 'check-npu-status.sh failed: ' + p.stderr
    snap = json.loads(p.stdout)
    last_summary = snap.get('pod_summary', {})
    idle_hosts = set(snap.get('idle_whole_hosts', []))
    cl = subprocess.run(ssh_cmd('7.248.102.57') + ['test -f /tmp/CLAIM_00870334'], capture_output=True, timeout=10)
    allow_podc = (cl.returncode != 0)

    pref_order = (
        (['7.248.102.' + str(n) for n in range(57, 65)] if allow_podc else [])
        + ['7.248.102.' + str(n) for n in range(65, 69)]
        + ['7.248.102.' + str(n) for n in range(54, 57)]
    )
    # Prefer whole idle host first
    for h in pref_order:
        if h in idle_hosts and has_ctr(h):
            target_host, target_dev = h, 0
            break
    if target_host is not None:
        break
    # Fallback: any single idle NPU device from environments
    envs = snap.get('environments', [])
    by_host = {}
    for env in (envs if isinstance(envs, list) else []):
        if not isinstance(env, dict):
            continue
        hip = env.get('host') or env.get('ip') or ''
        if hip not in pref_order:
            continue
        devs = env.get('devices', [])
        idle_devs = []
        for d in (devs if isinstance(devs, list) else []):
            if isinstance(d, dict) and (d.get('status') == 'idle' or d.get('idle') is True):
                did = d.get('device_id', d.get('id', d.get('npu_id')))
                if did is not None:
                    idle_devs.append(int(did))
        if idle_devs:
            by_host[hip] = sorted(idle_devs)
    for h in pref_order:
        if h in by_host and has_ctr(h):
            target_host, target_dev = h, by_host[h][0]
            break
    if target_host is not None:
        break
    time.sleep(3)

assert target_host is not None, 'No idle NPU with ' + ctr + ' within 600s; pod_summary=' + json.dumps(last_summary)

# 2. Transfer source subset & 8 .o files to target host
subprocess.run(ssh_cmd(target_host) + ['mkdir -p ' + str(root)], check=True, capture_output=True, text=True, timeout=20)
scp_to(target_host, root / 'repo-subset.tar.gz', root / 'repo-subset.tar.gz')
scp_to(target_host, root / 'objects-8.tar.gz', root / 'objects-8.tar.gz')

# 3. Execute worker collect + analyze on target_host
wcode = (
    J_WORKER
    .replace('W_ROOT', repr(str(root)))
    .replace('W_CTR', repr(ctr))
    .replace('W_CANN', repr(cann))
    .replace('W_DEV', repr(target_dev))
)
pw = subprocess.run(ssh_cmd(target_host, tty=True) + ['python3 -B -'], input=wcode, capture_output=True, text=True, timeout=2100)
assert pw.returncode == 0, 'worker failed on ' + target_host + ': ' + (pw.stderr or pw.stdout)[-1500:]
wres = json.loads(pw.stdout)

# 4. Fetch result-export.tar.gz back to Jump-53
jump_export = root / 'result-export.tar.gz'
scp_from(target_host, str(root / 'result-export.tar.gz'), str(jump_export))

out = {
    'target_host': target_host,
    'device': target_dev,
    'container': ctr,
    'cann': cann,
    'jump_export_tar': str(jump_export),
    **wres,
}
print(json.dumps(out))
'''


def main():
    work = Path.cwd() / '.silentemotion-sim-work'
    repo_arc, obj_arc, obj_meta = build_local_archives(work)
    upload_to_jump(repo_arc, ROOT + '/repo-subset.tar.gz', timeout=180)
    upload_to_jump(obj_arc, ROOT + '/objects-8.tar.gz', timeout=240)

    src = (
        JUMP_SCRIPT
        .replace('J_ROOT', repr(ROOT))
        .replace('J_CTR', repr(CTR_NAME))
        .replace('J_CANN', repr(CANN_HOME))
        .replace('J_WORKER', repr(WORKER_SCRIPT))
    )
    p = subprocess.run(
        [
            ssh_exe(), '-T',
            '-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8',
            '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=3',
            '-p', '8120', 'root@7.221.134.132', 'python3 -B -',
        ],
        input=src.encode('utf-8'), capture_output=True, timeout=2200,
    )
    if p.returncode != 0:
        sys.stderr.write(p.stderr.decode('utf-8', 'replace')[-1500:] + '\n' + p.stdout.decode('utf-8', 'replace')[-1500:])
        return 1
    data = json.loads(p.stdout.decode('utf-8', 'replace'))

    # Download result-export.tar.gz to Green PC and extract to GREEN_RES_DIR
    local_tar = work / 'result-export.tar.gz'
    r = subprocess.run(
        [
            scp_exe(), '-o', 'BatchMode=yes', '-o', 'UpdateHostKeys=no', '-o', 'ConnectTimeout=8',
            '-P', '8120', f"root@7.221.134.132:{data['jump_export_tar']}", str(local_tar),
        ],
        capture_output=True, timeout=240,
    )
    assert r.returncode == 0 and local_tar.is_file(), 'scp export tar failed: ' + r.stderr.decode('utf-8', 'replace')[-500:]
    assert hashlib.sha256(local_tar.read_bytes()).hexdigest() == data['export_tar_sha256'], 'export tar sha mismatch'

    GREEN_RES_DIR.mkdir(parents=True, exist_ok=True)
    with tarfile.open(local_tar) as tf:
        kw = {'filter': 'data'} if 'filter' in inspect.signature(tf.extractall).parameters else {}
        tf.extractall(GREEN_RES_DIR, **kw)

    data['commit'] = COMMIT
    data['input_objects'] = obj_meta
    data['green_result_dir'] = str(GREEN_RES_DIR)
    data['green_summary_csv'] = str(GREEN_RES_DIR / 'summary.csv') if (GREEN_RES_DIR / 'summary.csv').is_file() else ''
    data['green_summary_json'] = str(GREEN_RES_DIR / 'summary.json') if (GREEN_RES_DIR / 'summary.json').is_file() else ''
    data['pass_'] = (data.get('collect_rc') == 0 and data.get('analyze_rc') == 0)
    print(json.dumps(data, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
