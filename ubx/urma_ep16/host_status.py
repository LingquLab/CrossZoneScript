"""Read one requested host's identity, versions and serial bounded NPU queries."""
import argparse,json,os,re,shlex,shutil,subprocess
from pathlib import Path

REMOTE=r'''
import json,pathlib,re,socket,subprocess,sys,time
requested=json.loads(sys.argv[1]);rows=[]
for device in requested:
 started=time.monotonic()
 try:
  result=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=30)
  text=result.stdout;pid=sorted({int(value) for value in re.findall(r'Process id\s*:\s*(\d+)',text,re.I)})
  recognized=bool(re.search(r'NPU ID\s*:\s*'+str(device)+r'\b',text)) and bool(pid or 'No process in device' in text)
  rows.append({'device':device,'exit_code':result.returncode,'elapsed_seconds':round(time.monotonic()-started,3),
   'state':('busy' if pid else 'idle') if recognized and result.returncode==0 else 'unknown','pids':pid,
   'error':re.sub(r'[\x00-\x1f\x7f]',' ',result.stderr.strip())[:180]})
 except subprocess.TimeoutExpired:
  rows.append({'device':device,'state':'unknown','error':'npu-smi exceeded 30 seconds','elapsed_seconds':round(time.monotonic()-started,3)})
versions=[]
for name in ('/usr/local/Ascend/driver/version.info','/usr/local/Ascend/cann/version.cfg','/usr/local/Ascend/cann-9.2.T101/x86_64-linux/ascend_toolkit_install.info'):
 path=pathlib.Path(name)
 if path.is_file():
  lines=[line.strip() for line in path.read_text(errors='replace').splitlines() if re.match(r'(?i)^(version|package_name|arch|ascendhal_version)\s*=',line)]
  versions.append({'path':name,'values':lines[:4]})
nics=[]
for index in range(8):
 path=pathlib.Path('/sys/class/infiniband')/('hrn5_'+str(index))/'ports/1/state'
 if path.is_file():nics.append({'nic':index,'state':path.read_text().strip()[:40]})
print(json.dumps({'hostname':socket.gethostname(),'npu_queries':rows,'versions':versions,'nics':nics},separators=(',',':')))
'''

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
 args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
 host=args['host'];devices=args['devices']
 assert host in ('root@90.90.93.84','root@90.90.93.184')
 assert 1<=len(devices)<=2 and all(isinstance(device,int) and 0<=device<16 for device in devices)
 win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe';ssh=str(win) if win.exists() else shutil.which('ssh')
 result=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',host,
  shlex.join(['python3','-',json.dumps(devices)])],input=REMOTE.encode(),capture_output=True,timeout=85)
 Path('urma-ep16-host-status-'+host.rsplit('.',1)[1]+'.green.log').write_bytes(result.stdout+result.stderr)
 assert result.returncode==0,'host query failed; saved green evidence'
 row=json.loads(result.stdout);row['host']=host
 text=json.dumps(row,separators=(',',':'));assert len(text.encode())<3000
 print(text)

if __name__=='__main__':main()
