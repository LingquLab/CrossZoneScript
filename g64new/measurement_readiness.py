"""Bounded worker/process check and fresh task socket allocation; no device tests."""
from connection import *
from control_fanout import fanout
import base64
code=r'''
from pathlib import Path
import subprocess,json
npu=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=10)
result=dict(npu_code=npu.returncode,idle_cards=npu.stdout.count('No running processes found in NPU'),process_table=npu.stdout[npu.stdout.find('| NPU ID'):][-2600:])
lines=subprocess.check_output(['ss','-lntp'],text=True).splitlines()
result['old_listener']=[line for line in lines if ':29661 ' in line]
p=Path('/proc/1251718/cmdline')
if p.exists():
 fields=p.read_bytes().split(b'\0')
 if Path(fields[0].decode(errors='replace')).name=='alltoall_verify':
  result['observed_listener_process']=dict(pid=1251718,executable=fields[0].decode(errors='replace'),arguments=[f.decode(errors='replace') for f in fields[1:4]])
print('__READINESS__'+json.dumps(result))
'''
rows=fanout(shlex.join(['python3','-c',code]),timeout=25,label='segment-resume-readiness')
result=[dict(node=i,**json.loads(base64.b64decode(row['stdout']).decode().rsplit('__READINESS__',1)[1])) for i,row in enumerate(rows)]
(evidence/'segment-resume-readiness.json').write_text(json.dumps(result,indent=2))
print(json.dumps(dict(nodes=result,all_cards_idle=all(row['idle_cards']==8 for row in result))),flush=True)
# Allocate only endpoint metadata; no listening server or MPI process is launched.
network=json.loads((evidence/'runtime-network.json').read_text())
allocate=r'''
import socket,json
holders=[];ports=[]
for _ in range(3):
 s=socket.socket();s.bind((IP,0));holders.append(s);ports.append(s.getsockname()[1])
print('__ENDPOINTS__'+json.dumps([dict(base=p-61,actual=p) for p in ports]))
for s in holders:s.close()
'''.replace('IP',repr(network['rank0_ip']))
p=cloud(0,shlex.join(['python3','-c',allocate]),timeout=20)
assert p.returncode==0
endpoints=json.loads(p.stdout.decode().rsplit('__ENDPOINTS__',1)[1]);assert all(x['base']+61==x['actual'] and x['base']>0 for x in endpoints)
(evidence/'segment-resume-endpoints.json').write_text(json.dumps(endpoints,indent=2))
print(json.dumps(dict(candidate_endpoints=endpoints,note='Availability at probe time only; recheck before each independent launch, never kill old listener.')))
