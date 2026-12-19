# Copyright (c) 2026 TileXR Project.
# 返回短 SSH 错误并只读检查指定长测的报告、属主进程和设备占用，不重启测试。
import argparse
import json
from pathlib import Path
import subprocess

parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
assert args['revision']=='5f16f81befb34e08111852e2a9532929a0f0db4b'
root=Path.cwd()
log=root/'operations-5f16f81befb3/run_port_screen-meta-all-ports-fullmesh-r2/remote-stderr.log'
text=log.read_text(encoding='utf-8',errors='replace') if log.is_file() else ''
assert len(text)<2000
print(json.dumps(dict(stage='port_saved_short_stderr',exists=log.is_file(),stderr=text)),flush=True)
code=r'''import json,os,subprocess
from pathlib import Path
root=Path('/home/ma-user/modelarts/user-job-dir/clock/urma8p-5f16f81befb3')
directory=root/'ports-fullmesh-all-ports-fullmesh-r2'
report=directory/'summary.json';launch=directory/'launch.json'
state=dict(stage='port_screen_saved_state',directory_exists=directory.is_dir(),summary_exists=report.is_file(),launch_exists=launch.is_file())
if report.is_file():
 value=json.loads(report.read_text())
 state['summary']={k:value.get(k) for k in ('status','error','execution_error','functional_check','occupancy_before','occupancy_after','below_baseline')}
 state['sample_count']=len(value.get('samples',[]));state['port_results']=value.get('port_results',[])
ledger=json.loads(launch.read_text()) if launch.is_file() else {}
processes=[]
for rank,pid in enumerate(ledger.get('pids',[])):
 proc=Path('/proc')/str(pid);exists=proc.is_dir();owned=False;status=None
 if exists:
  try:
   argv=(proc/'cmdline').read_bytes().split(b'\0');status=(proc/'stat').read_text().split(') ',1)[1].split()[0]
   owned=bool(argv) and argv[0].decode(errors='replace')==ledger.get('binary') and (proc/'fd/1').resolve()==directory/('rank'+str(rank)+'.log')
  except (OSError,ValueError): pass
 processes.append(dict(rank=rank,pid=pid,exists=exists,owned=owned,state=status))
state['processes']=processes
controllers=[]
for proc in Path('/proc').iterdir():
 if not proc.name.isdigit():continue
 try:
  raw=(proc/'cmdline').read_bytes()
  if str(directory).encode() in raw and b'run_alltoall8_port_check.py' in raw:controllers.append(int(proc.name))
 except OSError:pass
state['controller_pids']=controllers
rank_logs=[]
for rank in range(8):
 path=directory/('rank'+str(rank)+'.log');rows=[];errors=[]
 if path.is_file():
  for line in path.read_text(errors='replace').splitlines():
   try:value=json.loads(line)
   except ValueError:
    if any(w in line.lower() for w in ('fail','error','timeout')):errors.append(line[:500])
    continue
   if isinstance(value,dict) and value.get('rank')==rank:rows.append(value)
 rank_logs.append(dict(rank=rank,exists=path.is_file(),records=rows,error_excerpt=errors[-2:]))
state['rank_logs']=rank_logs
query=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=15)
state['device_query_exit']=query.returncode
state['idle_device_count']=query.stdout.count('No running processes found in NPU') if query.returncode==0 else None
own_log=root/'port-screen-fullmesh-all-ports-fullmesh-r2.log'
state['tool_output']=own_log.read_text(errors='replace')[-2000:] if own_log.is_file() else None
print(json.dumps(state))
'''
key=Path('D:/work/盘古训练关键问题/pem/public_huabei3_fp8.pem');assert key.is_file()
argv=['ssh','-T','-o','BatchMode=yes','-o','IdentitiesOnly=yes','-o','StrictHostKeyChecking=yes','-o','ConnectTimeout=10',
      '-i',str(key),'-p','32532','root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com','python3 -']
result=subprocess.run(argv,input=code,capture_output=True,text=True,timeout=40)
values=[]
for line in result.stdout.splitlines():
 try:value=json.loads(line)
 except ValueError:continue
 if isinstance(value,dict) and value.get('stage')=='port_screen_saved_state':values.append(value)
for value in values:print(json.dumps(value),flush=True)
print(json.dumps(dict(stage='port_readonly_ssh',exit_code=result.returncode,stderr=result.stderr[-1000:] if result.returncode else '',structured_records=len(values))),flush=True)
