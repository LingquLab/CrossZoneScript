"""Deploy the official checker under /home/hzy, run it, and inventory existing mounts."""
from datetime import datetime,timezone
import base64
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

REMOTE=r'''from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import base64,hashlib,json,pathlib,shutil,subprocess,tempfile,time
FILES=FILES_VALUE
HOSTS=HOSTS_VALUE
CHECK=CHECK_VALUE
STAMP=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
INSTALL=r"""import base64,hashlib,json,pathlib,shutil,subprocess,os
FILES=FILES_VALUE
STAMP=STAMP_VALUE
base=pathlib.Path('/home/hzy');base.mkdir(parents=True,exist_ok=True)
root=base/'npu-status';root.mkdir(exist_ok=True)
(base/'test-runs').mkdir(exist_ok=True)
written=[]
for name,item in FILES.items():
    data=base64.b64decode(item['data']);assert hashlib.sha256(data).hexdigest()==item['sha256']
    target=(base/'check-podc-status.sh') if name=='check-podc-status.sh' else root/name
    target.parent.mkdir(parents=True,exist_ok=True)
    assert not target.is_symlink(), 'Refuse to replace a symlink'
    if target.is_file() and target.read_bytes()!=data:
        backup=target.with_name(target.name+'.backup-'+STAMP)
        if not backup.exists():shutil.copy2(target,backup)
    if not target.is_file() or target.read_bytes()!=data:target.write_bytes(data)
    if name.endswith('.sh'):target.chmod(0o755)
    assert hashlib.sha256(target.read_bytes()).hexdigest()==item['sha256']
    old_misnamed=root/name.replace('/',chr(92))
    if old_misnamed!=target and old_misnamed.is_file() and not old_misnamed.is_symlink():
        if hashlib.sha256(old_misnamed.read_bytes()).hexdigest()==item['sha256']:old_misnamed.unlink()
    written.append(dict(path=str(target),sha256=item['sha256']))
def findmnt(args):
    p=subprocess.run(['findmnt','--json','--list','-o','TARGET,SOURCE,FSTYPE',*args],capture_output=True,text=True,timeout=8)
    return json.loads(p.stdout).get('filesystems',[]) if p.returncode==0 else []
all_mounts=findmnt([])
network_types={'nfs','nfs4','cifs','smb3','ceph','ceph-fuse','fuse.ceph','fuse.ceph-fuse','lustre','gpfs','beegfs','fuse.glusterfs','fuse.sshfs','fuse.juicefs','fuse.obsfs','fuse.s3fs'}
network=[m for m in all_mounts if m.get('fstype') in network_types]
result=dict(hostname=__import__('socket').gethostname(),user=__import__('pwd').getpwuid(os.geteuid()).pw_name,
    deployment=written,test_root='/home/hzy/test-runs',home_realpath=str(base.resolve()),
    home_mount=findmnt(['--target','/home/hzy']),network_mounts=network,
    local_data_mounts=[m for m in all_mounts if m.get('target') in ('/mnt','/mnt/weight','/data','/workspace','/home','/home/hzy')],
    home_free_gb=round(shutil.disk_usage(base).free/2**30,2))
print(json.dumps(result))
"""
# Render installation once, then execute the same bounded script on all targets.
install=INSTALL.replace('FILES_VALUE',repr(FILES)).replace('STAMP_VALUE',repr(STAMP))
compile(install,'install_status','exec')
local=subprocess.run(['python3','-'],input=install,capture_output=True,text=True,timeout=35)
assert local.returncode==0,'bastion deployment failed: '+local.stderr[-700:]
bastion=json.loads(local.stdout)
with tempfile.TemporaryDirectory(prefix='codex-podc-deploy-') as directory:
    known=pathlib.Path(directory)/'known_hosts';old=pathlib.Path.home()/'.ssh/known_hosts'
    if old.is_file():shutil.copyfile(old,known)
    else:known.touch()
    def ssh(host,source,timeout=45):
        return subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','UpdateHostKeys=no','-o','ConnectTimeout=8',
            '-o','ConnectionAttempts=1','-o','StrictHostKeyChecking=accept-new','-o','UserKnownHostsFile='+str(known),
            '-o','ProxyCommand=none','-o','ProxyJump=none','-p',str(host['port']),'root@'+host['host'],'python3 -'],
            input=source,capture_output=True,text=True,timeout=timeout)
    def deploy(host):
        try:
            p=ssh(host,install)
            assert p.returncode==0,'node deployment failed: '+p.stderr[-700:]
            return dict(host=host['host'],pass_=True,**json.loads(p.stdout))
        except Exception as exc:return dict(host=host['host'],pass_=False,error_type=type(exc).__name__,error=str(exc)[-900:])
    with ThreadPoolExecutor(max_workers=8) as pool:nodes=list(pool.map(deploy,HOSTS))
    logs=pathlib.Path('/home/hzy/npu-status/results')/STAMP;logs.mkdir(parents=True,exist_ok=True)
    (logs/'deployment-inventory.json').write_text(json.dumps(dict(bastion=bastion,nodes=nodes),indent=2))
    began=time.monotonic()
    p=subprocess.run(['/home/hzy/check-podc-status.sh'],capture_output=True,text=True,timeout=35)
    (logs/'checker.stdout.json').write_text(p.stdout);(logs/'checker.stderr.log').write_text(p.stderr)
    assert p.stdout.strip(), 'Checker produced no JSON; exit='+str(p.returncode)+'; see '+str(logs/'checker.stderr.log')
    status=json.loads(p.stdout)
    assert p.returncode in (0,1,3),'invalid checker exit status'
    assert status['summary']['environments']==8 and status['summary']['devices']==64,'incomplete Pod-C coverage'
    assert len(status['environments'])==8
    assert p.returncode==({'idle':0,'busy':1,'indeterminate':3}[status['status']]),'inconsistent checker exit code'
    assert all(len(n['devices'])==8 for n in status['environments'])
    partial=[]
    by_name={h['name']:h for h in HOSTS}
    for node in status['environments']:
        busy=[d['id'] for d in node['devices'] if d['state']=='busy']
        if 0<len(busy)<8:
            source=CHECK.replace('DEVICES_VALUE',repr(busy)).replace('STAMP_VALUE',repr(STAMP))
            q=ssh(by_name[node['name']],source,20)
            partial.append(dict(host=by_name[node['name']]['host'],devices=busy,
                                evidence='/home/hzy/npu-status/results/'+STAMP+'/partial-ownership.json',exit_code=q.returncode))
    result=dict(stage='podc_status_deployed_and_validated',pass_=all(n['pass_'] for n in nodes) and status['summary']['unknown']==0,
        observed_at_utc=datetime.now(timezone.utc).isoformat(),bastion=bastion,nodes=nodes,
        checker=dict(exit_code=p.returncode,status=status['status'],summary=status['summary'],
                     elapsed_seconds=round(time.monotonic()-began,3),safe_to_use=status['safe_to_use'],environments=status['environments']),
        partial_occupancy_evidence=partial,result_dir=str(logs),npu_operator_launched=False,processes_signalled=False,
        remote_environment_installed=False,shared_path_cross_host_verified=False)
    (logs/'deployment-validation.json').write_text(json.dumps(result,indent=2))
    print(json.dumps(result))
'''
OWNERSHIP=r'''import json,pathlib,re,subprocess
from datetime import datetime,timezone
DEVICES=DEVICES_VALUE
rows=[]
for device in DEVICES:
    p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=6)
    for pid in sorted(set(map(int,re.findall(r'Process id\s*:\s*(\d+)',p.stdout)))):
        try:
            proc=pathlib.Path('/proc')/str(pid)
            ppid=int(re.search(r'^PPid:\s*(\d+)',(proc/'status').read_text(),re.M)[1])
            rows.append(dict(device=device,pid=pid,parent_pid=ppid,command=(proc/'cmdline').read_bytes().replace(b'\0',b' ').decode(errors='replace'),
                parent_command=(pathlib.Path('/proc')/str(ppid)/'cmdline').read_bytes().replace(b'\0',b' ').decode(errors='replace') if ppid else ''))
        except OSError as exc:rows.append(dict(device=device,pid=pid,error_type=type(exc).__name__))
folder=pathlib.Path('/home/hzy/npu-status/results')/STAMP_VALUE;folder.mkdir(parents=True,exist_ok=True)
(folder/'partial-ownership.json').write_text(json.dumps(dict(observed_at_utc=datetime.now(timezone.utc).isoformat(),processes=rows),indent=2))
print(json.dumps(dict(pass_=True)))
'''


