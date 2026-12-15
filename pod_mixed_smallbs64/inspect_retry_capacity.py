"""CPU-only inventory of alternate whole hosts in Pod C, without deleting files."""
import json
import retry_20261215 as retry
from prepare import WORK,jump

PROBE=r'''import importlib.metadata,json,os,pathlib
pathlib.Path(os.environ['ASCEND_PROCESS_LOG_PATH']).mkdir(parents=True,exist_ok=True)
import torch,torch_npu
assert not torch.npu.is_initialized()
cann=pathlib.Path('/usr/local/Ascend/cann-9.3.0.P257')
print('CAPACITY_RESULT='+json.dumps(dict(python=__import__('platform').python_version(),available_bytes=os.statvfs('/home/hzy').f_bavail*os.statvfs('/home/hzy').f_frsize,cann_exists=(cann/'set_env.sh').is_file() and (cann/'bin/bisheng').is_file(),packages={'torch':importlib.metadata.version('torch'),'torch-npu':importlib.metadata.version('torch-npu')},host_import_without_npu=True)))
'''

def source(hosts=None):
 host='''import json,os,subprocess
p=subprocess.run(['docker','inspect','deepep_test'],capture_output=True,text=True,timeout=12);assert p.returncode==0,p.stderr[-700:]
item=json.loads(p.stdout)[0];assert item['State']['Running']
p=subprocess.run(['docker','exec','-e','TMPDIR=/dev/shm','-e','ASCEND_PROCESS_LOG_PATH=/dev/shm/megamoe-import-probe-948612e9','deepep_test','bash','-c','. /usr/local/Ascend/cann-9.3.0.P257/set_env.sh >/dev/null 2>&1 && exec python3 -B -c "$1"','cpu-inventory',PROBE_VALUE],capture_output=True,text=True,timeout=30);assert p.returncode==0,p.stderr[-1800:]
rows=[json.loads(line[len('CAPACITY_RESULT='):]) for line in p.stdout.splitlines() if line.startswith('CAPACITY_RESULT=')];assert len(rows)==1,'CPU completion marker missing; stdout: '+p.stdout[-1400:]
row=dict(rows[0],container='deepep_test',id=item['Id'],running=item['State']['Running'],network_mode=item['HostConfig']['NetworkMode'])
print(json.dumps(dict(candidates=[row],host_available_bytes=os.statvfs('/home/hzy').f_bavail*os.statvfs('/home/hzy').f_frsize)))
'''.replace('PROBE_VALUE',repr(PROBE))
 return '''from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import json,subprocess
def one(host):
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,'python3 -B -'],input=HOST_CODE,capture_output=True,text=True,timeout=50)
 if p.returncode:return dict(host=host,query_failed=True,error=p.stderr[-2200:])
 return dict(host=host,evidence=json.loads(p.stdout))
with ThreadPoolExecutor(max_workers=5) as pool:nodes=list(pool.map(one,HOSTS_VALUE))
print(json.dumps(dict(read_only=True,npu_initialized=False,occupancy_checked=False,files_deleted=0,observed_at_utc=datetime.now(timezone.utc).isoformat(),nodes=nodes)))
'''.replace('HOST_CODE',repr(host)).replace('HOSTS_VALUE',repr(hosts or ['7.248.102.'+str(n) for n in [57,59,60,61,64]]))

if __name__=='__main__':
 result=jump(source(),70)
 (WORK/'capacity-inventory.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
 print(json.dumps(result))
