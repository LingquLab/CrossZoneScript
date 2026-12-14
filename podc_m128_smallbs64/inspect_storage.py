"""Read-only storage inventory on .58; never deletes or starts NPU work."""
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

sys.path.append(str(Path(__file__).parent.parent / 'podc_dataflag_compare'))
from transport import jump

INVENTORY = r'''import json,os,pathlib,subprocess,time
root=pathlib.Path('/home/hzy/test-runs');began=time.monotonic()
out=dict(read_only=True,root=str(root),exists=root.is_dir(),large_files=[],active_task_references=[])
def statfs(path):
 s=os.statvfs(path);return dict(path=str(path),available_bytes=s.f_bavail*s.f_frsize,total_bytes=s.f_blocks*s.f_frsize,device=os.stat(path).st_dev)
out['filesystems']=[statfs(p) for p in ['/', '/home/hzy'] if pathlib.Path(p).exists()]
if root.is_dir():
 p=subprocess.run(['du','-x','-B1','--max-depth=3',str(root)],capture_output=True,text=True,timeout=50)
 out['du_exit_code']=p.returncode
 sizes=[]
 for line in p.stdout.splitlines():
  size,sep,path=line.partition('\t')
  if sep and size.isdecimal():sizes.append(dict(path=path,allocated_bytes=int(size)))
 out['largest_directories']=sorted(sizes,key=lambda x:x['allocated_bytes'],reverse=True)[:55]
 files=[];visited=0;truncated=False
 for folder,dirs,names in os.walk(root,followlinks=False):
  dirs[:]=[d for d in dirs if not pathlib.Path(folder,d).is_symlink()]
  for name in names:
   visited+=1
   if visited>150000 or time.monotonic()-began>95:truncated=True;break
   path=pathlib.Path(folder,name)
   try:
    s=path.lstat()
    if path.is_symlink() or s.st_size<1024*1024:continue
    suffix=''.join(path.suffixes)
    kind='archive' if suffix.endswith(('.tar.gz','.tgz','.zip','.tar','.json.gz')) else 'compiler_intermediate' if suffix.endswith(('.rel.o','.o','.so')) else 'log' if suffix.endswith(('.log','.txt')) else 'other'
    files.append(dict(path=str(path),bytes=s.st_size,allocated_bytes=s.st_blocks*512,mtime_utc=__import__('datetime').datetime.fromtimestamp(s.st_mtime,__import__('datetime').timezone.utc).isoformat(),device=s.st_dev,inode=s.st_ino,hardlinks=s.st_nlink,kind=kind))
   except OSError:pass
  if truncated:break
 out.update(large_files=sorted(files,key=lambda x:x['allocated_bytes'],reverse=True)[:60],scanned_files=visited,file_scan_truncated=truncated)
references=[];denied=0
for proc in pathlib.Path('/proc').iterdir():
 if not proc.name.isdecimal():continue
 try:
  argv=(proc/'cmdline').read_bytes().decode(errors='replace').split(chr(0))
  paths=sorted({arg for arg in argv if arg.startswith(str(root)+'/')})
  cwd=os.readlink(proc/'cwd')
  if cwd.startswith(str(root)+'/'):paths.append(cwd)
  if paths:references.append(dict(pid=int(proc.name),process=(proc/'comm').read_text().strip(),task_paths=paths[:6]))
 except (FileNotFoundError,ProcessLookupError):pass
 except PermissionError:denied+=1
out.update(active_task_references=references[:35],process_query_denied_count=denied,process_check='argv and cwd only; absence does not prove no open file handles')
print(json.dumps(out))
'''


def main():
    host_code = '''import json,subprocess
out=dict(host='7.248.102.58')
p=subprocess.run(['python3','-B','-'],input=INVENTORY_VALUE,capture_output=True,text=True,timeout=115)
out['host_inventory']=json.loads(p.stdout) if p.returncode==0 else dict(query_failed=True,error_tail=p.stderr[-900:])
p=subprocess.run(['docker','inspect','--format','{{json .Mounts}}','deepep_test'],capture_output=True,text=True,timeout=15)
out['container_mounts']=json.loads(p.stdout) if p.returncode==0 else []
p=subprocess.run(['docker','exec','-i','deepep_test','python3','-B','-'],input=INVENTORY_VALUE,capture_output=True,text=True,timeout=115)
out['container_inventory']=json.loads(p.stdout) if p.returncode==0 else dict(query_failed=True,error_tail=p.stderr[-900:])
print(json.dumps(out))
'''.replace('INVENTORY_VALUE', repr(INVENTORY))
    source = '''import json,subprocess
p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@7.248.102.58','python3 -B -'],input=HOST_VALUE,capture_output=True,text=True,timeout=260)
assert p.returncode==0,p.stderr[-1200:]
print(json.dumps(json.loads(p.stdout)))
'''.replace('HOST_VALUE', repr(host_code))
    out = dict(stage='m128_smallbs58_storage_inventory', read_only=True, files_deleted=0,
               remote_files_written=False, test_relaunched=False, observed_at_utc=datetime.now(timezone.utc).isoformat(),
               evidence=jump(source, 275))
    payload = json.dumps(out)
    assert len(payload.encode()) < 60000
    print(payload)


if __name__ == '__main__':
    main()
