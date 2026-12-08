"""按一次性摘要匹配绿区本地已存凭据，只测试指定节点登录，不导出密码。"""
import argparse
import hashlib
import hmac
import ipaddress
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import uuid

from native_ssh_probe import find_ssh,read_credentials,classify_error


def main(args):
    work=Path.cwd()/'node147-supplied-login';work.mkdir(exist_ok=True)
    if args.get('action')=='status':
        print((work/'summary.json').read_text() if (work/'summary.json').is_file() else '{"status":"NOT_FOUND"}')
        return 0
    target=args['host'];user,_,port,hosts=read_credentials(args['credential_file'],target)
    report=dict(status='FAIL',host=target,npu_test_run=False,remote_mutation=False)
    matches=[]
    for host in sorted(hosts,key=ipaddress.ip_address):
        _,value,_,_=read_credentials(args['credential_file'],host)
        digest=hashlib.sha256((args['nonce']+'\0'+value).encode()).hexdigest()
        if hmac.compare_digest(digest,args['credential_fingerprint']):matches.append(host)
        del value
    if not matches:
        report['reason']='SUPPLIED_CREDENTIAL_NOT_PRESENT_IN_LOCAL_DOCUMENT'
    else:
        source=target if target in matches else matches[0]
        report['local_credential_matched']=True
        report['target_document_entry_matched']=source==target
        ssh=find_ssh();known=Path.home()/'.ssh/known_hosts';assert known.is_file()
        with tempfile.TemporaryDirectory(prefix='ssh-',dir=work) as temp:
            helper=Path(temp)/'askpass.sh'
            helper.write_text('#!/bin/sh\nexec "$MEGAMOE_PYTHON" "$MEGAMOE_ASKPASS_READER" --askpass "$@"\n',newline='\n');helper.chmod(0o700)
            env=dict(os.environ,SSH_ASKPASS=helper.as_posix(),SSH_ASKPASS_REQUIRE='force',DISPLAY='unused:0',
                     MEGAMOE_PYTHON=Path(sys.executable).as_posix(),MEGAMOE_ASKPASS_READER=Path(__file__).with_name('native_ssh_probe.py').as_posix(),
                     MEGAMOE_CREDENTIAL_FILE=args['credential_file'],MEGAMOE_TARGET_HOST=source)
            challenge=uuid.uuid4().hex
            code='import json\nprint(json.dumps({"challenge":'+repr(challenge)+'}))\n'
            command=[str(ssh),'-T','-o','BatchMode=no','-o','StrictHostKeyChecking=yes','-o','UserKnownHostsFile='+known.as_posix(),
                     '-o','ConnectTimeout=10','-o','ConnectionAttempts=1','-o','NumberOfPasswordPrompts=1',
                     '-o','PreferredAuthentications=password','-o','PubkeyAuthentication=no','-p',str(port),user+'@'+target,'python3 -']
            try:
                result=subprocess.run(command,input=code.encode(),capture_output=True,env=env,timeout=35)
                (work/'ssh.log').write_bytes(result.stdout+result.stderr)
                try:passed=result.returncode==0 and json.loads(result.stdout)=={'challenge':challenge}
                except ValueError:passed=False
                report.update(status='CONNECTED' if passed else 'FAIL',exit_code=result.returncode,
                              reason=None if passed else classify_error(result.stderr.decode('utf-8','replace')))
            except subprocess.TimeoutExpired:report['reason']='SSH_TIMEOUT'
    (work/'summary.json').write_text(json.dumps(report,indent=2));print(json.dumps(report))
    return 0 if report['status']=='CONNECTED' else 2


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
    raise SystemExit(main(json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))))
