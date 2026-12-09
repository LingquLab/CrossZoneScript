"""Inspect two bounded NPU occupancy samples and process identities; do not signal anything."""
import argparse,json,os,shlex,shutil,subprocess
from pathlib import Path
REMOTE=r'''
import concurrent.futures,json,pathlib,re,subprocess,time
proc=pathlib.Path('/proc')
def process(pid):
 try:
  text=(proc/str(pid)/'stat').read_text();words=text.rsplit(') ',1)[1].split()
  return {'pid':pid,'name':text.split(' (',1)[1].rsplit(') ',1)[0],'state':words[0],'ppid':int(words[1]),'pgrp':int(words[2]),'session':int(words[3]),'start':words[19]}
 except (OSError,IndexError,ValueError):return {'pid':pid,'exists':False}
def query(device):
 r=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=12)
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
print(json.dumps({'first':first,'second':second}))
'''
def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file');p.parse_args()
 win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe';ssh=str(win) if win.exists() else shutil.which('ssh')
 r=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes','root@90.90.93.188',shlex.join(['python3','-'])],input=REMOTE.encode(),capture_output=True,timeout=60)
 Path('urma-ep16-occupancy.green.log').write_bytes(r.stdout+r.stderr);assert r.returncode==0
 print(json.dumps(json.loads(r.stdout),separators=(',',':')))
if __name__=='__main__':main()
