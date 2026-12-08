"""在绿区本地创建专用SSH key并授权到同组八台POD；只回传指纹和免密验证状态。"""
import argparse
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import uuid

from native_ssh_probe import read_credentials, classify_error
from pod_transport import PodTransport
from pod_ssh_auth import registry_path

REMOTE=r'''
import fcntl,json,os,pathlib,re,stat
assert re.fullmatch(r'ssh-ed25519 [A-Za-z0-9+/=]+ tilexr-pod94-86d5',PUBLIC)
ssh=pathlib.Path.home()/'.ssh'
assert not ssh.is_symlink(),'SSH_DIRECTORY_IS_SYMLINK'
ssh.mkdir(mode=0o700,exist_ok=True);assert ssh.stat().st_uid==os.getuid()
ssh.chmod(0o700);target=ssh/'authorized_keys'
flags=os.O_RDWR|os.O_APPEND|os.O_CREAT|os.O_NOFOLLOW
fd=os.open(target,flags,0o600)
try:
 fcntl.flock(fd,fcntl.LOCK_EX);meta=os.fstat(fd)
 assert stat.S_ISREG(meta.st_mode) and meta.st_uid==os.getuid(),'AUTHORIZED_KEYS_OWNERSHIP'
 assert meta.st_size<1024*1024,'AUTHORIZED_KEYS_TOO_LARGE'
 old=os.read(fd,meta.st_size).decode('utf-8')
 kind,blob,_=PUBLIC.split();present=False
 for line in old.splitlines():
  if line.lstrip().startswith('#'):continue
  parts=line.split()
  if any(parts[i]==kind and parts[i+1]==blob for i in range(len(parts)-1)):present=True
 if not present:
  line='no-agent-forwarding,no-port-forwarding,no-X11-forwarding,no-pty '+PUBLIC+'\n'
  os.write(fd,(('' if not old or old.endswith('\n') else '\n')+line).encode());os.fsync(fd)
 os.fchmod(fd,0o600)
finally:os.close(fd)
print(json.dumps({'node':NODE,'status':'PASS','key_added':not present,'already_present':present,'npu_test_run':False}))
'''


