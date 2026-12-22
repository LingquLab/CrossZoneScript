"""Foreground, no-NPU SSH probe with durable signal evidence and scoped cleanup."""
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile

PROBE=r'''
import datetime,json,os,signal,sys,time
from pathlib import Path
root=Path(sys.argv[1]);state={'pid':os.getpid(),'ppid':os.getppid(),'ticks':0,'started':time.time()}
state['start_ticks']=Path('/proc/self/stat').read_text().rsplit(') ',1)[1].split()[19]
def save():
 p=root/'probe.next.json';p.write_text(json.dumps(state));p.replace(root/'probe.json')
def stop(signum,frame):
 state['signal']=signum;state['signal_time']=time.time();save();raise SystemExit(128+signum)
for sig in (signal.SIGHUP,signal.SIGTERM,signal.SIGINT,signal.SIGQUIT):signal.signal(sig,stop)
save()
try:
 for i in range(40):
  state['ticks']=i;state['last_tick']=time.time();save()
  print('ALIVE',flush=True);time.sleep(1)
 state['completed']=True;save();print('PROBE_OK',flush=True)
except Exception as exc:
 state['error']=type(exc).__name__;state['error_time']=time.time();save();raise
'''
work=Path(tempfile.mkdtemp(prefix='urma-ssh-signal-green-'));file=work/'probe.py';file.write_bytes(PROBE.encode())
host='root@90.90.93.79';opts=['-o','BatchMode=yes','-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
native=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
ssh=str(native) if native.is_file() else shutil.which('ssh');scp=shutil.which('scp')
assert ssh and scp
setup="import json,tempfile,shutil;from pathlib import Path;r=Path(tempfile.mkdtemp(prefix='urma-ssh-diag79-',dir='/root'));print(json.dumps({'directory':str(r),'strace':shutil.which('strace')}))"
p=subprocess.run([ssh,*opts,host,'python3','-'],input=setup,text=True,capture_output=True,timeout=30)
assert p.returncode==0,'SSH diagnostic setup failed'
config=json.loads(p.stdout);root=config['directory'];assert root.startswith('/root/urma-ssh-diag79-')
p=subprocess.run([scp,*opts,str(file),host+':'+root+'/probe.py'],capture_output=True,timeout=30)
assert p.returncode==0,'probe upload failed'
command=['python3',root+'/probe.py',root]
if config['strace']:command=[config['strace'],'-ff','-tt','-e','trace=none','-e','signal=all','-o',root+'/signals',*command]
result={'read_only_diagnostics':True,'npu_workload_launched':False,'directory':root,'client':'windows_openssh' if native.is_file() else 'default_ssh','strace_available':bool(config['strace'])}
try:
 p=subprocess.run([ssh,*opts,host,shlex.join(command)],capture_output=True,timeout=55)
 result['ssh_exit']=p.returncode;result['alive_messages']=p.stdout.splitlines().count(b'ALIVE');result['completed']=p.returncode==0 and b'PROBE_OK' in p.stdout
 result['ssh_error']=p.stderr.decode(errors='replace')[-400:]
 (work/'ssh.stdout').write_bytes(p.stdout);(work/'ssh.stderr').write_bytes(p.stderr)
except subprocess.TimeoutExpired:result['timeout']=True
READ=r'''
import json,os,signal,sys,time
from pathlib import Path
root=Path(sys.argv[1]);out={};p=root/'probe.json'
if p.is_file():
 d=json.loads(p.read_bytes());out['probe_state']=d;proc=Path('/proc',str(d['pid']))
 if proc.exists():
  try:
   ticks=(proc/'stat').read_text().rsplit(') ',1)[1].split()[19]
   args=(proc/'cmdline').read_bytes()
   if ticks==d['start_ticks'] and str(root/'probe.py').encode() in args:
    os.kill(d['pid'],signal.SIGTERM);out['own_probe_cleanup_sent']=True;time.sleep(1)
  except (ProcessLookupError,FileNotFoundError):pass
out['signal_logs']=[]
for f in sorted(root.glob('signals*'))[:4]:
 lines=f.read_text(errors='replace').splitlines()
 out['signal_logs'].append({'file':f.name,'tail':[v[:220] for v in lines[-8:]]})
print(json.dumps(out,separators=(',',':')))
'''
p=subprocess.run([ssh,*opts,host,'python3','-',root],input=READ,text=True,capture_output=True,timeout=30)
result['inspection_exit']=p.returncode
if p.returncode==0:result['evidence']=json.loads(p.stdout)
else:result['inspection_error']=p.stderr[-300:]
s=json.dumps(result,ensure_ascii=True,separators=(',',':'));assert len(s.encode())<9000
Path('urma-ssh-signal-probe-result.json').write_text(s);print(s)
