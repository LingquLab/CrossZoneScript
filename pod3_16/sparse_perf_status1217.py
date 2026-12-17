"""只读检查稀疏 ABBA 等待退出状态、已有用例和本任务进程。"""
import json
from pathlib import Path
import shlex
import sys

HERE=Path(__file__).resolve().parent
sys.path[:0]=[str(HERE),str(HERE.parent/'pod2_32')]
import tilexr1216_ep16 as driver
from preload_build import OPTS

OUTPUT=Path('D:/1-code/261209_mega/profiling/1217_pod3_sparse_abba_ep16')

NODE='''import json,pathlib
root=pathlib.Path('/home/cyj/combine32-compare')
case='sentinel-16p-bs256-pod3sparse1217-tokenmajor-perf-mte'
folder=root/case
active=[]
for entry in pathlib.Path('/proc').iterdir():
 if not entry.name.isdigit():continue
 try:args=(entry/'cmdline').read_bytes().split(b'\\0')
 except (FileNotFoundError,PermissionError,ProcessLookupError):continue
 if any(b'/pod3sparse1217/ep16/recipe/' in value and value.endswith((b'/abba_pushonly_bench.py',b'/rank_offset_entry1217.py',b'/rank_offset_host1217.py')) for value in args):active.append(int(entry.name))
errors=[]
if folder.is_dir():
 for path in sorted(folder.glob('node*/*.log'))[:4]:
  for line in path.read_text(errors='replace').splitlines():
   value=line.strip()
   if value.startswith(('AssertionError:','RuntimeError:','ImportError:','ModuleNotFoundError:','SyntaxError:')) or 'terminated with signal' in value:
    if value[:240] not in errors:errors.append(value[:240])
print(json.dumps(dict(node=node,case_exists=folder.is_dir(),active_task_pids=active,
 rank_record_files=len(list(folder.glob('node*/rank[0-9][0-9].json'))),terminal_errors=errors[:4])),flush=True)
'''

PROGRAM='''import concurrent.futures as cf,json,pathlib,shlex,subprocess as sp
recipe=pathlib.Path('/home/cyj/combine32-compare/pod3sparse1217/ep16/recipe')
report=recipe.parent/'reports/perf'
def read(path,default):
 if not path.is_file():return default
 try:return json.loads(path.read_text())
 except json.JSONDecodeError:return dict(incomplete_write=True)
state=read(report/'controller-state.json',{})
pid=state.get('pid');proc=pathlib.Path('/proc')/str(pid)/'cmdline'
running=isinstance(pid,int) and proc.is_file() and str(recipe/'controller1217.py').encode() in proc.read_bytes().split(b'\\0')
def one(node):
 source='node='+str(node)+'\\n'+node_source
 result=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),'python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())')],
  input=source,capture_output=True,text=True,timeout=35)
 rows=[json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
 assert result.returncode==0 and len(rows)==1,'SPARSE_SAVED_PERF_NODE_STATE_UNAVAILABLE'
 return rows[0]
with cf.ThreadPoolExecutor(max_workers=2) as pool:nodes=list(pool.map(one,[58,59]))
receipts=[]
for path in sorted(report.glob('*-results.json')):
 rows=read(path,[])
 assert isinstance(rows,list)
 receipts.extend({key:row[key] for key in ('node','status','exit_code','process_exit','ranks','host_lock_held') if key in row} for row in rows)
idle=read(report/'idle.json',{})
print(json.dumps(dict(stage='SPARSE_ABBA_SAVED_PERFORMANCE_STATUS',controller_state=state,controller_running=running,
 completed=read(report/'progress.json',[]),complete=read(report/'complete.json',[]),
 last_idle_check={key:idle[key] for key in ('checked_at','ready','candidate_nodes','stable_seconds','reason') if key in idle},
 saved_occupancy=[dict(node=row.get('node'),exit_code=row.get('exit_code'),host_lock_available=row.get('host_lock_available'),
  idle=list(row.get('occupancy',{}).values()).count('idle'),busy=list(row.get('occupancy',{}).values()).count('busy')) for row in idle.get('nodes',[])],
 node_results=receipts,nodes=nodes,new_npu_tests=0,tests_reexecuted=False,processes_stopped=0)),flush=True)
'''


def main():
    driver.OUTPUT=OUTPUT
    program='opts='+repr(OPTS)+'\nnode_source='+repr(NODE)+'\n'+PROGRAM
    code,rows=driver.relay('python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())'),source=program,timeout=80,label='sparse-perf-saved-status')
    assert code==0 and len(rows)==1
    logs=[]
    for path in sorted(OUTPUT.glob('sparse-perf-run-*.log')):
        receipts=[]
        for line in path.read_text(encoding='utf-8',errors='replace').splitlines():
            if not line.startswith('{'):continue
            try:row=json.loads(line)
            except json.JSONDecodeError:continue
            receipts.append({key:row[key] for key in ('stage','phase','error','detail','selected_nodes','occupancy','processes_stopped') if key in row})
        logs.append(dict(name=path.name,events=receipts[-4:]))
    print(json.dumps(dict(stage='SPARSE_ABBA_SAVED_DRIVER_LOGS',logs=logs,new_npu_tests=0)),flush=True)
    return 0


if __name__=='__main__':raise SystemExit(main())
