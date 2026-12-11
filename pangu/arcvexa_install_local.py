"""复用绿区 PC 的已校验离线包，按授权目录权限部署三台服务器并读取 MC2 环境；不启动算子。"""
import argparse
import concurrent.futures
import hashlib
import json
from pathlib import Path
import shlex
import subprocess

COMMIT = '1003a6212d0445e991863caf7984d6c02bb4f974'
SHA = '73fa931a4ae26d307663bd71f4a62f4aa2a43bccf96cdd7043833200f4cb8bba'
ARCHIVE = Path('D:/cross_zone/ArcVexa-staging') / COMMIT / 'ArcVexa-source.tar.gz'
HOSTS = ('ma-0', 'ma-1', 'ma-2')
PREPARE = r'''
import json,os,pathlib,subprocess,socket
parent=pathlib.Path('/home/c00996840/ai')
e={'hostname':socket.gethostname(),'uid':os.getuid(),'target_parent':str(parent)}
if not parent.is_dir() or not os.access(parent,os.W_OK):
 try:
  sudo=subprocess.run(['sudo','-n','true'],capture_output=True,timeout=5)
  e['sudo_available']=sudo.returncode==0
 except (OSError,subprocess.TimeoutExpired):e['sudo_available']=False
 if e['sudo_available']:
  p=subprocess.run(['sudo','-n','install','-d','-m','0755','-o',str(os.getuid()),'-g',str(os.getgid()),str(parent)],capture_output=True,timeout=10)
  e['create_directory_exit']=p.returncode
e['parent_writable']=parent.is_dir() and os.access(parent,os.W_OK)
if e['parent_writable']:
 incoming=parent/'ArcVexa-incoming';incoming.mkdir(exist_ok=True)
e['incoming_ready']=e['parent_writable']
print(json.dumps(e))
'''
INSTALL = r'''
import hashlib,importlib.metadata,json,os,pathlib,socket,subprocess,sys,tarfile,tempfile
commit='1003a6212d0445e991863caf7984d6c02bb4f974'
expected='73fa931a4ae26d307663bd71f4a62f4aa2a43bccf96cdd7043833200f4cb8bba'
archive=pathlib.Path(sys.argv[1]);root=pathlib.Path('/home/c00996840/ai/ArcVexa')
assert hashlib.sha256(archive.read_bytes()).hexdigest()==expected,'Uploaded archive checksum mismatch'
assert not root.is_symlink(),'Existing deployment is a symlink; preserved'
if root.exists():
 marker=root/'.arcvexa/deployed-commit'
 assert marker.is_file() and marker.read_text().strip()==commit,'Existing target has no matching marker; preserved'
else:
 stage=pathlib.Path(tempfile.mkdtemp(prefix='ArcVexa-stage-',dir=root.parent))
 with tarfile.open(archive) as t:
  members=t.getmembers()
  for m in members:
   rel=pathlib.PurePosixPath(m.name)
   assert not rel.is_absolute() and '..' not in rel.parts and (m.isdir() or m.isfile()),'Unsafe archive member'
  if sys.version_info >= (3,12): t.extractall(stage,members=members,filter='data')
  else: t.extractall(stage,members=members)
 assert (stage/'arcvexa').is_file() and (stage/'workloads/mc2/api.py').is_file(),'MC2 entry missing'
 (stage/'.arcvexa').mkdir(exist_ok=True)
 (stage/'.arcvexa/deployed-commit').write_text(commit+'\n')
 (stage/'.arcvexa/source-archive-sha256').write_text(expected+'\n')
 stage.rename(root)
versions={}
for name in ('torch','torch-npu','numpy'):
 try: versions[name]=importlib.metadata.version(name)
 except importlib.metadata.PackageNotFoundError: versions[name]=None
toolkits=[]
ascend=pathlib.Path('/usr/local/Ascend')
if ascend.is_dir():
 for p in sorted(ascend.iterdir()):
  if p.name.startswith('cann') or p.name=='ascend-toolkit':toolkits.append({'path':str(p),'resolved':str(p.resolve())})
q=subprocess.run([sys.executable,str(root/'arcvexa'),'--help'],capture_output=True,text=True,timeout=15)
network=subprocess.run(['ip','-j','-4','addr','show'],capture_output=True,text=True,timeout=5)
interfaces=[{'name':i.get('ifname'),'ipv4':[a.get('local') for a in i.get('addr_info',[])]} for i in json.loads(network.stdout)] if network.returncode==0 else []
e={'hostname':socket.gethostname(),'root':str(root),'commit':commit,'archive_sha256':expected,'launcher_help_exit':q.returncode,
 'python':sys.executable,'python_version':sys.version.split()[0],'packages':versions,'toolkits':toolkits,'interfaces':interfaces,
 'workloads_launched':False}
print(json.dumps(e))
'''


def remote(host, source, *args):
    p = subprocess.run(['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8', host,
                        shlex.join(['python3', '-', *args])], input=source.encode(), capture_output=True, timeout=75)
    if p.returncode:
        return {'error': 'remote_step_failed', 'exit_code': p.returncode,
                'error_tail': p.stderr.decode('utf-8', 'replace')[-1200:]}
    return json.loads(p.stdout)


def deploy(host):
    prepared = remote(host, PREPARE)
    if not prepared.get('incoming_ready'):
        return {'host': host, 'status': 'blocked', 'prepare': prepared}
    target = '/home/c00996840/ai/ArcVexa-incoming/ArcVexa-' + COMMIT[:12] + '-' + host + '.tar.gz'
    p = subprocess.run(['scp', '-q', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8', str(ARCHIVE),
                        host + ':' + target], capture_output=True, timeout=60)
    if p.returncode:
        return {'host': host, 'status': 'upload_failed', 'exit_code': p.returncode}
    result = remote(host, INSTALL, target)
    return {'host': host, 'status': 'deployed' if result.get('launcher_help_exit') == 0 else 'blocked',
            'prepare': prepared, 'environment': result}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file', type=Path, help='Bridge 参数文件；无额外参数')
    parser.add_argument('--hosts', nargs='+', choices=HOSTS, default=list(HOSTS),
                        help='部署目标，默认 ma-0 ma-1 ma-2；可显式指定已恢复登录的节点')
    args = parser.parse_args()
    selected = args.hosts
    if args.args_file:
        fields = json.loads(args.args_file.read_text(encoding='utf-8'))
        assert isinstance(fields, dict) and not set(fields) - {'hosts'}, 'Unsupported deployment arguments'
        selected = fields.get('hosts', selected)
    assert isinstance(selected, list) and selected and len(set(selected)) == len(selected), 'Invalid host list'
    assert all(host in HOSTS for host in selected), 'Deployment host outside authorized set'
    assert ARCHIVE.is_file() and hashlib.sha256(ARCHIVE.read_bytes()).hexdigest() == SHA, 'Green PC archive missing or changed'
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(deploy, selected))
    result = {'selected_hosts': selected, 'hosts': results,
              'all_selected_deployed': all(r['status'] == 'deployed' for r in results),
              'workloads_launched': False, 'servers_downloaded': False}
    (ARCHIVE.parent / 'deployment-result.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(json.dumps(result))


if __name__ == '__main__':
    main()
