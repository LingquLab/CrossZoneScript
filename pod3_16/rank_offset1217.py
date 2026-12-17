"""在原58/59、相同ABBA与kernel上，仅加入每rank 1KiB逻辑窗口偏移后测性能。"""
import argparse
import json
from pathlib import Path,PurePosixPath
import shlex
import sys

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent/'pod2_32'));sys.path.insert(0,str(HERE))
import abba_pushonly as abba
import native_trace
import tilexr1216_ep16 as driver
import rank_offset_collect1217
from rank_offset_contract1217 import BATCH,CASE,LOCK,KERNEL_SHA,RECIPE,BENCH_SHA,check_evidence,controller_source,node_source
from preload_build import OPTS

OUTPUT=Path('D:/1-code/261209_mega/profiling/1217_pod3_rankoffset_abba_ep16')
REMOTE=PurePosixPath(RECIPE)


def progress():
    program='import json,pathlib\np=pathlib.Path('+repr(str(REMOTE.parent/'reports/perf'))+')\n'
    program+='''def read(name,default):
 q=p/name
 return json.loads(q.read_text()) if q.is_file() else default
s=read('controller-state.json',{});pid=s.get('pid');proc=pathlib.Path('/proc')/str(pid)/'cmdline'
running=isinstance(pid,int) and proc.is_file() and b'/pod3rankoffset1217/ep16/recipe/controller1217.py' in proc.read_bytes()
idle=read('idle.json',{})
print(json.dumps(dict(stage='POD3_RANK_OFFSET_STATE',completed=read('progress.json',[]),nodes=read('nodes.json',None),
 controller_state=s,controller_running=running,last_idle_check={key:idle[key] for key in ('checked_at','ready','candidate_nodes') if key in idle})),flush=True)
'''
    code,rows=driver.relay('python3 -c '+shlex.quote(program),timeout=45,label='saved-state')
    assert code==0 and len(rows)==1
    return rows[0]


def prepare():
    files={name:(HERE/name).read_text() for name in ('rank_offset_contract1217.py','rank_offset_entry1217.py','rank_offset_host1217.py','preflight_check1217.py')}
    files['node_impl1217.py']=node_source((HERE/'node_test1217.py').read_text())
    files['controller1217.py']=controller_source((HERE/'controller1217.py').read_text())
    program='import concurrent.futures as cf,json,pathlib,shlex,subprocess as sp\n'
    program+='files='+repr(files)+'\nopts='+repr(OPTS)+'\nrecipe=pathlib.Path('+repr(str(REMOTE))+')\n'
    program+='''recipe.mkdir(parents=True,exist_ok=True)
for name,text in files.items():
 p=recipe/name
 assert not p.exists() or p.read_text()==text,'EXISTING_RANK_OFFSET_SCRIPT_DIFFERS'
 p.write_text(text)
report=recipe.parent/'reports/perf';report.mkdir(parents=True,exist_ok=True)
selection=report/'nodes.json'
assert not selection.exists() or json.loads(selection.read_text())==[58,59]
selection.write_text(json.dumps([58,59]))
source='import pathlib\\nrecipe=pathlib.Path('+repr(str(recipe))+')\\nfiles='+repr(files)+'\\nrecipe.mkdir(parents=True,exist_ok=True)\\n'
source+='for name,text in files.items():\\n p=recipe/name\\n assert not p.exists() or p.read_text()==text\\n p.write_text(text)\\n'
def one(node):
 r=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),'python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())')],
  input=source,capture_output=True,text=True,timeout=40)
 assert r.returncode==0,'RANK_OFFSET_RECIPE_TRANSFER_FAILED'
 command=shlex.join(['python3',str(recipe/'rank_offset_host1217.py'),'--node',str(node),'--prepare'])
 r=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),command],stdin=sp.DEVNULL,capture_output=True,text=True,timeout=60)
 (recipe/('setup-node'+str(node)+'.log')).write_text(r.stdout+'\\n'+r.stderr)
 rows=[json.loads(line) for line in r.stdout.splitlines() if line.startswith('{')]
 return dict(node=node,exit_code=r.returncode,evidence=rows[-1:] if len(rows)==1 else [])
with cf.ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(one,range(57,65)))
print(json.dumps(dict(stage='POD3_RANK_OFFSET_RECIPE_READY',nodes=rows,fixed_test_nodes=[58,59],host_lock='/tmp/megamoe-eight-npu.lock',new_npu_tests=0)),flush=True)
assert all(row['exit_code']==0 and len(row['evidence'])==1 and row['evidence'][0]['stage']=='POD3_RANK_OFFSET_NODE_READY' for row in rows)
'''
    code,rows=driver.relay('python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())'),source=program,
                          timeout=150,label='prepare')
    (OUTPUT/'setup-receipt.json').write_text(json.dumps(rows,indent=2),encoding='utf-8')
    assert code==0 and len(rows)==1,'RANK_OFFSET_PREPARATION_FAILED'


