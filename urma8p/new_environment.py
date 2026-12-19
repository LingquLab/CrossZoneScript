# Copyright (c) 2026 TileXR Project.
# 只读核对新作业的入口、八卡占用、拓扑角色和工具；不沿用旧主机的资格结论。
import argparse
import json
from pathlib import Path
import subprocess

parser=argparse.ArgumentParser()
parser.add_argument('--args-file',required=True)
args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
assert args['job_id']=='5a55207d-e8dd-4581-b653-43a93bb43019'
key=Path('D:/work/盘古训练关键问题/pem/public_huabei3_fp8.pem')
assert key.is_file()
code=r'''import collections,json,platform,shutil,subprocess
from pathlib import Path
query=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=15)
rootinfo=Path('/etc/hccl_rootinfo.json')
result=dict(stage='new_job_preflight',job_id='5a55207d-e8dd-4581-b653-43a93bb43019',hostname=platform.node(),arch=platform.machine(),
 boot_id=Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
 cann=str(Path('/usr/local/Ascend/ascend-toolkit/latest').resolve()),
 device_query_exit=query.returncode,idle_device_count=query.stdout.count('No running processes found in NPU') if query.returncode==0 else None,
 device_rows=[line.strip() for line in query.stdout.splitlines() if 'Ascend950' in line],
 tools={name:shutil.which(name) for name in ('cmake','g++','python3','mpirun','mpicxx','hccn_tool')},rootinfo_exists=rootinfo.is_file())
if rootinfo.is_file():
 document=json.loads(rootinfo.read_text()); ranks=[]
 result['topology_path']=document.get('topo_file_path')
 for rank in document.get('rank_list',[]):
  levels=[]
  for level in rank.get('level_list',[]):
   eids=[dict(port_count=len(a.get('ports',[])),ports=a.get('ports',[]),plane_id=a.get('plane_id')) for a in level.get('rank_addr_list',[]) if a.get('addr_type')=='EID']
   levels.append(dict(net_layer=level.get('net_layer'),net_type=level.get('net_type'),eids=eids))
  ranks.append(dict(device_id=rank.get('device_id'),local_id=rank.get('local_id'),levels=levels))
 result['ranks']=ranks
candidate=Path('/home/ma-user/modelarts/user-job-dir/clock/urma8p-5f16f81befb3')
result['candidate_state']={name:(candidate/name).exists() for name in ('source','candidate.tar.gz','build.log','build-manifest.json','qualification-job-5a55207d/attempt.json')}
print(json.dumps(result))
'''
argv=['ssh','-T','-o','BatchMode=yes','-o','IdentitiesOnly=yes','-o','StrictHostKeyChecking=accept-new',
      '-o','ConnectTimeout=10','-o','ConnectionAttempts=1','-i',str(key),'-p','32532',
      'root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com','python3 -']
result=subprocess.run(argv,input=code,capture_output=True,text=True,timeout=40)
records=[]
for line in result.stdout.splitlines():
    try: value=json.loads(line)
    except ValueError: continue
    if isinstance(value,dict) and value.get('stage')=='new_job_preflight': records.append(value)
for record in records: print(json.dumps(record),flush=True)
print(json.dumps(dict(stage='new_job_ssh',ssh_exit=result.returncode,diagnostic_completed=True,
    error_excerpt=result.stderr[-900:] if result.returncode else '')),flush=True)
assert result.returncode==0 and len(records)==1
