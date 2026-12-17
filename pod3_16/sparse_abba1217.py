"""新版稀疏token-major ABBA性能：重建扩展就绪后等待58/59空闲和主机锁。"""
import argparse
import hashlib
import json
from pathlib import Path,PurePosixPath
import shlex
import sys
import types

HERE=Path(__file__).resolve().parent
sys.path[:0]=[str(HERE),str(HERE.parent/'pod2_32')]
import abba_pushonly as abba
import native_trace
import rank_offset_collect1217 as collector
import tilexr1216_ep16 as driver
from preload_build import OPTS
from sparse_contract1217 import PIN,BATCH,RECIPE,SNAPSHOT,LOCK,sha,once
from sparse_fixture1217 import sources

RECIPE=PurePosixPath(RECIPE.as_posix())
SNAPSHOT=PurePosixPath(SNAPSHOT.as_posix())

OUTPUT=Path('D:/1-code/261209_mega/profiling/1217_pod3_sparse_abba_ep16')
PREVIOUS=Path('D:/1-code/261209_mega/profiling/1217_pod3_rankoffset_retest_ep16/perf-summary.json')


def status():
    program='import json,pathlib\np=pathlib.Path('+repr(str(RECIPE.parent/'reports/perf'))+')\n'
    program+='''def read(name,default):
 q=p/name
 return json.loads(q.read_text()) if q.is_file() else default
s=read('controller-state.json',{});pid=s.get('pid');proc=pathlib.Path('/proc')/str(pid)/'cmdline'
running=isinstance(pid,int) and proc.is_file() and b'/home/cyj/combine32-compare/pod3sparse1217/ep16/recipe/controller1217.py' in proc.read_bytes().split(b'\\0')
idle=read('idle.json',{})
print(json.dumps(dict(stage='SPARSE_ABBA_SAVED_STATUS',controller_state=s,controller_running=running,
 completed=read('progress.json',[]),nodes=read('nodes.json',None),
 last_idle_check={key:idle[key] for key in ('checked_at','ready','candidate_nodes') if key in idle})),flush=True)
'''
    code,rows=driver.relay('python3 -c '+shlex.quote(program),timeout=45,label='sparse-status')
    assert code==0 and len(rows)==1
    return rows[0]


def prepare():
    files=sources();files['sparse_contract1217.py']=(HERE/'sparse_contract1217.py').read_text()
    program='import concurrent.futures as cf,json,pathlib,shlex,subprocess as sp\n'
    program+='files='+repr(files)+'\nopts='+repr(OPTS)+'\nrecipe=pathlib.Path('+repr(str(RECIPE))+')\n'
    program+='''built=json.loads((recipe/'host-build-complete.json').read_text())
assert built['revision']=='433b607cfbc9563b37839cf27f98e1d993003941' and built['nodes']==[58,59] and built['host_extension_rebuilt']
for name,text in files.items():
 path=recipe/name
 assert not path.exists() or path.read_text()==text,'EXISTING_SPARSE_BENCHMARK_DIFFERS'
 path.write_text(text)
report=recipe.parent/'reports/perf';report.mkdir(parents=True,exist_ok=True)
selection=report/'nodes.json'
assert not selection.exists() or json.loads(selection.read_text())==[58,59]
selection.write_text(json.dumps([58,59]))
source='import pathlib\\nrecipe=pathlib.Path('+repr(str(recipe))+')\\nfiles='+repr(files)+'\\n'
source+='for name,text in files.items():\\n path=recipe/name\\n assert not path.exists() or path.read_text()==text\\n path.write_text(text)\\n'
def one(node):
 r=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),'python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())')],input=source,capture_output=True,text=True,timeout=45)
 assert r.returncode==0,'SPARSE_BENCHMARK_TRANSFER_FAILED'
 command=shlex.join(['python3',str(recipe/'rank_offset_host1217.py'),'--node',str(node),'--prepare'])
 r=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),command],stdin=sp.DEVNULL,capture_output=True,text=True,timeout=80)
 (recipe/('test-setup-node'+str(node)+'.log')).write_text(r.stdout+'\\n'+r.stderr)
 rows=[json.loads(line) for line in r.stdout.splitlines() if line.startswith('{')]
 return dict(node=node,exit_code=r.returncode,evidence=rows if len(rows)==1 else [])
with cf.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(one,[58,59]))
print(json.dumps(dict(stage='SPARSE_ABBA_RECIPE_READY',nodes=rows,host_lock='/tmp/megamoe-eight-npu.lock',new_npu_tests=0)),flush=True)
assert all(row['exit_code']==0 and len(row['evidence'])==1 and row['evidence'][0]['stage']=='POD3_RANK_OFFSET_NODE_READY' for row in rows)
'''
    code,rows=driver.relay('python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())'),source=program,timeout=180,label='sparse-prepare')
    (OUTPUT/'test-setup-receipt.json').write_text(json.dumps(rows,indent=2),encoding='utf-8')
    assert code==0 and len(rows)==1


