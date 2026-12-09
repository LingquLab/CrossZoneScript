"""Read target .84 CANN, NIC, retained qualification and EP16 occupancy evidence."""
import argparse,json,os,shlex,shutil,subprocess
from pathlib import Path
from occupancy import REMOTE as OCCUPANCY_REMOTE

REMOTE=OCCUPANCY_REMOTE[:OCCUPANCY_REMOTE.index('first=sample();')]+r'''
import hashlib,platform,shutil
def command(argv):
 try:
  result=subprocess.run(argv,capture_output=True,text=True,timeout=15)
  return {'exit_code':result.returncode,'text':(result.stdout+result.stderr)[:6000]}
 except (OSError,subprocess.TimeoutExpired) as error:return {'error':type(error).__name__}
ascend=pathlib.Path('/usr/local/Ascend')
toolkits=[]
for directory in sorted(ascend.glob('*')):
 if directory.is_dir() and ('cann' in directory.name or 'toolkit' in directory.name):
  toolkits.append({'path':str(directory),'resolved':str(directory.resolve()),
   'set_env':str(directory/'set_env.sh') if (directory/'set_env.sh').is_file() else None,
   'children':[p.name for p in sorted(directory.iterdir())][:16]})
versions=[]
for pattern in ('driver/version.info','cann*/version.info','cann*/**/ascend_toolkit_install.info','ascend-toolkit/*/version.info'):
 for file in sorted(ascend.glob(pattern))[:12]:
  if file.is_file():versions.append({'path':str(file),'text':file.read_text(errors='replace')[:1600]})
records=[]
for file in sorted(pathlib.Path('/root').glob('ubx-hccl-qualification/*/record.json'))[:12]:
 data=file.read_bytes();row={'path':str(file),'bytes':len(data),'sha256':hashlib.sha256(data).hexdigest()}
 if len(data)<131072:
  try:
   value=json.loads(data);row['keys']=list(value)[:20]
   row['identity']={k:value[k] for k in ('passed','status','host','devices','cann','driver','identity','environment') if k in value}
  except (ValueError,TypeError):row['invalid_json']=True
 records.append(row)
deps=[]
for file in sorted(pathlib.Path('/root').glob('ubx*/clock-source/.ubx-clock-revision'))[:16]:
 root=file.parent.parent
 deps.append({'root':str(root),'revision':file.read_text().strip(),
   'clock_header':(root/'clock-install/include/tilexr_straggler.h').is_file()})
routes=[str(file) for file in sorted(pathlib.Path('/root').glob('ubx-urma*/*rootinfo.json'))[:16]]
nics=[]
for nic in sorted(pathlib.Path('/sys/class/infiniband').glob('*')):
 ports=[]
 for port in sorted((nic/'ports').glob('*')):
  ports.append({key:(port/key).read_text().strip() for key in ('state','phys_state','rate','link_layer') if (port/key).is_file()})
 nics.append({'name':nic.name,'ports':ports})
first=sample();time.sleep(2);second=sample()
print(json.dumps({'architecture':platform.machine(),'uid':os.getuid() if 'os' in globals() else __import__('os').getuid(),
 'toolkits':toolkits,'versions':versions,'tools':{name:shutil.which(name) for name in ('python3','cmake','g++','mpirun','npu-smi')},
 'npu_list':command(['npu-smi','info','-l']),'npu_info':command(['npu-smi','info']),
 'nics':nics,'qualifications':records,'clock_dependencies':deps,'rootinfo_files':routes,
 'ubx_directories':[p.name for p in sorted(pathlib.Path('/root').glob('ubx*')) if p.is_dir()][:40],
 'first':first,'second':second}))
'''

def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',type=Path,required=True)
 args=json.loads(p.parse_args().args_file.read_text(encoding='utf-8'))
 assert args['host']=='root@90.90.93.84' and args['devices']==list(range(16))
 win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
 ssh=str(win) if win.exists() else shutil.which('ssh')
 result=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=accept-new',
  args['host'],shlex.join(['python3','-'])],input=REMOTE.encode(),capture_output=True,timeout=110)
 Path('urma-ep16-84-preflight.green.log').write_bytes(result.stdout+result.stderr)
 assert result.returncode==0,'preflight failed; retained green log'
 row=json.loads(result.stdout);assert row['uid']==0
 print(json.dumps(row,separators=(',',':')))

if __name__=='__main__':main()
