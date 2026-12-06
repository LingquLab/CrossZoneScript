"""Enroll the existing green public key only after explicit root SSH authorization."""
import argparse
import json
import logging
from pathlib import Path
import shlex
import subprocess
import sys
import time

from pod_common import connect, credentials

REMOTE = r'''
import fcntl,json,os,pathlib,pwd,stat,sys
request=json.loads(sys.stdin.read(4096))
assert request['action'] in ('add','rollback') and os.geteuid()==0
key=request['key']; parts=key.split()
assert len(parts)==3 and parts[0]=='ssh-ed25519' and parts[2]=='codex-e1cbe846-controller'
root=pathlib.Path(pwd.getpwuid(0).pw_dir)/'.ssh'
root.mkdir(mode=0o700,exist_ok=True)
info=root.lstat()
assert stat.S_ISDIR(info.st_mode) and info.st_uid==0 and not info.st_mode&0o022
path=root/'authorized_keys'
fd=os.open(path,os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600)
with os.fdopen(fd,'r+',encoding='utf-8') as stream:
 fcntl.flock(stream,fcntl.LOCK_EX)
 info=os.fstat(stream.fileno())
 assert info.st_uid==0 and stat.S_ISREG(info.st_mode) and not info.st_mode&0o022 and info.st_size<1048576
 old=stream.read()
 if request['action']=='add':
  added=parts[1] not in old
  if added:
   stream.seek(0,2); stream.write(('' if not old or old.endswith('\n') else '\n')+key+'\n')
  result={'added':added}
 else:
  lines=old.splitlines(keepends=True)
  found=[line for line in lines if line.rstrip('\r\n')==key]
  assert len(found)==1
  stream.seek(0);stream.write(''.join(line for line in lines if line.rstrip('\r\n')!=key));stream.truncate()
  result={'removed_exact_tagged_key':True}
 stream.flush();os.fsync(stream.fileno())
print(json.dumps(result))
'''


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True, type=Path)
    options = json.loads(parser.parse_args().args_file.read_text())
    assert options == {'authorize_root_public_key': True, 'controller': '141.61.54.180'}
    logging.disable(logging.CRITICAL)
    sys.path.insert(0, str(Path.cwd().parent / '9892bfb4-9139-485f-b1c8-82657febd9e8' / 'urma-bench/ssh-deps'))
    hosts, user, _ = credentials()
    assert hosts[0] == options['controller'] and user == 'root'
    identity = Path.home() / '.ssh/id_ed25519'
    public = identity.with_suffix('.pub')
    assert identity.is_file() and public.is_file()
    fields = public.read_text().strip().split()
    assert len(fields) >= 2 and fields[0] == 'ssh-ed25519'
    subprocess.run(['ssh-keygen','-lf',str(public)],capture_output=True,check=True,timeout=10)
    key = ' '.join(fields[:2]) + ' codex-e1cbe846-controller'
    for attempt in range(2):
        try:
            client = connect(0)
            break
        except Exception as exc:
            if type(exc).__name__ != 'AuthenticationException' or attempt:
                raise
            time.sleep(8)
    with client:
        def update(action):
            stdin, out, err = client.exec_command(shlex.join(['python3','-c',REMOTE]),timeout=20)
            stdin.write(json.dumps({'action':action,'key':key}));stdin.flush();stdin.channel.shutdown_write()
            raw, errors = out.read(2048), err.read(2048)
            assert out.channel.recv_exit_status()==0 and not errors
            return json.loads(raw)
        result = update('add')
        ok = False
        try:
            argv = ['ssh','-o','BatchMode=yes','-o','IdentitiesOnly=yes','-o','PreferredAuthentications=publickey',
                    '-o','PasswordAuthentication=no','-o','KbdInteractiveAuthentication=no','-o','StrictHostKeyChecking=yes',
                    '-o','ConnectTimeout=8','-i',str(identity),f'{user}@{hosts[0]}','printf SSH_KEY_ENROLLED_OK']
            checks = []
            for _ in range(2):
                proc = subprocess.run(argv,capture_output=True,text=True,timeout=18)
                checks.append(proc.returncode==0 and proc.stdout.strip()=='SSH_KEY_ENROLLED_OK')
            ok = all(checks)
            print(json.dumps({'key_added':result['added'],'publickey_login_checks':checks,'npu_work_started':False}))
        finally:
            if not ok and result['added']:
                print(json.dumps({'rollback':update('rollback')}))
        assert ok, 'PUBLICKEY_VERIFICATION_FAILED'


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(json.dumps({'status':'FAIL','error_type':type(exc).__name__,'inspect_before_retry':True}))
        raise SystemExit(2)
