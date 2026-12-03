"""读取已有绿区 TileXR 源的访问能力和硬件字段，不修改其工作树。"""
import concurrent.futures
import json
import os
from pathlib import Path
import re
import subprocess
import sys


REMOTE = r'''import json,os,pathlib,re,subprocess
root=pathlib.Path('/home/c00996840/ai/ArcVexa')
logs=root/'run/scripts'
env=dict(os.environ,GIT_TERMINAL_PROMPT='0',GCM_INTERACTIVE='never',GIT_SSH_COMMAND='ssh -o BatchMode=yes -o ConnectTimeout=10')
def run(name,args,timeout=35):
    try:
        p=subprocess.run(args,env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=timeout)
        code=p.returncode; text=(p.stdout+p.stderr).decode('utf-8',errors='replace')
    except subprocess.TimeoutExpired:
        code=124; text='timeout'
    except OSError as exc:
        code=127; text=type(exc).__name__
    (logs/(name+'_final.log')).write_text(text,encoding='utf-8')
    return code,text
src=pathlib.Path('/home/c00996840/ai/TileXR')
code,status=run('tilexr-existing-status',['git','-C',str(src),'status','--porcelain'])
obj_code,_=run('tilexr-existing-object',['git','-C',str(src),'cat-file','-e','3ce0285df164abbb52beff5a320ce52452964310^{commit}'])
access_code,access=run('tilexr-existing-origin',['git','-C',str(src),'ls-remote','origin','refs/heads/main'])
match=re.search(r'^([0-9a-f]{40})\s',access,re.M)
board_code,board=run('green-board',['npu-smi','info','-t','board','-i','0'],15)
fields=[line.strip() for line in board.splitlines() if ':' in line and any(key in line.lower() for key in ('chip','soc','product','driver','firmware','version'))][:20]
categories={'authentication':['authentication failed','could not read username','terminal prompts disabled','permission denied','repository not found'],'certificate':['certificate','x509'],'proxy':['proxyconnect','proxy authentication'],'connection':['connection refused','failed to connect','timed out','timeout'],'dns':['could not resolve','no such host']}
print(json.dumps(dict(existing_tilexr_status_exit=code,existing_tilexr_dirty=bool(status.strip()) if code==0 else None,new_revision_available_locally=obj_code==0,origin_access_exit=access_code,origin_main_commit=match[1] if match and access_code==0 else None,origin_error_categories=[name for name,values in categories.items() if any(value in access.lower() for value in values)],board_exit=board_code,board_fields=fields)))
'''


def main():
    base=Path.cwd()
    context=json.loads((base/'arcvexa-green-deploy-context.json').read_text())
    assert context['hosts']==['141.62.19.18','141.62.19.63']
    env=dict(os.environ,GIT_TERMINAL_PROMPT='0',GCM_INTERACTIVE='never')
    with (base/'arcvexa-source-access-windows.log').open('wb') as log:
        try:
            p=subprocess.run(['git','ls-remote','https://github.com/LingquLab/TileXR.git','refs/heads/main'],env=env,
                             stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=log,timeout=40)
            match=re.search(rb'^([0-9a-f]{40})\s',p.stdout,re.M)
            windows=dict(exit_code=p.returncode,main_commit=match[1].decode() if match and p.returncode==0 else None)
        except subprocess.TimeoutExpired:
            windows=dict(exit_code=124,main_commit=None)
    def inspect(host):
        command=[context['ssh'],'-i',context['private_key_path'],'-o','IdentitiesOnly=yes','-o','BatchMode=yes',
                 '-o','ConnectTimeout=15','-o','StrictHostKeyChecking=accept-new','root@'+host,'python3 -']
        with (base/('arcvexa-source-access-'+host+'.log')).open('wb') as log:
            p=subprocess.run(command,input=REMOTE.encode(),stdout=subprocess.PIPE,stderr=log,timeout=150,env=env,check=True)
        return dict(host=host,**json.loads(p.stdout))
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        hosts=list(pool.map(inspect,context['hosts']))
    result=dict(inspection_complete=True,worktrees_modified=False,windows_tilexr_access=windows,hosts=hosts)
    (base/'arcvexa-source-access.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result))


if __name__=='__main__':
    try:
        main()
    except Exception as exc:
        print(json.dumps(dict(stage='source_access',error_type=type(exc).__name__,exit_code=getattr(exc,'returncode',None),logs_saved_locally=True)),file=sys.stderr)
        raise SystemExit(1)
