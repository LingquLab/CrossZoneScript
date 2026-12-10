"""Stop only processes running the named EP16 candidate; preserve all build and test evidence."""
import argparse,json,os,re,shlex,shutil,subprocess
from pathlib import Path
REMOTE=r'''
import json,os,pathlib,signal,sys,time
root='/root/ubx-ep16-urma-'+sys.argv[1][:12];excluded={os.getpid(),os.getppid()}
def identity(pid):
 try:return pathlib.Path('/proc',str(pid),'stat').read_text().rsplit(') ',1)[1].split()[19]
 except (FileNotFoundError,ProcessLookupError):return None
observed={}
for path in pathlib.Path('/proc').glob('[0-9]*'):
 pid=int(path.name)
 if pid in excluded:continue
 try:
  args=(path/'cmdline').read_bytes().replace(b'\0',b' ').decode(errors='replace')
  cwd=str((path/'cwd').resolve())
 except (OSError,RuntimeError):continue
 if root in args or cwd==root or cwd.startswith(root+'/'):
  stamp=identity(pid)
  if stamp is not None:observed[pid]=stamp
report={'host':sys.argv[2],'candidate':root,'observed':len(observed),'term_sent':0,'kill_sent':0}
for sig,key in ((signal.SIGTERM,'term_sent'),(signal.SIGKILL,'kill_sent')):
 for pid,stamp in observed.items():
  if identity(pid)!=stamp:continue
  try:os.kill(pid,sig);report[key]+=1
  except ProcessLookupError:pass
 for _ in range(10):
  if not any(identity(pid)==stamp for pid,stamp in observed.items()):break
  time.sleep(0.2)
report['observed_still_present']=sum(identity(pid)==stamp for pid,stamp in observed.items())
print(json.dumps(report,separators=(',',':')))
'''
def main():
 parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
 args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'));revision=args['revision']
 assert re.fullmatch('[a-f0-9]{40}',revision)
 host=args['host'];assert host in ('root@90.90.93.184','root@90.90.93.84')
 win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
 ssh=str(win) if win.exists() else shutil.which('ssh')
 result=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',host,
  shlex.join(['python3','-',revision,host])],input=REMOTE.encode(),capture_output=True,timeout=35)
 Path('ep16-stop-candidate.green.log').write_bytes(result.stdout+result.stderr)
 assert result.returncode==0,'candidate stop failed; inspect retained evidence'
 print(json.dumps(json.loads(result.stdout),separators=(',',':')))
if __name__=='__main__':main()
