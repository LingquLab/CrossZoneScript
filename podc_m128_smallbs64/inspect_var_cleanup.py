"""Read-only prerequisite for cleaning /var/tmp and /var/log on node .58."""
import json
from pathlib import Path
import sys
sys.path.append(str(Path(__file__).parent.parent/'podc_dataflag_compare'))
from transport import jump

HOST = r'''import datetime,json,os,pathlib,stat,subprocess,time
now=time.time();out=dict(host='7.248.102.58',read_only=True,files_deleted=0,observed_at_utc=datetime.datetime.now(datetime.timezone.utc).isoformat())
fs=os.statvfs('/var');out['available_bytes']=fs.f_bavail*fs.f_frsize
q=subprocess.run(['docker','ps','-aq'],capture_output=True,text=True,timeout=15);assert q.returncode==0
ids=q.stdout.split();mounts=[]
if ids:
 q=subprocess.run(['docker','inspect',*ids],capture_output=True,text=True,timeout=20);assert q.returncode==0
 for item in json.loads(q.stdout):
  for m in item.get('Mounts',[]):
   source=m.get('Source','')
   if source.startswith('/var/tmp/') or source.startswith('/var/log/'):mounts.append(dict(container=item['Name'],running=item['State']['Running'],source=source,destination=m['Destination']))
out['protected_container_mounts']=mounts;inventories=[];selected={}
for root in ['/var/tmp','/var/log']:
 p=subprocess.run(['du','-x','-B1','--max-depth=2',root],capture_output=True,text=True,timeout=90);assert p.returncode==0
 dirs=[]
 for line in p.stdout.splitlines():
  size,sep,name=line.partition('\t')
  if sep and size.isdecimal():dirs.append(dict(path=name,allocated_bytes=int(size)))
 files=[];visited=0;start=time.monotonic();truncated=False;device=os.stat(root).st_dev
 for folder,subdirs,names in os.walk(root,followlinks=False):
  subdirs[:]=[d for d in subdirs if not pathlib.Path(folder,d).is_symlink() and pathlib.Path(folder,d).stat().st_dev==device]
  for name in names:
   visited+=1
   if visited>200000 or time.monotonic()-start>60:truncated=True;break
   path=pathlib.Path(folder,name)
   try:
    s=path.lstat()
    if not stat.S_ISREG(s.st_mode) or s.st_size<1024*1024:continue
    files.append(dict(path=str(path),bytes=s.st_size,allocated_bytes=s.st_blocks*512,mtime_age_days=round((now-s.st_mtime)/86400,2),ctime_age_days=round((now-s.st_ctime)/86400,2),inode=s.st_ino,device=s.st_dev,hardlinks=s.st_nlink))
   except FileNotFoundError:pass
  if truncated:break
 largest=sorted(files,key=lambda f:f['allocated_bytes'],reverse=True)[:35]
 for f in largest:selected[f['path']]=f
 inventories.append(dict(root=root,directories=sorted(dirs,key=lambda d:d['allocated_bytes'],reverse=True)[:30],largest_files=largest,scanned_files=visited,partial=truncated))
out['inventory']=inventories;open_refs=[];denied=0
for proc in pathlib.Path('/proc').iterdir():
 if not proc.name.isdecimal():continue
 try:
  for fd in (proc/'fd').iterdir():
   try:target=os.readlink(fd)
   except OSError:continue
   if target in selected:open_refs.append(dict(pid=int(proc.name),path=target))
 except FileNotFoundError:pass
 except PermissionError:denied+=1
out.update(selected_open_file_references=open_refs,process_query_denied_count=denied)
p=subprocess.run(['journalctl','--disk-usage'],capture_output=True,text=True,timeout=15)
out['journal_usage']=p.stdout.strip()[:500]
print(json.dumps(out))
'''

if __name__ == '__main__':
    source='''import json,subprocess
p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@7.248.102.58','python3 -B -'],input=HOST_VALUE,capture_output=True,text=True,timeout=350)
assert p.returncode==0,p.stderr[-1200:]
print(json.dumps(json.loads(p.stdout)))
'''.replace('HOST_VALUE',repr(HOST))
    out=jump(source,365);payload=json.dumps(out);assert len(payload.encode())<58000
    print(payload)
