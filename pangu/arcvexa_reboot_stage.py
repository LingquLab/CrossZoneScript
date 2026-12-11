"""在绿区 PC 下载固定源码，监控三台服务器恢复，确认可写后上传离线包；不运行 NPU 测试。"""
import argparse
import concurrent.futures
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time

ROOT = Path('D:/cross_zone/ArcVexa')
URL = 'https://github.com/LingquLab/ArcVexa.git'
COMMIT = '1003a6212d0445e991863caf7984d6c02bb4f974'
HOSTS = ('ma-0', 'ma-1', 'ma-2')
DEST = '/home/c00996840/ai/ArcVexa-incoming'
PROBE = r'''
import json,os,pathlib,pwd,socket,subprocess
root=pathlib.Path('/home/c00996840/ai/ArcVexa-incoming')
p=root
while not p.exists(): p=p.parent
try:
 result=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=12)
 npu={'exit_code':result.returncode,'info_tail':result.stdout[-3500:]}
except (OSError,subprocess.TimeoutExpired) as e: npu={'error':type(e).__name__}
print(json.dumps({'hostname':socket.gethostname(),'user':pwd.getpwuid(os.getuid()).pw_name,
 'boot_id':pathlib.Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
 'npu':npu,'target':str(root),'existing_parent':str(p),'parent_writable':os.access(p,os.W_OK)}))
'''


def command(argv, timeout=90, data=None):
    return subprocess.run(argv, input=data, capture_output=True, timeout=timeout)


def git(*args):
    p = command(['git', '-C', str(ROOT), *args], timeout=150)
    if p.returncode:
        raise RuntimeError('git ' + args[0] + ' failed; ' + p.stderr.decode('utf-8', 'replace')[-500:])
    return p.stdout.decode('utf-8').strip()


def probe(host):
    try:
        p = command(['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=5', host, 'python3 -'],
                    timeout=25, data=PROBE.encode())
        if p.returncode:
            return {'ssh_ready': False, 'exit_code': p.returncode}
        return {'ssh_ready': True, **json.loads(p.stdout)}
    except (OSError, ValueError, subprocess.TimeoutExpired) as e:
        return {'ssh_ready': False, 'error': type(e).__name__}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file', type=Path, help='Bridge 参数文件；无额外参数')
    parser.parse_args()
    if not ROOT.exists():
        ROOT.parent.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ, GIT_LFS_SKIP_SMUDGE='1')
        p = subprocess.run(['git', '-c', 'http.lowSpeedLimit=1', '-c', 'http.lowSpeedTime=20',
                            'clone', '--depth', '1', URL, str(ROOT)],
                           env=env, capture_output=True, timeout=150)
        assert p.returncode == 0, 'Green PC clone failed; partial checkout retained for inspection'
    assert git('remote', 'get-url', 'origin') in (URL, 'git@github.com:LingquLab/ArcVexa.git'), 'Unexpected ArcVexa origin'
    assert not git('status', '--porcelain', '--untracked-files=no'), 'Existing ArcVexa has tracked changes; preserved'
    have = command(['git', '-C', str(ROOT), 'cat-file', '-e', COMMIT + '^{commit}'], timeout=15)
    if have.returncode:
        git('fetch', '--depth', '1', 'origin', COMMIT)
    # 归档直接引用固定提交，不切换或覆盖已有工作树。
    package_dir = ROOT.parent / 'ArcVexa-staging' / COMMIT
    package_dir.mkdir(parents=True, exist_ok=True)
    archive = package_dir / 'ArcVexa-source.tar.gz'
    p = command(['git', '-C', str(ROOT), 'archive', '--format=tar.gz', '-o', str(archive), COMMIT], timeout=30)
    assert p.returncode == 0, 'Fixed source archive creation failed'
    sha = hashlib.sha256(archive.read_bytes()).hexdigest()
    state = {h: {'stable_probes': 0, 'uploaded': False} for h in HOSTS}
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline and not all(s['uploaded'] for s in state.values()):
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            results = dict(zip(HOSTS, pool.map(probe, HOSTS)))
        for host, evidence in results.items():
            row = state[host]
            row['last_probe'] = evidence
            row['checked_at_utc'] = datetime.now(timezone.utc).isoformat()
            ok = evidence.get('ssh_ready') and evidence.get('npu', {}).get('exit_code') == 0
            boot = evidence.get('boot_id')
            row['stable_probes'] = row['stable_probes'] + 1 if ok and row.get('boot_id') == boot else int(bool(ok))
            row['boot_id'] = boot
            if row['uploaded'] or row['stable_probes'] < 2 or not evidence.get('parent_writable'):
                continue
            mkdir = command(['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=5', host,
                             'mkdir -p ' + DEST], timeout=15)
            if mkdir.returncode:
                row['upload_error'] = 'target_directory_unwritable'
                continue
            remote_file = DEST + '/ArcVexa-' + COMMIT[:12] + '.tar.gz'
            p = command(['scp', '-q', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=5', str(archive),
                         host + ':' + remote_file], timeout=45)
            if p.returncode:
                row['upload_error'] = 'scp_failed'
                continue
            verify = command(['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=5', host,
                              'sha256sum ' + remote_file], timeout=15)
            row['uploaded'] = verify.returncode == 0 and verify.stdout.decode().split()[0] == sha
            row['remote_archive'] = remote_file
        if not all(s['uploaded'] for s in state.values()):
            time.sleep(min(15, max(0, deadline - time.monotonic())))
    result = {'source_commit': COMMIT, 'green_pc_source': str(ROOT), 'archive': str(archive),
              'archive_sha256': sha, 'archive_bytes': archive.stat().st_size, 'hosts': state,
              'all_uploaded': all(s['uploaded'] for s in state.values()),
              'servers_downloaded': False, 'workloads_launched': False, 'processes_signalled': False}
    (package_dir / 'reboot-stage-result.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(json.dumps(result))


if __name__ == '__main__':
    main()
