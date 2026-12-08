"""把已信任的host key和非敏感节点清单放入任务目录，检查主节点现有免密认证。"""
import argparse
import json
import os
from pathlib import Path
import subprocess

from native_ssh_probe import read_credentials
from pod_transport import PodTransport

REMOTE=r'''
import concurrent.futures,json,pathlib,subprocess
root=pathlib.Path('/opt/tilexr-comm-nightly-86d5');ssh=root/'ssh';ssh.mkdir(mode=0o700,exist_ok=True)
(ssh/'known_hosts').write_text(KNOWN);(root/'inventory.json').write_text(json.dumps(INVENTORY,indent=2))
def check(row):
 argv=['ssh','-T','-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','-o','UserKnownHostsFile='+str(ssh/'known_hosts'),
       '-o','ConnectTimeout=5','-o','ConnectionAttempts=1','-o','PreferredAuthentications=publickey',
       '-o','PasswordAuthentication=no','-o','KbdInteractiveAuthentication=no','-p',str(row['port']),row['user']+'@'+row['host'],'true']
 try:
  p=subprocess.run(argv,stdin=subprocess.DEVNULL,capture_output=True,timeout=15)
  return dict(node=row['node'],connected=p.returncode==0,exit_code=p.returncode)
 except subprocess.TimeoutExpired:return dict(node=row['node'],connected=False,timed_out=True)
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(check,INVENTORY['nodes']))
print(json.dumps(dict(node=0,status='OBSERVED',existing_cluster_ssh=all(row['connected'] for row in rows),nodes=rows,npu_test_run=False)))
'''


def main(args):
    work=Path.cwd()/'seed-ssh-inspection';transport=PodTransport(args,work)
    keygen=transport.ssh.with_name('ssh-keygen.exe' if os.name=='nt' else 'ssh-keygen')
    nodes=[];lines=[]
    for node,host in enumerate(transport.hosts):
        user,_,port,allowed=read_credentials(args['credential_file'],host);assert host in allowed
        nodes.append(dict(node=node,host=host,user=user,port=port))
        lookup=host if port==22 else '['+host+']:'+str(port)
        p=subprocess.run([str(keygen),'-F',lookup,'-f',str(transport.known)],capture_output=True,text=True,timeout=10)
        selected=[line for line in p.stdout.splitlines() if line and not line.startswith('#')]
        assert p.returncode==0 and selected,'VERIFIED_HOST_KEY_MISSING'
        lines.extend(selected)
    source='KNOWN='+repr('\n'.join(dict.fromkeys(lines))+'\n')+'\nINVENTORY='+repr({'nodes':nodes})+'\n'+REMOTE
    report=transport.call(0,source,45,'seed-publickey-check')
    (work/'summary.json').write_text(json.dumps(report,indent=2));print(json.dumps(report))
    return 0 if report.get('status')=='OBSERVED' else 2


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
    raise SystemExit(main(json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))))
