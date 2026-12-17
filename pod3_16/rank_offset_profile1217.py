"""接续正在执行的rank-offset性能任务；独立准备并采集一组ABBA trace。"""
import argparse
import json
from pathlib import Path,PurePosixPath
import shlex
import sys

HERE=Path(__file__).resolve().parent
sys.path[:0]=[str(HERE),str(HERE.parent/'pod2_32')]
import abba_pushonly as abba
import native_trace
import rank_offset_collect1217 as collector
import tilexr1216_ep16 as driver
from preload_build import OPTS
from rank_offset_contract1217 import BENCH_SHA,KERNEL_SHA,LOCK,check_evidence,once

BATCH='pod3rankprofile1217'
PROFILE_SHA='b1a131937820ff6ef3cc587122200919dd3a85be3587fc877d39dd65287cfbd3'
REMOTE=PurePosixPath('/home/cyj/combine32-compare')/BATCH/'ep16/recipe'
OUTPUT=Path('D:/1-code/261209_mega/profiling/1217_pod3_rankoffset_abba_ep16/profiling')


def sources():
    contract=once((HERE/'rank_offset_contract1217.py').read_text(),"BATCH='pod3rankoffset1217'","BATCH='"+BATCH+"'")
    contract=once(contract,"BATCH+'-tokenmajor-perf-mte'","BATCH+'-tokenmajor-profile-mte'")
    contract=once(contract,KERNEL_SHA,PROFILE_SHA)
    entry=once((HERE/'rank_offset_entry1217.py').read_text(),"choices=('perf',)","choices=('profile',)")
    host=once((HERE/'rank_offset_host1217.py').read_text(),"config['phase']=='perf'","config['phase']=='profile'")
    node=(HERE/'node_test1217.py').read_text().replace('pod3abba1217',BATCH).replace('63722','63822').replace('2722','2822')
    controller=(HERE/'controller1217.py').read_text().replace('pod3abba1217',BATCH).replace('63722','63822').replace('2722','2822')
    controller=once(controller,"RECIPE/'node_test1217.py'","RECIPE/'rank_offset_host1217.py'")
    idle="set(row['occupancy'].values())=={'idle'}"
    assert controller.count(idle)==2
    controller=controller.replace(idle,idle+" and row.get('host_lock_available',False)")
    before="""        perf=report.parent/'perf'
        passed=json.loads((perf/'complete.json').read_text())
        assert len(passed)==1 and passed[0]['revision']==PIN and passed[0]['ranks']==16
        if immediate:
            measured=json.loads((perf/'performance-measured.json').read_text())
            assert measured['native_revision']==PIN and measured['ranks']==16
        else:assert (perf/'performance-exported.json').is_file(),'EXPORT_PERFORMANCE_BEFORE_PROFILING'
"""
    after="""        perf=ROOT/'pod3rankoffset1217/ep16/reports/perf'
        passed=check_performance_receipt(perf)
"""
    controller=once(controller,before,after)
    controller=once(controller,"    preflight=report.parent/'device-preflight.json'",
        "    preflight=ROOT/'pod3rankoffset1217/ep16/reports/device-preflight.json'\n    assert preflight.is_file(),'PERFORMANCE_PREFLIGHT_REQUIRED'")
    begin=controller.index("if __name__=='__main__':")
    controller=controller[:begin]+'''def check_performance_receipt(report):
    completed=json.loads((report/'complete.json').read_text())
    assert len(completed)==1
    case=completed[0]
    assert case['phase']=='perf' and case['ranks']==16 and case['revision']==PIN and case['nodes']==[58,59]
    assert case['case']=='sentinel-16p-bs256-pod3rankoffset1217-tokenmajor-perf-mte'
    assert json.loads((report/'nodes.json').read_text())==[58,59]
    results=json.loads((report/(case['case']+'-results.json')).read_text())
    assert len(results)==2 and sorted(row['node'] for row in results)==[58,59]
    assert all(row['status']=='PASS' and row['process_exit']==row['exit_code']==0
        and row['rank_offset_rank_checks']==8 and row['rank_offset_bytes']==1024
        and row['host_lock_path']=='/tmp/megamoe-eight-npu.lock' and row['host_lock_held']
        and row['kernel_sha256']=='d1743d4f6f70df45e5cfa4d4fe31182ddce1db3bf10d81c5172df8c17d65592a'
        for row in results)
    return completed


def await_performance():
    report=ROOT/'pod3rankoffset1217/ep16/reports/perf'
    deadline=time.monotonic()+2700
    print(json.dumps(dict(stage='RANK_OFFSET_PROFILE_WAITING_FOR_PERFORMANCE',nodes=[58,59])),flush=True)
    while True:
        path=report/'controller-state.json'
        try:state=json.loads(path.read_text()) if path.is_file() else {}
        except json.JSONDecodeError:
            assert time.monotonic()<deadline,'PERFORMANCE_STATE_UNREADABLE'
            time.sleep(1);continue
        if (report/'complete.json').is_file():
            check_performance_receipt(report)
            print(json.dumps(dict(stage='RANK_OFFSET_PERFORMANCE_SAVED_STARTING_PROFILE',nodes=[58,59])),flush=True)
            return
        assert state.get('status')!='EXITED' or state.get('exit_code')==0,'PERFORMANCE_DID_NOT_COMPLETE'
        assert time.monotonic()<deadline,'PERFORMANCE_WAIT_EXPIRED'
        time.sleep(5)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--phase',choices=('profile',),required=True)
    args=parser.parse_args()
    try:
        await_performance()
        raise SystemExit(execute('profile',immediate=True))
    except Exception as error:
        print(json.dumps(dict(stage='RANK_OFFSET_PROFILE_CONTROLLER_ERROR',error=type(error).__name__,detail=str(error)[:250])),flush=True)
        raise SystemExit(1)
'''
    files={'rank_offset_contract1217.py':contract,'rank_offset_entry1217.py':entry,
        'rank_offset_host1217.py':host,'node_impl1217.py':node,'controller1217.py':controller,
        'preflight_check1217.py':(HERE/'preflight_check1217.py').read_text()}
    for name,text in files.items():compile(text,name,'exec')
    return files


