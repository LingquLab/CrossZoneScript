"""CPU-only inventory of complete A32/B32/C32 candidate scheduling groups."""
from datetime import datetime,timezone
import json
from pathlib import Path
import sys
sys.path.append(str(Path(__file__).parent.parent/'podc_dataflag_compare'))
from transport import jump

GROUPS={'A32':[53,54,55,56],'B32':[65,66,67,68],'C32':[61,62,63,64]}

HOST=r'''import json,os,pathlib,subprocess
p=subprocess.run(['docker','ps','--format','{{.Names}}'],capture_output=True,text=True,timeout=15);assert p.returncode==0
running=p.stdout.splitlines();out=dict(running_containers=running,candidates=[])
names=[n for n in ['deepep_test','openeuler-vllm-ascend-26.3.0.B063','deepep_test_zzy'] if n in running]
probe='''+repr('''import importlib.metadata as m,json,os,pathlib,sys
cann=pathlib.Path('/usr/local/Ascend/cann-9.3.0.P257');s=os.statvfs('/home/hzy') if pathlib.Path('/home/hzy').exists() else os.statvfs('/')
out=dict(python=sys.version.split()[0],available_bytes=s.f_bavail*s.f_frsize,cann_exists=cann.is_dir(),packages={})
for name in ['torch','torch-npu','tilelang','deep-jit']:
 try:out['packages'][name]=m.version(name)
 except m.PackageNotFoundError:out['packages'][name]=None
try:
 import torch,torch_npu
 out['host_import_without_npu']=not torch.npu.is_initialized()
except Exception as exc:out.update(host_import_without_npu=False,error_type=type(exc).__name__,error=str(exc)[-500:])
print('ENV_RESULT='+json.dumps(out))
''')+'''
for name in names:
 p=subprocess.run(['docker','inspect',name],capture_output=True,text=True,timeout=15);assert p.returncode==0
 item=json.loads(p.stdout)[0]
 if item['HostConfig']['NetworkMode']!='host':continue
 p=subprocess.run(['docker','exec','-i',name,'python3','-B','-'],input=probe,capture_output=True,text=True,timeout=40)
 row=dict(container=name,id=item['Id'],network_mode='host',running=item['State']['Running'])
 if p.returncode==0:
  values=[line[len('ENV_RESULT='):] for line in p.stdout.splitlines() if line.startswith('ENV_RESULT=')]
  assert len(values)==1,'Missing or ambiguous environment result marker'
  row.update(json.loads(values[0]))
 else:row.update(query_failed=True,error_tail=p.stderr[-600:])
 out['candidates'].append(row)
s=os.statvfs('/home/hzy');out['host_available_bytes']=s.f_bavail*s.f_frsize
print(json.dumps(out))
'''


def source():
    hosts=[dict(group=g,host='7.248.102.'+str(n),port=2222 if n==53 else 22) for g,values in GROUPS.items() for n in values]
    return '''from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import json,pathlib,subprocess
receipt=json.loads(pathlib.Path('/home/hzy/test-runs/pr43-m128-smallbs64-20261214/two-hour-campaign-once.json').read_text())
def one(host):
 try:
  p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','-p',str(host['port']),'root@'+host['host'],'python3 -B -'],input=HOST_CODE,capture_output=True,text=True,timeout=125)
  return dict(**host,evidence=json.loads(p.stdout)) if p.returncode==0 else dict(**host,query_failed=True,error_tail=p.stderr[-700:])
 except (ValueError,subprocess.TimeoutExpired) as exc:return dict(**host,query_failed=True,error_type=type(exc).__name__)
with ThreadPoolExecutor(max_workers=12) as pool:nodes=list(pool.map(one,HOSTS_VALUE))
now=datetime.now(timezone.utc)
print(json.dumps(dict(read_only=True,npu_initialized=False,occupancy_checked=False,deadline_utc=receipt['deadline_utc'],remaining_seconds=(datetime.fromisoformat(receipt['deadline_utc'])-now).total_seconds(),observed_at_utc=now.isoformat(),nodes=nodes)))
'''.replace('HOST_CODE',repr(HOST)).replace('HOSTS_VALUE',repr(hosts))


if __name__=='__main__':
    result=jump(source(),150)
    work=Path('D:/7_server_check/crose-zone/podc-m128-mixedpods64-948612e9');work.mkdir(parents=True,exist_ok=True)
    (work/'environment-inventory.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result))
