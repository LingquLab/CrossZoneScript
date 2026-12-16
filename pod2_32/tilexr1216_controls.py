"""在旧、新Sentinel上运行相同packet诊断，失败保留，不进入性能采样。"""
import json
from pathlib import Path
import shlex
import subprocess as sp

from preload_build import base, OPTS
from tilexr_reduce1216 import OUTPUT, REMOTE


def main():
    files={name:Path(__file__).with_name(name).read_text(encoding='utf-8') for name in
        ('node_tilexr1216_control.py','node_preload_diagnose.py','node_preload.py')}
    for name,source in files.items():compile(source,name,'exec')
    program='import concurrent.futures as cf,json,pathlib,shlex,subprocess as sp,sys\n'
    program+='recipe='+repr(str(REMOTE))+'\nopts='+repr(OPTS)+'\nfiles='+repr(files)+'\n'
    program+='''sys.path.insert(0,recipe)
import controller
report=pathlib.Path(recipe).parent/'reports/packet-controls'
report.mkdir(parents=True,exist_ok=True)
def setup(node):
 source='import pathlib\\nroot=pathlib.Path('+repr(recipe)+')\\nfiles='+repr(files)+'\\nfor name,text in files.items():(root/name).write_text(text)\\n'
 result=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),'python3 -c "import sys;exec(sys.stdin.read())"'],input=source,capture_output=True,text=True,timeout=35)
 return dict(node=node,exit_code=result.returncode)
with cf.ThreadPoolExecutor(max_workers=4) as pool:ready=list(pool.map(setup,(65,66,67,68)))
assert all(row['exit_code']==0 for row in ready),'CONTROL_RECIPE_TRANSFER_FAILED'
def one(node,kind):
 command='python3 '+recipe+'/node_tilexr1216_control.py --node '+str(node)+' --kind '+kind
 code,out,err=controller.remote(node,command)
 (report/(kind+'-node'+str(node)+'.log')).write_text(out+'\\n'+err)
 rows=[json.loads(line) for line in out.splitlines() if line.startswith('{')]
 assert code==0 and len(rows)==1,'CONTROL_EXECUTION_FAILED_'+str(node)+'_'+out[-350:]
 return rows[0]
for kind in ('oldcontrol','newcontrol'):
 for idle_attempt in range(5):
  states,ready=controller.wait_idle(120,5,report/'idle.json',15)
  if ready or any(row['exit_code'] or 'unknown' in row.get('occupancy',{}).values() for row in states):break
 if not ready:
  print(json.dumps(dict(stage='TILEXR_REDUCE_CONTROL_WAITING',next_kind=kind,nodes=states)),flush=True)
  raise SystemExit(0)
 with cf.ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(lambda node:one(node,kind),(65,66,67,68)))
 assert all(row['temporary_mounts']==0 for row in rows),'CONTROL_MOUNTS_REMAIN'
 print(json.dumps(dict(stage='TILEXR_REDUCE_CONTROL_EVIDENCE',kind=kind,nodes=rows,
  all_pass=all(row['status']=='PASS' for row in rows))),flush=True)
'''
    compile(program,'<packet-control-coordinator>','exec')
    result=sp.run([*base(),'python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())')],
        input=program,capture_output=True,text=True,timeout=1750)
    for number in range(1,100):
        log=OUTPUT/f'packet-controls-{number:02d}.log'
        if not log.exists():
            log.write_text(result.stdout+'\n'+result.stderr,encoding='utf-8');break
    rows=[json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
    for row in rows:print(json.dumps(row,separators=(',',':')),flush=True)
    assert result.returncode==0, 'PACKET_CONTROL_COORDINATOR_FAILED'
    return 0


if __name__=='__main__':
    raise SystemExit(main())