def main(args):
    work=Path.cwd()/'pod94-ssh-key';work.mkdir(exist_ok=True)
    if args.get('action')=='status':
        print((work/'summary.json').read_text() if (work/'summary.json').is_file() else '{"status":"NOT_FOUND"}')
        return 0
    selected=args.get('nodes',list(range(8)))
    assert selected and len(set(selected))==len(selected) and all(type(n)==int and 0<=n<8 for n in selected)
    saved_report=json.loads((work/'summary.json').read_text()) if (work/'summary.json').is_file() else {}
    report=dict(status='FAIL',npu_test_run=False,private_key_exported=False,nodes=[])
    prepared=Path.cwd()/('dispatch-nightly-ready-'+args.get('revision','')[:12])/'summary.json'
    if args.get('revision') and prepared.is_file():
        saved=json.loads(prepared.read_text())
        report['saved_preparation']={key:saved.get(key) for key in ('status','active_stage','error_type','reason','npu_test_run')}
        report['saved_preparation']['nodes']=[{key:row.get(key) for key in ('node','status','reason','nightly_cases')} for row in saved.get('nodes',[])]
    try:
        transport=PodTransport(dict(args,ssh_auth='password'),work)
        ssh=transport.ssh;keygen=ssh.with_name('ssh-keygen.exe' if os.name=='nt' else 'ssh-keygen')
        assert keygen.is_file(),'SSH_KEYGEN_MISSING'
        directory=Path.home()/'.ssh';directory.mkdir(mode=0o700,exist_ok=True)
        identity=directory/'id_ed25519_tilexr_pod94_86d5'
        def local(argv):
            p=subprocess.run(argv,capture_output=True,timeout=20)
            assert p.returncode==0,'LOCAL_KEY_OPERATION_FAILED'
            return p.stdout.decode('utf-8','replace').strip()
        if not identity.exists():
            assert not identity.with_suffix('.pub').exists(),'PUBLIC_KEY_EXISTS_WITHOUT_PRIVATE_KEY'
            local([str(keygen),'-q','-t','ed25519','-N','','-C','tilexr-pod94-86d5','-f',str(identity)])
        assert identity.is_file() and not identity.is_symlink()
        if os.name=='nt':
            sid=re.search(r'S-1-\d+(?:-\d+)+',local(['whoami.exe','/user','/fo','csv','/nh']))
            assert sid,'LOCAL_USER_SID_UNAVAILABLE'
            local(['icacls.exe',str(identity),'/inheritance:r','/grant:r','*'+sid.group(0)+':(F)'])
        else:identity.chmod(0o600)
        public=local([str(keygen),'-y','-f',str(identity)])
        kind,blob=public.split()[:2];assert kind=='ssh-ed25519' and re.fullmatch('[A-Za-z0-9+/=]+',blob)
        public=kind+' '+blob+' tilexr-pod94-86d5'
        pub=identity.with_suffix('.pub')
        if pub.exists():assert pub.read_text().split()[:2]==[kind,blob],'PUBLIC_PRIVATE_KEY_MISMATCH'
        else:pub.write_text(public+'\n')
        fingerprint=local([str(keygen),'-l','-f',str(pub)]).split()[1]
        assert re.fullmatch(r'SHA256:[A-Za-z0-9+/]+',fingerprint)
        report['fingerprint']=fingerprint
        if len(selected)<8:
            assert saved_report.get('fingerprint')==fingerprint,'RESUME_KEY_FINGERPRINT_MISMATCH'
            assert len(saved_report.get('nodes',[]))==8,'RESUME_NODE_RECORDS_MISSING'
        def install(node):
            host=transport.hosts[node];user,_,port,allowed=read_credentials(args['credential_file'],host)
            assert host in allowed
            result=transport.call(node,'PUBLIC='+repr(public)+'\nNODE='+str(node)+'\n'+REMOTE,65,'authorize-key')
            row=dict(node=node,host=host,install_status=result.get('status'),key_added=result.get('key_added'),verified=False)
            if result.get('status')!='PASS':return dict(row,reason=result.get('reason','KEY_INSTALL_FAILED'))
            challenge=uuid.uuid4().hex
            source="import json\nprint(json.dumps({'challenge':"+repr(challenge)+",'node':"+str(node)+"}))\n"
            command=[str(ssh),'-T','-o','BatchMode=yes','-o','StrictHostKeyChecking=yes',
                     '-o','UserKnownHostsFile='+transport.known.as_posix(),'-o','ConnectTimeout=10',
                     '-o','ConnectionAttempts=1','-o','PreferredAuthentications=publickey','-o','PasswordAuthentication=no',
                     '-o','KbdInteractiveAuthentication=no','-o','PubkeyAuthentication=yes','-o','IdentitiesOnly=yes',
                     '-o','ControlMaster=no','-o','ControlPath=none','-i',identity.as_posix(),'-p',str(port),user+'@'+host,'python3 -']
            try:p=subprocess.run(command,input=source.encode(),capture_output=True,timeout=35)
            except subprocess.TimeoutExpired:return dict(row,reason='KEY_AUTH_TIMEOUT')
            (work/(str(node)+'-key-verification.log')).write_bytes(p.stdout+p.stderr)
            try:confirmed=p.returncode==0 and json.loads(p.stdout)==dict(challenge=challenge,node=node)
            except ValueError:confirmed=False
            if confirmed:return dict(row,verified=True,identity=f'{user}@{host}:{port}')
            return dict(row,reason=classify_error(p.stderr.decode('utf-8','replace')))
        def safe_install(node):
            try:return install(node)
            except Exception as exc:return dict(node=node,host=transport.hosts[node],verified=False,error_type=type(exc).__name__)
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:updated=list(pool.map(safe_install,selected))
        merged={row['node']:row for row in saved_report.get('nodes',[]) if row['node'] not in selected} if len(selected)<8 else {}
        merged.update({row['node']:row for row in updated});report['nodes']=[merged[node] for node in range(8)]
        report['processed_nodes']=selected
        registry=dict(version=1,identity_file=str(identity),fingerprint=fingerprint,verified_hosts={row['identity']:True for row in report['nodes'] if row['verified']})
        old=registry_path()
        if old.is_file():
            previous=json.loads(old.read_text())
            if previous.get('fingerprint')==fingerprint:registry['verified_hosts']=dict(previous.get('verified_hosts',{}),**registry['verified_hosts'])
        temp=old.with_suffix('.tmp');temp.write_text(json.dumps(registry,indent=2));temp.replace(old)
        report.update(status='PASS' if all(row['verified'] for row in report['nodes']) else 'FAIL',
                      verified_nodes=sum(row['verified'] for row in report['nodes']),expected_nodes=8)
    except Exception as exc:report.update(error_type=type(exc).__name__,reason=str(exc)[:100] if isinstance(exc,AssertionError) else None)
    (work/'summary.json').write_text(json.dumps(report,indent=2));print(json.dumps(report))
    return 0 if report['status']=='PASS' else 2


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    raise SystemExit(main(json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))))
