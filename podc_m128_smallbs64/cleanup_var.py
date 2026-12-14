"""Bounded authorized cleanup: old rotated messages/journals and Python bytecode."""
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
sys.path.append(str(Path(__file__).parent.parent/'podc_dataflag_compare'))
from transport import jump

WORK=Path('D:/7_server_check/crose-zone/podc-m128-smallbs64-948612e9')

HOST=r'''import datetime,json,os,pathlib,re,stat,subprocess,time
cutoff=time.time()-7*86400;began=time.monotonic();protected=set();open_files=set();candidates=[];deleted=[];skipped=[]
def free():
 s=os.statvfs('/var');return s.f_bavail*s.f_frsize
out=dict(host='7.248.102.58',stage='cleanup_running',available_before_bytes=free(),retention_days=7)
def protect(value):
 if value.startswith('/var/tmp/'):
  protected.add('/var/tmp/'+value[len('/var/tmp/'):].split('/')[0])
 elif value.startswith('/var/log/'):protected.add(value.rstrip('/'))
p=subprocess.run(['docker','ps','-aq'],capture_output=True,text=True,timeout=15);assert p.returncode==0
if p.stdout.split():
 p=subprocess.run(['docker','inspect',*p.stdout.split()],capture_output=True,text=True,timeout=25);assert p.returncode==0
 for item in json.loads(p.stdout):
  for mount in item.get('Mounts',[]):protect(mount.get('Source',''))
for proc in pathlib.Path('/proc').iterdir():
 if not proc.name.isdecimal():continue
 try:
  protect(os.readlink(proc/'cwd'))
  for arg in (proc/'cmdline').read_bytes().decode(errors='replace').split(chr(0)):protect(arg)
  for fd in (proc/'fd').iterdir():
   try:
    value=os.readlink(fd);open_files.add(value);protect(value)
   except FileNotFoundError:pass
 except (FileNotFoundError,ProcessLookupError):pass
 # Permission failures abort before any deletion, rather than assume files unused.
assert time.monotonic()-began<70,'Process inventory exceeded budget'
def is_protected(path):return any(str(path)==p or str(path).startswith(p+'/') for p in protected)
def consider(path,kind):
 if is_protected(path) or str(path) in open_files or path.resolve()!=path:return
 s=path.lstat()
 if stat.S_ISREG(s.st_mode) and s.st_nlink==1 and s.st_mtime<cutoff:
  if kind=='python_bytecode' and s.st_ctime>=cutoff:return
  candidates.append((path,s,kind))
for p in pathlib.Path('/var/log').iterdir():
 if re.fullmatch(r'messages-\d{8}(?:\.(?:gz|zst|xz|bz2))?',p.name):
  date=datetime.datetime.strptime(p.name[9:17],'%Y%m%d').replace(tzinfo=datetime.timezone.utc).timestamp()
  if date<cutoff:consider(p,'rotated_messages')
visited=0;partial=False;tmp_device=os.stat('/var/tmp').st_dev
for folder,dirs,names in os.walk('/var/tmp',followlinks=False):
 dirs[:]=[d for d in dirs if not pathlib.Path(folder,d).is_symlink() and not is_protected(pathlib.Path(folder,d)) and pathlib.Path(folder,d).stat().st_dev==tmp_device]
 if is_protected(pathlib.Path(folder)):dirs[:]=[];continue
 for name in names:
  visited+=1
  if visited>350000 or time.monotonic()-began>120:partial=True;break
  if pathlib.Path(folder).name=='__pycache__' and name.endswith('.pyc'):
   try:consider(pathlib.Path(folder,name),'python_bytecode')
   except FileNotFoundError:pass
 if partial:break
assert len(candidates)<=20000,'Candidate cap exceeded'
for path,old,kind in candidates:
 try:
  if is_protected(path) or str(path) in open_files or path.resolve()!=path:continue
  parent=os.open(str(path.parent),os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
  try:
   current=os.stat(path.name,dir_fd=parent,follow_symlinks=False)
   attrs=['st_dev','st_ino','st_mode','st_size','st_mtime_ns','st_ctime_ns','st_nlink']
   if any(getattr(old,k)!=getattr(current,k) for k in attrs):
    skipped.append(dict(path=str(path),reason='changed_since_inventory'));continue
   os.unlink(path.name,dir_fd=parent)
   deleted.append(dict(path=str(path),kind=kind,allocated_bytes=old.st_blocks*512))
  finally:os.close(parent)
 except FileNotFoundError:skipped.append(dict(path=str(path),reason='already_absent'))
p=subprocess.run(['journalctl','--vacuum-time=7d'],capture_output=True,text=True,timeout=60)
out.update(stage='cleanup_complete',deleted_count=len(deleted),deleted_allocated_bytes=sum(r['allocated_bytes'] for r in deleted),
 deleted_by_kind={kind:dict(count=sum(r['kind']==kind for r in deleted),allocated_bytes=sum(r['allocated_bytes'] for r in deleted if r['kind']==kind)) for kind in ['rotated_messages','python_bytecode']},
 deleted_rotated_messages=[r for r in deleted if r['kind']=='rotated_messages'],skipped_count=len(skipped),
 tmp_scan_partial=partial,tmp_scanned_files=visited,protected_paths=sorted(protected),
 journal_vacuum_exit_code=p.returncode,journal_vacuum_tail=(p.stdout+p.stderr)[-1200:],
 available_after_bytes=free(),observed_at_utc=datetime.datetime.now(datetime.timezone.utc).isoformat())
out['available_gain_bytes']=out['available_after_bytes']-out['available_before_bytes']
out['pass_']=p.returncode==0
print(json.dumps(out))
'''

if __name__=='__main__':
    WORK.mkdir(parents=True,exist_ok=True)
    receipt=WORK/'node58-var-cleanup-once.json'
    with receipt.open('x',encoding='utf-8') as stream:
        json.dump(dict(stage='dispatching',observed_at_utc=datetime.now(timezone.utc).isoformat()),stream)
    source='''import json,subprocess
p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@7.248.102.58','python3 -B -'],input=HOST_VALUE,capture_output=True,text=True,timeout=220)
assert p.returncode==0,'Cleanup may be partial; inspect before replay: '+p.stderr[-1200:]
print(json.dumps(json.loads(p.stdout)))
'''.replace('HOST_VALUE',repr(HOST))
    out=jump(source,235)
    receipt.write_text(json.dumps(out,indent=2),encoding='utf-8')
    payload=json.dumps(out);assert len(payload.encode())<58000
    print(payload)
    raise SystemExit(0 if out['pass_'] else 1)