def prepare():
    program='import concurrent.futures as cf,json,pathlib,shlex,subprocess as sp\n'
    program+='files='+repr(sources())+'\nopts='+repr(OPTS)+'\nrecipe=pathlib.Path('+repr(str(REMOTE))+')\n'
    program+='''recipe.mkdir(parents=True,exist_ok=True)
for name,text in files.items():
 p=recipe/name
 assert not p.exists() or p.read_text()==text,'EXISTING_PROFILE_RECIPE_DIFFERS'
 p.write_text(text)
report=recipe.parent/'reports/profile';report.mkdir(parents=True,exist_ok=True)
selection=report/'nodes.json'
assert not selection.exists() or json.loads(selection.read_text())==[58,59]
selection.write_text(json.dumps([58,59]))
source='import pathlib\\nrecipe=pathlib.Path('+repr(str(recipe))+')\\nfiles='+repr(files)+'\\nrecipe.mkdir(parents=True,exist_ok=True)\\n'
source+='for name,text in files.items():\\n p=recipe/name\\n assert not p.exists() or p.read_text()==text\\n p.write_text(text)\\n'
def one(node):
 r=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),'python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())')],
  input=source,capture_output=True,text=True,timeout=40)
 assert r.returncode==0,'PROFILE_RECIPE_TRANSFER_FAILED'
 command=shlex.join(['python3',str(recipe/'rank_offset_host1217.py'),'--node',str(node),'--prepare'])
 r=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),command],stdin=sp.DEVNULL,capture_output=True,text=True,timeout=60)
 (recipe/('setup-node'+str(node)+'.log')).write_text(r.stdout+'\\n'+r.stderr)
 rows=[json.loads(line) for line in r.stdout.splitlines() if line.startswith('{')]
 return dict(node=node,exit_code=r.returncode,evidence=rows if len(rows)==1 else [])
with cf.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(one,[58,59]))
print(json.dumps(dict(stage='RANK_OFFSET_PROFILE_RECIPE_READY',nodes=rows,new_npu_tests=0)),flush=True)
assert all(row['exit_code']==0 and len(row['evidence'])==1 and row['evidence'][0]['stage']=='POD3_RANK_OFFSET_NODE_READY' for row in rows)
'''
    code,rows=driver.relay('python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())'),source=program,timeout=150,label='profile-prepare')
    (OUTPUT/'setup-receipt.json').write_text(json.dumps(rows,indent=2),encoding='utf-8')
    assert code==0 and len(rows)==1


