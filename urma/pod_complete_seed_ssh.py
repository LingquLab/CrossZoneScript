"""核验主节点已有SSH key；仅在认证失败时给缺失节点追加现有公钥，私钥不离开主节点。"""
import argparse
import json
from pathlib import Path

from pod_transport import PodTransport

QUERY=r'''
import base64,concurrent.futures,hashlib,json,pathlib,subprocess
root=pathlib.Path('/opt/tilexr-comm-nightly-86d5');nodes=json.loads((root/'inventory.json').read_text())['nodes'];known=root/'ssh/known_hosts'
def check(node,identity):
 row=nodes[node]
 cmd=['ssh','-T','-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','-o','UserKnownHostsFile='+str(known),'-o','ConnectTimeout=5',
      '-o','ConnectionAttempts=1','-o','PreferredAuthentications=publickey','-o','PasswordAuthentication=no','-o','KbdInteractiveAuthentication=no',
      '-o','IdentitiesOnly=yes','-o','ControlMaster=no','-o','ControlPath=none','-i',identity,'-p',str(row['port']),row['user']+'@'+row['host'],'true']
 try:
  p=subprocess.run(cmd,stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=15)
  text=p.stderr.lower();reason=None if p.returncode==0 else 'AUTHENTICATION_FAILED' if 'permission denied' in text else 'HOST_KEY_NOT_VERIFIED' if 'host key' in text else 'SSH_FAILURE'
  return dict(node=node,connected=p.returncode==0,reason=reason)
 except subprocess.TimeoutExpired:return dict(node=node,connected=False,reason='SSH_TIMEOUT')
if ACTION=='discover':
 p=subprocess.run(['ssh','-G',nodes[1]['host']],capture_output=True,text=True,timeout=10)
 candidates=[pathlib.Path(line.split(' ',1)[1]).expanduser() for line in p.stdout.splitlines() if line.startswith('identityfile ')]
 selected=None
 for candidate in candidates[:8]:
  if not candidate.is_file():continue
  try:p=subprocess.run(['ssh-keygen','-y','-f',str(candidate)],stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=5)
  except subprocess.TimeoutExpired:continue
  fields=p.stdout.split()
  if p.returncode or len(fields)<2 or fields[0] not in ('ssh-ed25519','ssh-rsa','ecdsa-sha2-nistp256'):continue
  if check(1,str(candidate))['connected']:
   public=' '.join(fields[:2])+' tilexr-nightly-seed-86d5'
   fingerprint='SHA256:'+base64.b64encode(hashlib.sha256(base64.b64decode(fields[1])).digest()).decode().rstrip('=')
   selected=dict(node=0,status='PASS',identity_file=str(candidate),public_key=public,fingerprint=fingerprint);break
 print(json.dumps(selected or dict(node=0,status='FAIL',reason='NO_EXISTING_KEY_VERIFIED')))
else:
 with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(lambda node:check(node,IDENTITY),range(8)))
 report=dict(node=0,status='OBSERVED',identity_file=IDENTITY,fingerprint=FINGERPRINT,all_connected=all(row['connected'] for row in rows),nodes=rows,npu_test_run=False)
 (root/'ssh/seed-auth.json').write_text(json.dumps(report,indent=2));print(json.dumps(report))
'''

INSTALL=r'''
import fcntl,json,os,pathlib,re,stat
assert re.fullmatch(r'(ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp256) [A-Za-z0-9+/=]+ tilexr-nightly-seed-86d5',PUBLIC)
directory=pathlib.Path.home()/'.ssh';assert not directory.is_symlink()
directory.mkdir(mode=0o700,exist_ok=True);assert directory.stat().st_uid==os.getuid();directory.chmod(0o700)
fd=os.open(directory/'authorized_keys',os.O_RDWR|os.O_APPEND|os.O_CREAT|os.O_NOFOLLOW,0o600)
try:
 fcntl.flock(fd,fcntl.LOCK_EX);info=os.fstat(fd);assert stat.S_ISREG(info.st_mode) and info.st_uid==os.getuid() and info.st_size<1048576
 old=os.read(fd,info.st_size).decode();kind,blob,_=PUBLIC.split();present=False
 for line in old.splitlines():
  fields=line.split()
  if not line.lstrip().startswith('#') and any(fields[i]==kind and fields[i+1]==blob for i in range(len(fields)-1)):present=True
 if not present:
  text=('' if not old or old.endswith('\n') else '\n')+'no-agent-forwarding,no-port-forwarding,no-X11-forwarding,no-pty '+PUBLIC+'\n'
  assert os.write(fd,text.encode())==len(text.encode());os.fsync(fd)
 os.fchmod(fd,0o600)
finally:os.close(fd)
print(json.dumps(dict(node=NODE,status='PASS',key_added=not present,npu_test_run=False)))
'''


def main(args):
    work=Path.cwd()/'seed-ssh-completion';transport=PodTransport(args,work)
    discovered=transport.call(0,"ACTION='discover'\n"+QUERY,100,'discover-existing-key')
    assert discovered.get('status')=='PASS','SEED_IDENTITY_NOT_VERIFIED'
    def verify():
        return transport.call(0,"ACTION='verify'\nIDENTITY="+repr(discovered['identity_file'])+'\nFINGERPRINT='+repr(discovered['fingerprint'])+'\n'+QUERY,45,'verify-existing-key')
    checked=verify();changes=[]
    for row in checked.get('nodes',[]):
        if row.get('connected'):continue
        assert row.get('reason')=='AUTHENTICATION_FAILED','SEED_SSH_FAILURE_IS_NOT_MISSING_AUTHORIZATION'
        node=row['node']
        result=transport.call(node,'PUBLIC='+repr(discovered['public_key'])+'\nNODE='+str(node)+'\n'+INSTALL,45,'authorize-seed-key')
        assert result.get('status')=='PASS','SEED_KEY_AUTHORIZATION_FAILED'
        changes.append(dict(node=node,key_added=result['key_added']))
    final=verify() if changes else checked
    report=dict(status='PASS' if final.get('all_connected') else 'FAIL',npu_test_run=False,private_key_exported=False,
                fingerprint=discovered['fingerprint'],authorization_changes=changes,nodes=final.get('nodes',[]))
    (work/'summary.json').write_text(json.dumps(report,indent=2));print(json.dumps(report))
    return 0 if report['status']=='PASS' else 2


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
    raise SystemExit(main(json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))))