def export(saved,build):
    files=sources();module=types.ModuleType('sparse_abba_common_runtime')
    exec(compile(files['abba_pushonly_common.py'],'abba_pushonly_common.py','exec'),module.__dict__)
    collector.EXPORT_ID_PREFIX='sp2-'
    exporter=(HERE/'rank_offset_node_export1217.py').read_text()
    exporter=once(exporter,'from rank_offset_contract1217 import check_evidence,KERNEL_SHA','from rank_offset_contract1217 import check_evidence')
    exporter=once(exporter,"assert phase=='perf' and identity['binary_before']['sha256']==KERNEL_SHA",
        "assert phase=='perf' and identity['combine_route_stride']==2 and identity['combine_routed_rows']==3072")
    collector.EXPORTER_SOURCE=exporter
    abba.PIN=abba.PRODUCT_HEAD=PIN;abba.PINS={'tokenmajor':PIN};abba.TARGETS={'tokenmajor':SNAPSHOT.name}
    abba.OUTPUT,abba.SUBDIR,abba.REMOTE,abba.collect=OUTPUT,str(RECIPE.relative_to('/home/cyj/combine32-compare')),RECIPE,collector
    abba.summarize=module.summarize
    abba.export(saved,'perf')
    result=json.loads((OUTPUT/'perf-summary.json').read_text(encoding='utf-8'))
    assert result['bench_sha256']==hashlib.sha256(files['abba_pushonly_bench.py'].encode()).hexdigest()
    assert result['nodes']==[58,59] and result['native_revision']==PIN and result['aligned_launches']==160
    assert len({value for group in result['binary_hashes_by_node'].values() for value in group})==1,'SPARSE_BINARY_DIFFERS_BETWEEN_NODES'
    raw=Path(result['raw']);case=raw/'cases'/saved['completed'][0]['case'];ranks,_=native_trace.case_info(case,world_size=16)
    proof=types.ModuleType('sparse_rank_offset_contract_runtime')
    exec(compile(files['rank_offset_contract1217.py'],'rank_offset_contract1217.py','exec'),proof.__dict__)
    sizes=set();offsets=[];hole_checks=0
    for rank,(path,records) in sorted(ranks.items()):
        offset=json.loads(path.with_name(f'rank{rank:02d}-rank-offset.json').read_text())
        proof.check_evidence(offset,rank);sizes.add(offset['workspace_bytes']);offsets.append(offset['local_offset_bytes'])
        identity=json.loads(path.with_name(f'rank{rank:02d}-abba-identity.json').read_text())
        assert identity['extension_sha256']==build['extension_sha256']
        assert identity['combine_route_stride']==2 and identity['combine_bank_rows']==3328
        for row in records:
            if row.get('holes_checked'):assert row['holes_untouched'];hole_checks+=1
    assert sizes=={593496064} and hole_checks==32
    manifest=json.loads((raw/'meta/tokenmajor-build-source.json').read_text())
    assert manifest['extension_sha256']==build['extension_sha256'] and manifest['host_extension_rebuilt']
    result.update(stage='SPARSE_TOKEN_MAJOR_ABBA_PERFORMANCE_COMPLETE',rank_offset_bytes=1024,local_rank_offsets_bytes=offsets,
        workspace_bytes=sizes.pop(),host_lock_path=LOCK,host_extension_rebuilt=True,extension_sha256=build['extension_sha256'],
        memory_only_domain=False,comm_initializer='TileXRCommInitRankWithSharedQpDomain',
        combine_route_stride=2,combine_routed_rows=3072,combine_bank_rows=3328,combine_bank_bytes=3328*5120*2,
        A_target_row='slot * 256 + token',B_target_row='2 * (token * 6 + slot)',warmup_hole_rank_checks=hole_checks,new_profiling_cases=0)
    (OUTPUT/'perf-summary.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    (OUTPUT/'summary.json').write_text(json.dumps({'perf':result},indent=2)+'\n',encoding='utf-8')
    reference=json.loads(PREVIOUS.read_text(encoding='utf-8'))
    assert reference['stage']=='POD3_RANK_OFFSET_ABBA_PERFORMANCE_COMPLETE' and reference['nodes']==[58,59] and reference['rank_offset_bytes']==1024
    comparison=dict(stage='SPARSE_ABBA_COMPARISON_WITH_DENSE_REFERENCE',reference_native_revision=reference['native_revision'],
        current_native_revision=PIN,modes={mode:dict(reference_p50_us=reference['modes'][mode]['p50'],
            sparse_run_p50_us=result['modes'][mode]['p50'],change_percent=100*(result['modes'][mode]['p50']/reference['modes'][mode]['p50']-1)) for mode in 'AB'},
        paired_delta_us=result['paired_delta_us'],paired_delta_percent=result['paired_delta_percent'],blocks_B_slower=result['blocks_b_slower'],
        interpretation='Same-node separate process groups. The new binary, larger physical bank and its initialization differ from the dense reference; within this ABBA run only metadata target rows change.')
    (OUTPUT/'dense-reference-comparison.json').write_text(json.dumps(comparison,indent=2)+'\n',encoding='utf-8')
    with (OUTPUT/'REPORT.md').open('a',encoding='utf-8') as report:
        report.write('\n433b607 sparse layout: A row = slot*256+token; B row = 2*(token*6+slot); global-rank window offset = rank*1024B.\n')
    brief={key:value for key,value in result.items() if key not in ('blocks','round_max_us','per_rank')}
    print(json.dumps(brief,separators=(',',':')),flush=True)
    print(json.dumps(comparison,separators=(',',':')),flush=True)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path)
    args=parser.parse_args();params=json.loads(args.args_file.read_text(encoding='utf-8')) if args.args_file else {}
    assert params in ({},{'phase':'perf'},{'phase':'status'})
    OUTPUT.mkdir(parents=True,exist_ok=True);driver.OUTPUT=OUTPUT
    saved=status()
    if params.get('phase')=='status':return 0
    assert not saved['controller_running'],'SPARSE_CONTROLLER_ALREADY_RUNNING'
    build=json.loads((OUTPUT/'build-complete.json').read_text(encoding='utf-8'))
    assert build['revision']==PIN and build['host_extension_rebuilt'] and build['nodes']==[58,59]
    assert PREVIOUS.is_file()
    if not (OUTPUT/'test-setup-receipt.json').is_file():prepare()
    if not saved['completed']:
        code,_=driver.relay(shlex.join(['python3',str(RECIPE/'controller1217.py'),'--phase','perf']),timeout=3300,label='sparse-perf-run')
        saved=status()
        if code:return code
    export(saved,build);return 0


if __name__=='__main__':raise SystemExit(main())
