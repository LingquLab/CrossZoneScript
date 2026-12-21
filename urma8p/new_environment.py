# Copyright (c) 2026 TileXR Project.
# 只读核对新作业的入口、八卡占用、拓扑角色和工具；不沿用旧主机的资格结论。
import argparse
import json
from pathlib import Path
import subprocess

parser=argparse.ArgumentParser()
parser.add_argument('--args-file',required=True)
args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
jobs={'5a55207d-e8dd-4581-b653-43a93bb43019':32532,'738a007a-b3ad-4b23-99a3-18e2ae06ef1f':31587,'b842e680-85cf-4dcd-84e1-1d6e514f605f':30851,'447a1b93-5793-4e51-9ee3-e2ed3d0a3af5':30784}
assert args['job_id'] in jobs
ssh_port=jobs[args['job_id']]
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
old_report=candidate/'ports-fullmesh-all-ports-fullmesh-r2/summary.json'
result['previous_port_report_exists']=old_report.is_file()
if old_report.is_file():
 previous=json.loads(old_report.read_text())
 result['previous_port_report']={k:previous.get(k) for k in ('status','functional_check','error','execution_error')}
 result['previous_port_samples']=len(previous.get('samples',[]))
 result['retained_port_samples']=[{k:row[k] for k in ('device','udie','port','role','frame','TX','RX','active_window','start_monotonic','end_monotonic','unit') if k in row} for row in previous.get('samples',[])[:500]]
 result['retained_rank_results']=[]
 for device in range(8):
  path=old_report.parent/('rank'+str(device)+'.log');rows=[]
  if path.is_file() and path.stat().st_size<1024*1024:
   for line in path.read_text(errors='replace').splitlines():
    try:value=json.loads(line)
    except ValueError:continue
    if isinstance(value,dict) and value.get('rank')==device:rows.append(value)
  result['retained_rank_results'].append(dict(rank=device,records=rows))
result['retained_test_reports']=[]
for name in ('ports-fullmesh-jb842-ports-fullmesh','ports-hybrid-jb842-ports-hybrid','ports-fullmesh-j738-ports-fullmesh-r2'):
 path=candidate/name/'summary.json'
 item=dict(case=name,exists=path.is_file())
 if path.is_file() and path.stat().st_size<4*1024*1024:
  value=json.loads(path.read_text())
  item.update(status=value.get('status'),functional_check=value.get('functional_check'),error=value.get('error'),sample_count=len(value.get('samples',[])))
 result['retained_test_reports'].append(item)
processes=[]
for line in query.stdout.splitlines():
 columns=[value.strip() for value in line.split('|')[1:-1]]
 if len(columns)>=4 and columns[0].isdigit() and columns[1].isdigit():
  pid=int(columns[-1]) if columns[-1].isdigit() else int(columns[1])
  processes.append(dict(device=int(columns[0]),driver_pid=int(columns[1]),pid=pid))
result['device_processes']=processes
print(json.dumps(result))
'''
code=code.replace('5a55207d-e8dd-4581-b653-43a93bb43019',args['job_id'])
code=code.replace('qualification-job-5a55207d/attempt.json','qualification-job-'+args['job_id'][:8]+'/attempt.json')
argv=['ssh','-T','-o','BatchMode=yes','-o','IdentitiesOnly=yes','-o','StrictHostKeyChecking=accept-new',
      '-o','ConnectTimeout=10','-o','ConnectionAttempts=1','-i',str(key),'-p',str(ssh_port),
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
