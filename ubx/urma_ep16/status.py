"""Read bounded build and worker evidence for the specified EP16 URMA candidate."""
import argparse,json,os,re,shlex,shutil,subprocess
from pathlib import Path
EVIDENCE=r'''
import collections,json,pathlib,re,sys
root=pathlib.Path(sys.argv[1]);p=root/'build-status.txt';log=root/'build.log'
text=log.read_text(errors='replace') if log.exists() else ''
def compact(line):
 line=re.sub(r'[\x00-\x1f\x7f]',' ',line).replace(str(root),'<run>')
 return re.sub(r'/usr/local/Ascend/[^ :]+/([^/ :]+\.h)',r'<CANN>/\1',line)[:600]
lines=text.splitlines()
error_indices=[i for i,line in enumerate(lines) if re.search(r'error:|fatal error:|CMake Error|undefined reference',line,re.I)]
errors=[compact(lines[i]) for i in error_indices]
context=[]
for i in error_indices[-2:]:
 context.append([compact(line) for line in lines[max(0,i-2):i+4]])
active=collections.Counter()
for item in pathlib.Path('/proc').glob('[0-9]*/cmdline'):
 try:cmd=item.read_bytes().replace(b'\0',b' ').decode(errors='replace')
 except (OSError,ProcessLookupError):continue
 if str(root) not in cmd:continue
 for role in ('cmake --build','bisheng','g++','cc1plus','ubx_dispatch_hardware_ep16','run_dispatch_ep16','ubx_clock_calibrate'):
  if role in cmd:active[role]+=1;break
cases=[]
for phase in root.glob('bs512-*-phase.txt'):
 label=phase.name[:-10];case=root/label
 cases.append({'label':label,'phase':phase.read_text().strip(),'clocks':len(list((case/'clock-calibration').glob('local*.model'))),'workers':len(list(case.glob('rank*/worker.log'))),'summary':(case/'summary.json').exists()})
print(json.dumps({'root_exists':root.exists(),'build':p.read_text().strip() if p.exists() else None,'build_errors':errors[-6:],'log_tail':[compact(line) for line in lines[-16:]],'cann_env_paths':[str(p) for p in pathlib.Path('/usr/local/Ascend').glob('*/set_env.sh')][:12],'error_context':context,'active':dict(active),'cases':cases}))
'''
def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',type=Path,required=True);a=json.loads(p.parse_args().args_file.read_text(encoding='utf-8'))
 rev=a['revision'];assert re.fullmatch('[a-f0-9]{40}',rev)
 root='/root/ubx-ep16-urma-'+rev[:12]
 host=a.get('host','root@90.90.93.188');assert host in ('root@90.90.93.188','root@90.90.93.84','root@90.90.93.184','root@90.90.93.79')
 win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe';ssh=str(win) if win.exists() else shutil.which('ssh')
 r=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',host,shlex.join(['python3','-',root])],input=EVIDENCE.encode(),capture_output=True,timeout=45)
 Path('urma-ep16-status.green.log').write_bytes(r.stdout+r.stderr);assert r.returncode==0
 print(json.dumps(json.loads(r.stdout),separators=(',',':')))
if __name__=='__main__':main()
