"""只读核对本次offset性能/trace、控制器及导出状态，不启动或重跑NPU测试。"""
import json
from pathlib import Path
import shlex
import sys

HERE=Path(__file__).resolve().parent
sys.path[:0]=[str(HERE),str(HERE.parent/'pod2_32')]
import tilexr1216_ep16 as driver
from preload_build import OPTS

OUTPUT=Path('D:/1-code/261209_mega/profiling/1217_pod3_rankoffset_abba_ep16')

NODE_PROGRAM='''import json,pathlib
root=pathlib.Path('/home/cyj/combine32-compare')
rows=[]
for batch,phase in [('pod3rankoffset1217','perf'),('pod3rankprofile1217','profile')]:
 case='sentinel-16p-bs256-'+batch+'-tokenmajor-'+phase+'-mte'
 folder=root/case/('node'+str(node_rank))
 exit_path=folder/'exit'
 record_files=sorted(folder.glob('rank[0-9][0-9].json'))
 counts=[]
 for file in record_files:
  try:records=json.loads(file.read_text());counts.append(len(records))
  except json.JSONDecodeError:counts.append(None)
 rows.append(dict(phase=phase,case_exists=folder.exists(),exit=exit_path.read_text().strip()[:16] if exit_path.is_file() else None,
  rank_record_files=len(record_files),records_per_rank=counts,rank_offset_files=len(list(folder.glob('rank*-rank-offset.json'))),
  identity_files=len(list(folder.glob('rank*-abba-identity.json'))),trace_arrays=len(list(folder.glob('rank*-phase.npy'))),
  trace_metadata=len(list(folder.glob('rank*-phase.json')))))
archive=root/'artifacts'/('abba1217-perf-export01-node'+str(node)+'.tar.gz')
print(json.dumps(dict(node=node,phases=rows,prior_archive_exists=archive.is_file())),flush=True)
'''

PROGRAM='''import concurrent.futures as cf,json,pathlib,shlex,subprocess as sp
root=pathlib.Path('/home/cyj/combine32-compare')
rows=[]
def read(path,default):
 if not path.is_file():return default
 try:return json.loads(path.read_text())
 except json.JSONDecodeError:return dict(incomplete_json_write=True)
for batch,phase in [('pod3rankoffset1217','perf'),('pod3rankprofile1217','profile')]:
 report=root/batch/'ep16/reports'/phase
 state=read(report/'controller-state.json',{})
 expected=str(root/batch/'ep16/recipe/controller1217.py')
 active=[]
 for proc in pathlib.Path('/proc').iterdir():
  if not proc.name.isdigit():continue
  try:arguments=(proc/'cmdline').read_bytes().split(b'\\0')
  except (FileNotFoundError,PermissionError,ProcessLookupError):continue
  if any(value.encode() in arguments for value in (expected,str(root/batch/'ep16/recipe/profile_wait02_controller.py'))):active.append(int(proc.name))
 complete=read(report/'complete.json',[])
 case='sentinel-16p-bs256-'+batch+'-tokenmajor-'+phase+'-mte'
 results=read(report/(case+'-results.json'),[])
 idle=read(report/'idle.json',{})
 rows.append(dict(phase=phase,controller_state=state,active_controller_pids=active,completed=complete,
  nodes=read(report/'nodes.json',None),node_results=results,
  last_idle_check={key:idle[key] for key in ('checked_at','ready','candidate_nodes') if key in idle}))
def one(node):
 source='node='+str(node)+'\\nnode_rank='+str([58,59].index(node))+'\\n'+node_source
 r=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),'python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())')],
  input=source,capture_output=True,text=True,timeout=30)
 data=[json.loads(line) for line in r.stdout.splitlines() if line.startswith('{')]
 assert r.returncode==0 and len(data)==1,'NODE_SAVED_STATE_UNAVAILABLE'
 return data[0]
with cf.ThreadPoolExecutor(max_workers=2) as pool:nodes=list(pool.map(one,[58,59]))
print(json.dumps(dict(stage='RANK_OFFSET_PERF_PROFILE_SAVED_STATUS',phases=rows,nodes=nodes,new_npu_tests=0,
 tests_reexecuted=False,processes_stopped=0)),flush=True)
'''


def main():
    OUTPUT.mkdir(parents=True,exist_ok=True);driver.OUTPUT=OUTPUT
    program='opts='+repr(OPTS)+'\nnode_source='+repr(NODE_PROGRAM)+'\n'+PROGRAM
    code,rows=driver.relay('python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())'),source=program,timeout=80,label='saved-perf-profile-status')
    assert code==0 and len(rows)==1
    windows=[]
    for folder,phase in ((OUTPUT,'perf'),(OUTPUT/'profiling','profile')):
        summary=folder/(phase+'-summary.json')
        if summary.is_file():
            saved=json.loads(summary.read_text(encoding='utf-8'))
            windows.append(dict(phase=phase,summary_exists=True,stage=saved.get('stage'),modes=saved.get('modes'),raw=saved.get('raw')))
        else:windows.append(dict(phase=phase,summary_exists=False))
        for path in sorted((folder/'raw').glob(phase+'-export*/relay.log')):
            text=path.read_text(encoding='utf-8',errors='replace')
            markers=[word for word in ('EXISTING_ARCHIVE_NOT_OVERWRITTEN','EXISTING_RELAY_ARCHIVE','OFFSET_KERNEL_BINARY_CHANGED',
                'INNER_TEST_NOT_SUCCESSFUL','SHARED_QP_LIBRARY_CHANGED','FileNotFoundError','AssertionError') if word in text]
            windows.append(dict(phase=phase,export_directory=path.parent.name,failure_markers=markers))
    print(json.dumps(dict(stage='RANK_OFFSET_WINDOWS_SAVED_EXPORT_STATUS',phases=windows,new_npu_tests=0)),flush=True)
    (OUTPUT/'saved-perf-profile-status.json').write_text(json.dumps(dict(remote=rows[0],windows=windows),indent=2),encoding='utf-8')
    return 0


if __name__=='__main__':raise SystemExit(main())
