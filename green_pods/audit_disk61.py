"""Bounded read-only disk audit for .61; no deletion, prune, install or service changes."""
from datetime import datetime,timezone
import json
import os
from pathlib import Path
import shutil
import subprocess

PROBE=r'''from datetime import datetime,timezone
import heapq,json,os,pathlib,shutil,subprocess,time
result=dict(host='7.248.102.61',observed_at_utc=datetime.now(timezone.utc).isoformat(),files_deleted=False,processes_signalled=False)
def command(argv,timeout):
    try:
        p=subprocess.run(argv,capture_output=True,text=True,timeout=timeout)
        return dict(exit_code=p.returncode,stdout=p.stdout,stderr=p.stderr)
    except subprocess.TimeoutExpired as exc:
        def text(s):return s.decode(errors='replace') if isinstance(s,bytes) else s or ''
        return dict(exit_code=None,timed_out=True,stdout=text(exc.stdout),stderr=text(exc.stderr))
def usage(path,timeout):
    p=command(['du','-x','-B1','--max-depth=1',path],timeout)
    rows=[]
    for line in p['stdout'].splitlines():
        parts=line.split('\t',1)
        if len(parts)==2 and parts[0].isdigit():rows.append(dict(bytes=int(parts[0]),path=parts[1]))
    return dict(scope=path,exit_code=p['exit_code'],timed_out=p.get('timed_out',False),directories=sorted(rows,key=lambda v:v['bytes'],reverse=True)[:25])
root=shutil.disk_usage('/home/hzy');result['filesystem_usage']=dict(total_bytes=root.total,used_bytes=root.used,free_bytes=root.free)
p=command(['findmnt','--json','--list','-o','TARGET,SOURCE,FSTYPE','--target','/home/hzy'],5)
result['home_mount']=json.loads(p['stdout']) if p['exit_code']==0 else dict(exit_code=p['exit_code'])
first=usage('/',45);result['root_directories']=first
children=[row for row in first['directories'] if row['path']!='/' and row['bytes']>1024**3][:3]
result['largest_directory_breakdown']=[usage(row['path'],18) for row in children]
# File names and allocated bytes only. Do not traverse another mounted filesystem or read file contents.
root_device=os.stat('/').st_dev;began=time.monotonic();heap=[];seen=0;truncated=False
scopes=[row['path'] for row in children]
for scope in scopes:
    for directory,dirs,files in os.walk(scope,followlinks=False):
        dirs[:]=[d for d in dirs if not os.path.islink(os.path.join(directory,d))]
        kept=[]
        for name in dirs:
            try:
                if os.stat(os.path.join(directory,name),follow_symlinks=False).st_dev==root_device:kept.append(name)
            except OSError:pass
        dirs[:]=kept
        for name in files:
            if time.monotonic()-began>20 or seen>=150000:truncated=True;break
            seen+=1;path=os.path.join(directory,name)
            try:
                stat=os.stat(path,follow_symlinks=False)
                if stat.st_dev!=root_device or not __import__('stat').S_ISREG(stat.st_mode):continue
                allocated=stat.st_blocks*512
                if allocated<100*1024**2:continue
                row=(allocated,path,stat.st_size,int(stat.st_mtime))
                if len(heap)<25:heapq.heappush(heap,row)
                elif row>heap[0]:heapq.heapreplace(heap,row)
            except OSError:pass
        if truncated:break
    if truncated:break
result['large_files']=dict(scopes=scopes,files_examined=seen,truncated=truncated,rows=[dict(allocated_bytes=a,path=p,logical_bytes=s,mtime_epoch=t) for a,p,s,t in sorted(heap,reverse=True)])
known=['/root/.cache','/root/.cache/pip','/root/.cache/torch','/root/.cache/huggingface','/tmp','/var/tmp','/var/log','/var/lib/docker','/home/hzy']
result['cache_and_log_usage']=[usage(p,3) for p in known if pathlib.Path(p).exists()]
if shutil.which('docker'):
    p=command(['docker','system','df','--format','{{json .}}'],10)
    result['docker_disk_usage']=dict(exit_code=p['exit_code'],timed_out=p.get('timed_out',False),rows=p['stdout'].splitlines()[:8])
    p=command(['docker','ps','--format','{{.ID}} {{.Names}} {{.Status}}'],6)
    result['running_containers']=dict(exit_code=p['exit_code'],rows=p['stdout'].splitlines()[:15])
result['deleted_open_files']=[]
# Bound proc-fd enumeration; no process signalling and no open-file reads.
began=time.monotonic();count=0
for proc in pathlib.Path('/proc').iterdir():
    if not proc.name.isdigit():continue
    if time.monotonic()-began>4:break
    try:
        for fd in (proc/'fd').iterdir():
            if time.monotonic()-began>4:break
            try:
                link=os.readlink(fd)
                if link.endswith(' (deleted)'):
                    st=fd.stat()
                    if st.st_size>=100*1024**2:
                        result['deleted_open_files'].append(dict(pid=int(proc.name),path=link,logical_bytes=st.st_size))
                        if len(result['deleted_open_files'])>=15:break
            except OSError:pass
    except OSError:pass
print(json.dumps(result))
'''
BASTION=r'''import json,subprocess
SOURCE=SOURCE_VALUE
p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','UpdateHostKeys=no','-o','ConnectTimeout=8','-o','ProxyCommand=none','-o','ProxyJump=none','-p','22','root@7.248.102.61','python3 -'],input=SOURCE,capture_output=True,text=True,timeout=175)
assert p.returncode==0,p.stderr[-1200:]
r=json.loads(p.stdout);print(json.dumps(r))
'''


def main():
    source=BASTION.replace('SOURCE_VALUE',repr(PROBE));compile(source,'bastion_disk_audit','exec')
    candidate=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe';ssh=str(candidate) if candidate.is_file() else shutil.which('ssh')
    work=Path('D:/7_server_check/crose-zone/podc-disk61-audit-948612e9')/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ');work.mkdir(parents=True,exist_ok=True)
    p=subprocess.run([ssh,'-T','-o','BatchMode=yes','-o','UpdateHostKeys=no','-o','ConnectTimeout=8','-p','8120','root@7.221.134.132','python3 -'],input=source,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=190)
    (work/'stderr.log').write_text(p.stderr,encoding='utf-8');(work/'stdout.json').write_text(p.stdout,encoding='utf-8')
    assert p.returncode==0,'Disk audit failed; see '+str(work)
    result=json.loads(p.stdout);result.update(stage='podc_disk61_readonly_audit_complete',pass_=True,state_path=str(work/'disk-audit.json'))
    Path(result['state_path']).write_text(json.dumps(result,indent=2),encoding='utf-8');print(json.dumps(result))


if __name__=='__main__':main()
