"""Inspect two bounded NPU occupancy samples and process identities; do not signal anything."""
import argparse,json,os,re,shlex,shutil,subprocess
from pathlib import Path
REMOTE=r'''
import concurrent.futures,json,pathlib,re,subprocess,sys,time
proc=pathlib.Path('/proc')
def process(pid):
 try:
  text=(proc/str(pid)/'stat').read_text();words=text.rsplit(') ',1)[1].split()
  return {'pid':pid,'name':text.split(' (',1)[1].rsplit(') ',1)[0],'state':words[0],'ppid':int(words[1]),'pgrp':int(words[2]),'session':int(words[3]),'start':words[19]}
 except (OSError,IndexError,ValueError):return {'pid':pid,'exists':False}
def query(device):
 try:
  r=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=12)
 except (OSError,subprocess.TimeoutExpired) as error:
  return {'device':device,'state':'unknown','error':type(error).__name__}
 if r.returncode:return {'device':device,'state':'unknown'}
 pids=sorted({int(p) for p in re.findall(r'Process id\s*:\s*(\d+)',r.stdout,re.I)})
 valid=re.search(rf'NPU ID\s*:\s*{device}\b',r.stdout) and (pids or 'No process in device' in r.stdout)
 return {'device':device,'state':('busy' if pids else 'idle') if valid else 'unknown','pids':pids}
def sample():
 with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:devices=list(pool.map(query,range(16)))
 pids=sorted({p for d in devices for p in d.get('pids',[])})
 chains=[]
 for pid in pids:
  chain=[];seen=set()
  for _ in range(5):
   if pid<=1 or pid in seen:break
   seen.add(pid);row=process(pid);chain.append(row)
   if 'ppid' not in row:break
   pid=row['ppid']
  chains.append(chain)
 return {'devices':devices,'chains':chains}
first=sample();time.sleep(1);second=sample()
row={'first':first,'second':second}
if len(sys.argv)==3:
 root=pathlib.Path(sys.argv[1]);label=sys.argv[2]
 cleanup=root/(label+'-cleanup.json')
 if cleanup.is_file():
  assert cleanup.stat().st_size<4096
  row['retained_cleanup']=json.loads(cleanup.read_text())
 phase=root/(label+'-phase.txt')
 row['retained_phase']=phase.read_text().strip() if phase.is_file() else None
print(json.dumps(row))
'''
def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',type=Path,required=True);a=json.loads(p.parse_args().args_file.read_text(encoding='utf-8'))
 host=a.get('host','root@90.90.93.188');assert host in ('root@90.90.93.188','root@90.90.93.84','root@90.90.93.184','root@90.90.93.79')
 remote=['python3','-']
 if 'revision' in a:
  revision=a['revision'];attempt=int(a.get('attempt',1));assert re.fullmatch('[0-9a-f]{40}',revision) and 1<=attempt<=99
  percent=float(a.get('percent',32.5));assert percent in (0.0,32.5)
  tag='32p5' if percent==32.5 else '0'
  remote.extend(['/root/ubx-ep16-urma-'+revision[:12],f'bs512-full-nda{tag}-urma-{attempt}'])
 win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe';ssh=str(win) if win.exists() else shutil.which('ssh')
 r=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',host,shlex.join(remote)],input=REMOTE.encode(),capture_output=True,timeout=75)
 Path('urma-ep16-occupancy.green.log').write_bytes(r.stdout+r.stderr);assert r.returncode==0
 row=json.loads(r.stdout)
 if a.get('compact'):
  processes={}
  for chain in row['second']['chains']:
   for p in chain:
    if p['pid'] not in processes:processes[p['pid']]=p
  row={'samples':[{ 'busy':[[d['device'],d.get('pids',[])] for d in row[key]['devices'] if d['state']=='busy'],
    'unknown':[d['device'] for d in row[key]['devices'] if d['state']=='unknown']} for key in ('first','second')],
    'processes':list(processes.values())[:10],'process_count':len(processes),'phase':row.get('retained_phase')}
 text=json.dumps(row,separators=(',',':'));assert not a.get('compact') or len(text.encode())<3000
 print(text)
if __name__=='__main__':main()
