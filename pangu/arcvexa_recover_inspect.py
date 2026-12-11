"""只读读取部署失败回执和服务器目录权限，不启动设备任务。"""
import concurrent.futures
import json
import pathlib
import subprocess

REMOTE = r'''
import importlib.util, json, os, pathlib, pwd, socket, subprocess, tarfile
root = pathlib.Path('/home/c00996840/ai/ArcVexa')
data = {'hostname': socket.gethostname(), 'user': pwd.getpwuid(os.getuid()).pw_name, 'uid': os.getuid(), 'paths': []}
for p in (pathlib.Path('/home'), pathlib.Path('/home/c00996840'), root.parent, root):
    row = {'path': str(p), 'exists': p.exists()}
    if p.exists():
        s = p.stat()
        row.update(uid=s.st_uid, mode=oct(s.st_mode & 0o777), writable=os.access(p, os.W_OK))
    data['paths'].append(row)
for name in ('REVISION', '.arcvexa/deployed-commit'):
    p = root / name
    data[name] = p.read_text()[:100] if p.is_file() else None
archive = pathlib.Path('/tmp/arcvexa-1003a6212d0445.tar.gz')
data['archive_exists'] = archive.exists()
if archive.exists():
    with tarfile.open(archive) as t:
        data['archive_member_count'] = len(t.getmembers())
        data['archive_revision'] = [t.extractfile(m).read(150).decode('utf-8', 'replace') for m in t.getmembers() if m.name == 'REVISION']
p = subprocess.run(['sudo', '-n', 'true'], capture_output=True, timeout=5)
data['sudo_noninteractive_available'] = p.returncode == 0
data['python'] = {'executable': __import__('sys').executable, 'version': __import__('sys').version.split()[0]}
data['modules'] = {n: bool(importlib.util.find_spec(n)) for n in ('torch', 'torch_npu', 'numpy')}
print(json.dumps(data))
'''

def host_check(host):
    try:
        p = subprocess.run(['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=12',
                            host, 'python3 -'], input=REMOTE.encode(), capture_output=True, timeout=70)
        return {'host': host, 'returncode': p.returncode,
                'evidence': json.loads(p.stdout) if p.returncode == 0 else None,
                'error_tail': p.stderr.decode('utf-8', 'replace')[-1000:]}
    except Exception as e:
        return {'host': host, 'error': type(e).__name__ + ': ' + str(e)}

saved = []
for parent in (pathlib.Path.cwd(), *pathlib.Path(__file__).resolve().parents):
    p = parent / 'pangu-operation-logs/arcvexa-extract-preflight.json'
    if p.is_file():
        obj = json.loads(p.read_text(encoding='utf-8'))
        saved.append({'path': str(p), 'hosts': obj.get('hosts')})
        break
with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
    hosts = list(pool.map(host_check, ('ma-0', 'ma-1', 'ma-2')))
print(json.dumps({'read_only': True, 'workloads_launched': False, 'saved_failure': saved, 'hosts': hosts}))