def status():
    program='import json,pathlib\np=pathlib.Path('+repr(str(REMOTE.parent/'reports/profile'))+')\n'
    program+='''def read(name,default):
 f=p/name
 return json.loads(f.read_text()) if f.is_file() else default
s=read('controller-state.json',{});pid=s.get('pid');proc=pathlib.Path('/proc')/str(pid)/'cmdline'
running=isinstance(pid,int) and proc.is_file() and any(name in proc.read_bytes().split(b'\\0') for name in (
 b'/home/cyj/combine32-compare/pod3rankprofile1217/ep16/recipe/controller1217.py',
 b'/home/cyj/combine32-compare/pod3rankprofile1217/ep16/recipe/profile_wait02_controller.py'))
print(json.dumps(dict(stage='RANK_OFFSET_PROFILE_SAVED_STATUS',controller_state=s,controller_running=running,
 completed=read('progress.json',[]),nodes=read('nodes.json',None))),flush=True)
'''
    code,rows=driver.relay('python3 -c '+shlex.quote(program),timeout=45,label='profile-status')
    assert code==0 and len(rows)==1
    return rows[0]


def export(saved):
    # 唯一导出名，避免覆盖此前58/59上保存的ABBA归档。
    collector.EXPORT_ID_PREFIX='rop-'
    collector.EXPORTER_SOURCE=once((HERE/'rank_offset_node_export1217.py').read_text(),"phase=='perf'","phase=='profile'")
    abba.OUTPUT,abba.SUBDIR,abba.REMOTE,abba.collect=OUTPUT,str(REMOTE.relative_to('/home/cyj/combine32-compare')),REMOTE,collector
    abba.export(saved,'profile')
    result=json.loads((OUTPUT/'profile-summary.json').read_text(encoding='utf-8'))
    raw=Path(result['raw']);folders=list((raw/'cases').iterdir());assert len(folders)==1
    ranks,_=native_trace.case_info(folders[0],world_size=16)
    sizes=set();offsets=[]
    for rank,(path,_) in sorted(ranks.items()):
        evidence=json.loads(path.with_name(f'rank{rank:02d}-rank-offset.json').read_text())
        check_evidence(evidence,rank);sizes.add(evidence['workspace_bytes']);offsets.append(evidence['local_offset_bytes'])
    assert len(sizes)==1 and result['nodes']==[58,59] and result['bench_sha256']==BENCH_SHA
    assert all(hashes==[PROFILE_SHA] for hashes in result['binary_hashes_by_node'].values())
    assert result['aligned_launches']==12 and result['bin_files']==result['json_files']==64
    assert len(result['profiling'])==4 and result['profiling_payload_rank_checks']==64
    result.update(stage='POD3_RANK_OFFSET_ABBA_PROFILING_COMPLETE',rank_offset_bytes=1024,
        local_rank_offsets_bytes=offsets,underlying_allocation_unchanged=True,
        workspace_bytes=sizes.pop(),host_lock_path=LOCK,memory_only_domain=False,
        comm_initializer='TileXRCommInitRankWithSharedQpDomain',
        offset_implementation='DeepGEMM borrowed logical peer windows; TileXR shared-QP API/library unchanged')
    (OUTPUT/'profile-summary.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    (OUTPUT/'summary.json').write_text(json.dumps({'profile':result},indent=2)+'\n',encoding='utf-8')
    with (OUTPUT/'REPORT.md').open('a',encoding='utf-8') as report:
        report.write('\nRank-offset profiling: rank * 1024B; same SharedQP library; host lock '+LOCK+'.\n')
    brief={key:value for key,value in result.items() if key not in ('round_max_us','blocks','per_rank')}
    encoded=json.dumps(brief,separators=(',',':'));assert len(encoded.encode())<20000
    print(encoded,flush=True)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path)
    args=parser.parse_args();params=json.loads(args.args_file.read_text(encoding='utf-8')) if args.args_file else {}
    assert params in ({},{'phase':'profile'},{'phase':'status'})
    OUTPUT.mkdir(parents=True,exist_ok=True);driver.OUTPUT=OUTPUT
    saved=status()
    if params.get('phase')=='status':return 0
    assert not saved['controller_running'],'PROFILE_ALREADY_RUNNING'
    if not (OUTPUT/'setup-receipt.json').is_file():prepare()
    if not saved['completed']:
        code,_=driver.relay(shlex.join(['python3',str(REMOTE/'controller1217.py'),'--phase','profile']),timeout=4200,label='profile-run')
        saved=status()
        if code:return code
    export(saved);return 0


if __name__=='__main__':raise SystemExit(main())
