"""选择一张空闲卡执行无producer判据实验，性能保持暂停。"""
import json
from pathlib import Path
import shlex
import subprocess as sp
import sys

from preload_build import base,OPTS

OUTPUT=Path('D:/1-code/261209_mega/profiling/1216_sentinel_correctness')


def main():
    files={name:Path(__file__).with_name(name).read_text() for name in
        ('node_sentinel_no_producer.py','sentinel_no_producer.asc')}
    compile(files['node_sentinel_no_producer.py'],'node_sentinel_no_producer.py','exec')
    program='import json,pathlib,shlex,subprocess as sp,sys,time\n'
    program+='files='+repr(files)+'\nopts='+repr(OPTS)+'\n'
    program+='''sys.path.insert(0,'/home/cyj/combine32-compare/recipe')
import controller
assert pathlib.Path('/home/cyj/combine32-compare/tilexr1216/PERFORMANCE.PAUSED').is_file()
selected=None;deadline=time.monotonic()+120
while True:
 states,_=controller.idle()
 candidates=[(row['node'],int(device)) for row in states if row['exit_code']==0 for device,state in row.get('occupancy',{}).items() if state=='idle']
 if candidates:selected=min(candidates);break
 if time.monotonic()>=deadline:break
 time.sleep(min(5,max(0,deadline-time.monotonic())))
if selected is None:
 print(json.dumps(dict(stage='NO_PRODUCER_WAITING_FOR_ONE_IDLE_DEVICE',nodes=states,performance='PAUSED')),flush=True)
 raise SystemExit(0)
node,device=selected
source='import pathlib,subprocess as sp,sys\\nroot=pathlib.Path("/home/cyj/combine32-compare/tilexr1216/correctness/no-producer-v2")\\nroot.mkdir(parents=True,exist_ok=True)\\nfiles='+repr(files)+'\\n'
source+='for name,text in files.items():\\n path=root/name\\n if path.exists():assert path.read_text()==text,"EXISTING_NO_PRODUCER_RECIPE_DIFFERS"\\n else:path.write_text(text)\\n'
source+='raise SystemExit(sp.run([sys.executable,str(root/"node_sentinel_no_producer.py"),"--device",'+repr(str(device))+'],timeout=650).returncode)\\n'
result=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),'python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())')],input=source,capture_output=True,text=True,timeout=680)
rows=[json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
if result.returncode:raise RuntimeError('NO_PRODUCER_NODE_FAILED_'+result.stderr[-1700:])
assert len(rows)==1,'NO_PRODUCER_NODE_RECEIPT_INVALID'
print(json.dumps(dict(node=node,**rows[0])),flush=True)
'''
    compile(program,'<no-producer-coordinator>','exec')
    result=sp.run([*base(),'python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())')],
        input=program,capture_output=True,text=True,timeout=850)
    OUTPUT.mkdir(parents=True,exist_ok=True)
    log=next(OUTPUT/f'no-producer-{index:02d}.log' for index in range(1,1000)
        if not (OUTPUT/f'no-producer-{index:02d}.log').exists())
    log.write_text(result.stdout+'\n'+result.stderr,encoding='utf-8')
    rows=[json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
    for row in rows:print(json.dumps(row,separators=(',',':')),flush=True)
    if result.returncode:
        print('NO_PRODUCER_RELAY_FAILED '+result.stderr[-2200:],file=sys.stderr)
        return result.returncode
    assert len(rows)==1
    if rows[0]['stage']=='NO_PRODUCER_RESULTS':
        (OUTPUT/'no-producer-controls-results.json').write_text(json.dumps(rows[0],indent=2),encoding='utf-8')
    return 0


if __name__=='__main__':
    try:raise SystemExit(main())
    except Exception as error:
        print('NO_PRODUCER_ERROR '+type(error).__name__+': '+str(error)[:2200],file=sys.stderr)
        raise SystemExit(1)