def main():
    here=Path(__file__).parent
    files={p.relative_to(here/'status_payload').as_posix():dict(sha256=hashlib.sha256(p.read_bytes()).hexdigest(),data=base64.b64encode(p.read_bytes()).decode())
           for p in (here/'status_payload').rglob('*') if p.is_file()}
    hosts=json.loads((here/'status_payload/podc-env-list.json').read_text())['environments']
    hosts=[dict(**h,port=22) for h in hosts]
    source=REMOTE.replace('FILES_VALUE',repr(files),1).replace('HOSTS_VALUE',repr(hosts),1).replace('CHECK_VALUE',repr(OWNERSHIP),1)
    compile(source,'deploy_and_check','exec')
    candidate=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh=str(candidate) if candidate.is_file() else shutil.which('ssh')
    work=Path('D:/7_server_check/crose-zone/podc-status-deploy-948612e9')/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ');work.mkdir(parents=True,exist_ok=True)
    p=subprocess.run([ssh,'-T','-o','BatchMode=yes','-o','UpdateHostKeys=no','-o','ConnectTimeout=8',
        '-p','8120','root@7.221.134.132','python3 -'],input=source,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=170)
    (work/'stderr.log').write_text(p.stderr,encoding='utf-8');(work/'stdout.json').write_text(p.stdout,encoding='utf-8')
    assert p.returncode==0,'Deployment/check failed; see green-local logs in '+str(work)
    result=json.loads(p.stdout);result['state_path']=str(work/'deployment-result.json')
    Path(result['state_path']).write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result))
    return 0 if result['pass_'] else 1


if __name__=='__main__':raise SystemExit(main())
