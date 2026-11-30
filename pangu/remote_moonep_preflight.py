"""Read tools, topology and per-device process occupancy for a bounded MoonEP deployment preflight."""
import concurrent.futures
import importlib.metadata
import json
import os
import pathlib
import re
import shutil
import socket
import subprocess

def command(argv,timeout=12):
 try:
  result=subprocess.run(argv,capture_output=True,text=True,timeout=timeout)
  return {'exit_code':result.returncode,'stdout':result.stdout,'stderr':result.stderr[:300]}
 except (OSError,subprocess.TimeoutExpired) as error:
  return {'exit_code':None,'error':type(error).__name__}
def device(index):
 result=command(['npu-smi','info','-t','proc-mem','-i',str(index)])
 output=result.pop('stdout','')
 if result['exit_code']!=0: state='unknown'
 elif re.search(r'Process id\s*:',output): state='busy'
 elif re.search(r'NPU ID\s*:\s*'+str(index)+r'(?:\s|$)',output): state='idle'
 else: state='unknown'
 return {'device':index,'state':state,'probe_exit_code':result['exit_code']}
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
 devices=list(pool.map(device,range(8)))
versions={}
for package in ('torch','torch_npu','numpy'):
 try: versions[package]=importlib.metadata.version(package)
 except importlib.metadata.PackageNotFoundError: versions[package]=None
interfaces=command(['ip','-j','-4','addr','show','scope','global'])
try:
 interfaces=[{'name':i['ifname'],'addresses':[a['local'] for a in i.get('addr_info',[])]} for i in json.loads(interfaces.get('stdout','[]'))]
except ValueError: interfaces=[]
paths={}
for name in ('/usr/local/Ascend/ascend-toolkit/latest','/usr/local/Ascend/driver/version.info',
             '/sys/class/infiniband','/sys/class/ubcore','/dev/infiniband','/dev/uburma'):
 p=pathlib.Path(name)
 paths[name]={'exists':p.exists(),'resolved':str(p.resolve()) if p.exists() else None}
 if p.is_dir() and name.startswith(('/sys','/dev')): paths[name]['entries']=sorted(x.name for x in p.iterdir())[:24]
 if p.is_file(): paths[name]['version_lines']=p.read_text(errors='replace').splitlines()[:15]
toolkit=pathlib.Path('/usr/local/Ascend/ascend-toolkit/latest')
version_files=[]
for pattern in ('version.cfg','version.info','*/ascend_toolkit_install.info','*/version.info'):
 for p in toolkit.glob(pattern):
  if p.is_file(): version_files.append({'path':str(p),'lines':p.read_text(errors='replace').splitlines()[:12]})
network=command(['hccn_tool','-i','0','-ip','-g']) if shutil.which('hccn_tool') else None
if network and 'stdout' in network: network['stdout']=network['stdout'][:800]
home=pathlib.Path.home()
qualification=[]
validation=home/'tilexr-validation'
if validation.is_dir():
 for p in sorted(validation.glob('*/hccl-result.json'))[-12:]:
  obj=json.loads(p.read_text())
  qualification.append({'path':str(p),'status':obj.get('status'),'mode':obj.get('mode'),'devices':obj.get('devices')})
print(json.dumps({'hostname':socket.gethostname(),'home':str(home),'devices':devices,
 'safe_to_use':all(d['state']=='idle' for d in devices),'versions':versions,'interfaces':interfaces,
 'tools':{name:shutil.which(name) for name in ('python3','cmake','bisheng','ccec','npu-smi','mpirun','ibv_devinfo','urma_admin','hccn_tool')},
 'ascend_home':os.environ.get('ASCEND_HOME_PATH'),'ascend_driver':os.environ.get('ASCEND_DRIVER_PATH'),
 'paths':paths,'toolkit_metadata':version_files[:8],'npu_network_query':network,'qualification_records':qualification,
 'device_work_launched':False}))
