"""One-shot read-only NPU and NIC process occupancy on an explicitly requested UBX server."""
import argparse
import json
from pathlib import Path
import runpy
import subprocess
import sys

REMOTE = '''import concurrent.futures,json,pathlib,re,socket,subprocess,sys
assert socket.gethostname()==sys.argv[2]
out={'read_only':True,'nic_resources':{},'processes':[]}
pids=set()
nics={path.name for path in pathlib.Path('/sys/class/infiniband').iterdir()}
# The checker identifies busy cards; query only these again for their process IDs.
def detail(device):
 r=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=10)
 ids=sorted({int(x) for x in re.findall(r'Process id\\s*:\\s*(\\d+)',r.stdout,re.I)})
 return {'device':device,'exit_code':r.returncode,'pids':ids,'memory_fields':[line.strip()[:160] for line in r.stdout.splitlines() if re.search(r'process.*memory',line,re.I)][:2]}
busy=json.loads(sys.argv[1]);out['busy_device_details']=[]
if busy:
 with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
  out['busy_device_details']=list(pool.map(detail,busy))
 for row in out['busy_device_details']:pids.update(row['pids'])
for kind in ('ctx','qp'):
 r=subprocess.run(['rdma','-j','resource','show',kind],capture_output=True,text=True,timeout=20)
 info={'exit_code':r.returncode,'state':'unknown'}
 if r.returncode==0:
  entries=[]
  def collect(value,inherited=None):
   if isinstance(value,list):
    for child in value:collect(child,inherited)
   elif isinstance(value,dict):
    device=str(value.get('ifname',value.get('dev',inherited))).split('/')[0]
    if device in nics and ('pid' in value or 'res' in value):
     pid=int(value.get('pid',0));entries.append({'nic':device,'pid':pid})
     if pid>0:pids.add(pid)
    for child in value.values():
     if isinstance(child,(list,dict)):collect(child,device)
  collect(json.loads(r.stdout))
  info.update(state='known',entries=len(entries),user_owned=sum(e['pid']>0 for e in entries),pids=sorted({e['pid'] for e in entries if e['pid']>0}))
 out['nic_resources'][kind]=info
for directory in pathlib.Path('/proc').iterdir():
 if not directory.name.isdigit():continue
 try:
  name=(directory/'comm').read_text().strip()
  if not (int(directory.name) in pids or name.startswith('ubx_') or name in ('hccp_service.bi','hccp_service.bin')):continue
  stat=(directory/'stat').read_text().rsplit(') ',1)[1].split()
  row={'pid':int(directory.name),'name':name,'state':stat[0],'ppid':int(stat[1])}
  try:row['exe']=str((directory/'exe').resolve(strict=True));row['cwd']=str((directory/'cwd').resolve(strict=True))
  except OSError:pass
  out['processes'].append(row)
 except (OSError,ValueError,IndexError):continue
assert len(out['processes'])<80
print(json.dumps(out,separators=(',',':')))
'''


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file')
    supplied=parser.parse_args()
    args=json.loads(Path(supplied.args_file).read_text(encoding='utf-8')) if supplied.args_file else {}
    host=args.get('host','root@90.90.93.79')
    assert host in ('root@90.90.93.79','root@90.90.93.184','root@90.90.93.188')
    suffix=host.rsplit('.',1)[1]
    folder=Path(__file__).resolve().parent
    inventory={'version':1,'defaults':{'user':'root','devices':list(range(16)),
               'connect_timeout_seconds':8,'probe_timeout_seconds':35},
               'environments':[{'name':'server'+suffix,'host':host.split('@')[1]}]}
    env=Path('server'+suffix+'-occupancy-env-list.json')
    env.write_text(json.dumps(inventory),encoding='utf-8')
    checked=subprocess.run([sys.executable,str(folder/'npu_status_check.py'),str(env)],capture_output=True,timeout=50)
    Path('server'+suffix+'-occupancy-npu.green.log').write_bytes(checked.stdout+checked.stderr)
    npu=json.loads(checked.stdout)
    remote=runpy.run_path(str(folder/'operator_full_run.py'))['remote']
    busy=[device['id'] for env in npu.get('environments',[]) for device in env['devices'] if device['state']=='busy']
    queried=remote(host,['python3','-I','-',json.dumps(busy),'root-'+suffix],REMOTE.encode(),timeout=75)
    Path('server'+suffix+'-occupancy-nic.green.log').write_bytes(queried.stdout+queried.stderr)
    out={'host':host,'read_only':True,'npu_checker_exit':checked.returncode,
         'npu':npu,'nic_probe_exit':queried.returncode}
    if queried.returncode==0:out['nic_and_processes']=json.loads(queried.stdout)
    result=json.dumps(out,separators=(',',':'))
    assert len(result.encode())<11000
    print(result)


if __name__=='__main__':
    main()
