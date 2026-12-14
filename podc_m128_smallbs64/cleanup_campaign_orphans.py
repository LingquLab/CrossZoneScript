"""Stop only exact-run orphan processes; inspect node58 space without deleting files."""
import json
from pathlib import Path
import sys
import config
from prepare_run import WORK
sys.path.append(str(Path(__file__).parent.parent/'podc_dataflag_compare'))
from transport import jump

RUN='20261214T161042473786Z-m128-bs32-baseline-prestarted'
HOST=r'''import datetime,json,os,pathlib,signal,stat,subprocess,time
root=pathlib.Path(ROOT_VALUE);run=RUN_VALUE
p=subprocess.run(['docker','inspect','--format','{{.State.Pid}}','deepep_test'],capture_output=True,text=True,timeout=15);assert p.returncode==0
namespace=os.readlink('/proc/'+p.stdout.strip()+'/ns/pid')
def own(pid):
 try:
  proc=pathlib.Path('/proc')/str(pid);args=(proc/'cmdline').read_bytes().decode(errors='replace').split(chr(0))
  match=next((name for name in ['worker.py','launch.py','lease.py'] if str(root/name) in args),None)
  if run not in args or not match:return None
  if match!='lease.py' and os.readlink(proc/'ns/pid')!=namespace:return None
  text=(proc/'stat').read_text();tail=text[text.rfind(')')+2:].split()
  return dict(pid=pid,start_ticks=int(tail[19]),entry=match)
 except (OSError,ValueError):return None
identities=[value for proc in pathlib.Path('/proc').iterdir() if proc.name.isdecimal() and (value:=own(int(proc.name)))]
def stop(item,sig):
 current=own(item['pid'])
 if current!=item:return False
 try:
  if hasattr(os,'pidfd_open') and hasattr(signal,'pidfd_send_signal'):
   fd=os.pidfd_open(item['pid'])
   try:
    if own(item['pid'])!=item:return False
    signal.pidfd_send_signal(fd,sig)
   finally:os.close(fd)
  else:os.kill(item['pid'],sig)
  return True
 except ProcessLookupError:return False
terminated=[item['pid'] for item in identities if stop(item,signal.SIGTERM)]
until=time.monotonic()+10
while time.monotonic()<until and any(own(item['pid'])==item for item in identities):time.sleep(.25)
killed=[item['pid'] for item in identities if stop(item,signal.SIGKILL)]
until=time.monotonic()+5
while time.monotonic()<until and any(own(item['pid'])==item for item in identities):time.sleep(.25)
remaining=[value for proc in pathlib.Path('/proc').iterdir() if proc.name.isdecimal() and (value:=own(int(proc.name)))]
s=os.statvfs('/home/hzy')
out=dict(run_id=run,matched=identities,term_signalled_pids=terminated,kill_signalled_pids=killed,remaining=remaining,available_bytes=s.f_bavail*s.f_frsize,files_deleted=0)
if NODE_VALUE==1:
 candidates=[]
 for path in pathlib.Path('/var/log').glob('messages-*'):
  s=path.lstat()
  if stat.S_ISREG(s.st_mode) and s.st_size>1024*1024 and not path.is_symlink():candidates.append(dict(path=str(path),bytes=s.st_size,allocated_bytes=s.st_blocks*512,inode=s.st_ino,mtime_ns=s.st_mtime_ns,mtime_utc=datetime.datetime.fromtimestamp(s.st_mtime,datetime.timezone.utc).isoformat()))
 out['rotated_message_candidates']=sorted(candidates,key=lambda row:row['bytes'],reverse=True)[:12]
 p=pathlib.Path('/var/log/messages');out['active_messages_bytes']=p.stat().st_size if p.is_file() else None
print(json.dumps(out))
'''

if __name__=='__main__':
    source='''from concurrent.futures import ThreadPoolExecutor
import json,pathlib,subprocess
root=pathlib.Path(ROOT_VALUE);state=json.loads((root/'benchmark-state.json').read_text())
assert state['active_case']['run_id']==RUN_VALUE and state['stage']=='stopped_non_resource_failure'
assert state['active_case']['classification']['kernel_launch_requested'] is False
def one(pair):
 node,host=pair;code=HOST_CODE.replace('ROOT_VALUE',repr(str(root/'runtime'))).replace('RUN_VALUE',repr(RUN_VALUE)).replace('NODE_VALUE',str(node))
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,'python3 -B -'],input=code,capture_output=True,text=True,timeout=55)
 assert p.returncode==0,host+': '+p.stderr[-1000:]
 return dict(host=host,**json.loads(p.stdout))
with ThreadPoolExecutor(max_workers=8) as pool:nodes=list(pool.map(one,enumerate(HOSTS_VALUE)))
print(json.dumps(dict(stage='exact_run_orphan_cleanup',pass_=all(not n['remaining'] for n in nodes),nodes=nodes,test_relaunched=False)))
'''
    # Render outer placeholders before inserting the inner script.
    source=source.replace("root=pathlib.Path(ROOT_VALUE)","root=pathlib.Path("+repr(config.ROOT)+")").replace("==RUN_VALUE", "=="+repr(RUN)).replace("repr(RUN_VALUE)","repr("+repr(RUN)+")").replace('HOSTS_VALUE',repr(config.HOSTS)).replace('HOST_CODE',repr(HOST))
    result=jump(source,85)
    WORK.mkdir(parents=True,exist_ok=True)
    (WORK/'campaign-orphan-cleanup.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result))
    raise SystemExit(0 if result['pass_'] else 1)