def export(saved):
    abba.OUTPUT,abba.SUBDIR,abba.REMOTE,abba.collect=OUTPUT,str(REMOTE.relative_to('/home/cyj/combine32-compare')),REMOTE,rank_offset_collect1217
    abba.export(saved,'perf')
    result=json.loads((OUTPUT/'perf-summary.json').read_text(encoding='utf-8'))
    raw=Path(result['raw']);folders=list((raw/'cases').iterdir());assert len(folders)==1
    ranks,_=native_trace.case_info(folders[0],world_size=16)
    sizes=set();offsets=[]
    for rank,(path,_) in sorted(ranks.items()):
        evidence=json.loads(path.with_name(f'rank{rank:02d}-rank-offset.json').read_text())
        check_evidence(evidence,rank);sizes.add(evidence['workspace_bytes']);offsets.append(evidence['local_offset_bytes'])
    assert len(sizes)==1 and result['nodes']==[58,59] and result['bench_sha256']==BENCH_SHA
    assert all(hashes==[KERNEL_SHA] for hashes in result['binary_hashes_by_node'].values())
    result.update(stage='POD3_RANK_OFFSET_ABBA_PERFORMANCE_COMPLETE',rank_offset_bytes=1024,
        local_rank_offsets_bytes=offsets,workspace_bytes=sizes.pop(),underlying_allocation_unchanged=True,
        host_lock_path=LOCK,comm_initializer='TileXRCommInitRankWithSharedQpDomain',memory_only_domain=False,
        offset_implementation='DeepGEMM borrowed logical peer windows; TileXR shared-QP API/library unchanged')
    (OUTPUT/'perf-summary.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    (OUTPUT/'summary.json').write_text(json.dumps({'perf':result},indent=2)+'\n',encoding='utf-8')
    brief={key:value for key,value in result.items() if key not in ('blocks','round_max_us','per_rank')}
    encoded=json.dumps(brief,separators=(',',':'));assert len(encoded.encode())<20000
    print(encoded,flush=True)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path)
    args=parser.parse_args();params=json.loads(args.args_file.read_text(encoding='utf-8')) if args.args_file else {}
    assert set(params)<={'phase'} and params.get('phase','perf') in ('perf','status')
    OUTPUT.mkdir(parents=True,exist_ok=True);driver.OUTPUT=OUTPUT
    if params.get('phase')=='status':progress();return 0
    saved=progress();assert not saved['controller_running'],'RANK_OFFSET_CONTROLLER_ALREADY_RUNNING'
    if not (OUTPUT/'setup-receipt.json').is_file():prepare()
    if not saved['completed']:
        code,_=driver.relay(shlex.join(['python3',str(REMOTE/'controller1217.py'),'--phase','perf']),
                            timeout=3300,label='perf-run')
        saved=progress()
        if code:return code
    export(saved);return 0


if __name__=='__main__':raise SystemExit(main())
