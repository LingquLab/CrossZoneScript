"""暂停性能任务，核对四节点状态；不启动 NPU 测试。"""
import json
from pathlib import Path
import shlex
import subprocess as sp
import sys

from preload_build import base,OPTS
from tilexr_reduce1216 import OUTPUT


def main():
    files={name:Path(__file__).with_name(name).read_text() for name in
           ('node_pause_sentinel_perf.py','node_pause_large.py')}
    for name,source in files.items():compile(source,name,'exec')
    program='import concurrent.futures as cf,json,pathlib,shlex,subprocess as sp,sys\n'
    program+='root=pathlib.Path("/home/cyj/combine32-compare/tilexr1216/correctness/recipe")\nfiles='+repr(files)+'\nopts='+repr(OPTS)+'\n'
    program+='''root.mkdir(parents=True,exist_ok=True)
for name,source in files.items():(root/name).write_text(source)
sys.path.insert(0,str(root))
import node_pause_sentinel_perf
coordinator=node_pause_sentinel_perf.main(True)
def one(node):
 source='import pathlib\\nroot=pathlib.Path('+repr(str(root))+')\\nroot.mkdir(parents=True,exist_ok=True)\\nfiles='+repr(files)+'\\nfor name,text in files.items():(root/name).write_text(text)\\n'
 source+='import sys\\nsys.path.insert(0,str(root))\\nimport node_pause_sentinel_perf,json\\nprint(json.dumps(node_pause_sentinel_perf.main()))\\n'
 result=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),'python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())')],input=source,capture_output=True,text=True,timeout=55)
 rows=[json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
 assert result.returncode==0 and len(rows)==1,'NODE_PAUSE_FAILED_'+str(node)
 return dict(node=node,**rows[0])
with cf.ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(one,(65,66,67,68)))
assert coordinator['task_processes']==0 and all(row['task_processes']==0 for row in rows)
print(json.dumps(dict(stage='SENTINEL_PERFORMANCE_PAUSE_VERIFIED',coordinator=coordinator,nodes=rows)),flush=True)
'''
    compile(program,'<sentinel-perf-pause>','exec')
    result=sp.run([*base(),'python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())')],
        input=program,capture_output=True,text=True,timeout=90)
    log=OUTPUT/'performance-pause.log'
    log.write_text(result.stdout+'\n'+result.stderr,encoding='utf-8')
    rows=[json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
    if result.returncode or len(rows)!=1:
        print('SENTINEL_PERFORMANCE_PAUSE_FAILED: see green performance-pause.log',file=sys.stderr)
        return 1
    (OUTPUT/'PERFORMANCE_PAUSED.json').write_text(json.dumps(rows[0],indent=2),encoding='utf-8')
    print(json.dumps(rows[0],separators=(',',':')),flush=True)
    return 0


if __name__=='__main__':
    raise SystemExit(main())
