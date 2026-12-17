"""独立复测一次原58/59的1KiB/rank ABBA性能；统一宿主机锁覆盖实际测试。"""
import argparse
import importlib.util
import json
from pathlib import Path,PurePosixPath
import sys
import types

HERE=Path(__file__).resolve().parent
sys.path[:0]=[str(HERE),str(HERE.parent/'pod2_32')]
import rank_offset_collect1217 as collector
from rank_offset_contract1217 import BENCH_SHA,KERNEL_SHA,LOCK,once

BATCH='pod3rankretest1217'
OUTPUT=Path('D:/1-code/261209_mega/profiling/1217_pod3_rankoffset_retest_ep16')
PREVIOUS=Path('D:/1-code/261209_mega/profiling/1217_pod3_rankoffset_abba_ep16/perf-summary.json')


def fixture_sources():
    contract=once((HERE/'rank_offset_contract1217.py').read_text(),"BATCH='pod3rankoffset1217'","BATCH='"+BATCH+"'")
    assert contract.count('63821')==2 and contract.count('2821')==2
    contract=contract.replace('63821','63831').replace('2821','2831')
    controller=once((HERE/'controller1217.py').read_text(),
        'def idle_snapshot(nodes=range(57,65)):','def idle_snapshot(nodes=(58,59)):')
    files={name:(HERE/name).read_text() for name in ('rank_offset_entry1217.py','rank_offset_host1217.py',
        'preflight_check1217.py','node_test1217.py')}
    files.update({'rank_offset_contract1217.py':contract,'controller1217.py':controller})
    for name,text in files.items():compile(text,name,'exec')
    return files


def make_driver():
    source_root=OUTPUT/'recipe-source';source_root.mkdir(parents=True,exist_ok=True)
    for name,text in fixture_sources().items():
        path=source_root/name
        assert not path.exists() or path.read_text(encoding='utf-8')==text,'RETEST_SOURCE_CHANGED'
        path.write_text(text,encoding='utf-8')
    path=source_root/'rank_offset_contract1217.py'
    spec=importlib.util.spec_from_file_location('rank_offset_retest_contract',path)
    contract=importlib.util.module_from_spec(spec);spec.loader.exec_module(contract)
    text=(HERE/'rank_offset1217.py').read_text().replace('pod3rankoffset1217',BATCH)
    text=once(text,'1217_pod3_rankoffset_abba_ep16','1217_pod3_rankoffset_retest_ep16')
    text=once(text,'pool.map(one,range(57,65))','pool.map(one,[58,59])')
    module=types.ModuleType('rank_offset_retest_driver');module.__file__=str(HERE/'rank_offset1217.py')
    exec(compile(text,module.__file__,'exec'),module.__dict__)
    module.HERE=source_root;module.OUTPUT=OUTPUT
    module.BATCH,module.CASE,module.RECIPE=contract.BATCH,contract.CASE,contract.RECIPE
    module.REMOTE=PurePosixPath(contract.RECIPE)
    module.node_source,module.controller_source=contract.node_source,contract.controller_source
    return module


def comparison():
    current=json.loads((OUTPUT/'perf-summary.json').read_text(encoding='utf-8'))
    previous=json.loads(PREVIOUS.read_text(encoding='utf-8'))
    for result in (previous,current):
        assert result['stage']=='POD3_RANK_OFFSET_ABBA_PERFORMANCE_COMPLETE'
        assert result['nodes']==[58,59] and result['rank_offset_bytes']==1024
        assert result['host_lock_path']==LOCK and result['bench_sha256']==BENCH_SHA
        assert result['aligned_launches']==160 and result['paired_blocks']==30
        assert result['workspace_bytes']==562038784 and result['source_payload_fixed'] and result['same_binary_within_ab']
        assert set(result['binary_hashes_by_node'])=={'58','59'}
        assert all(values==[KERNEL_SHA] for values in result['binary_hashes_by_node'].values())
        assert result['local_rank_offsets_bytes']==[rank*1024 for rank in range(16)]
        assert all(result['modes'][mode]['n']==60 for mode in 'AB')
    modes={mode:{
        'previous_p50_us':previous['modes'][mode]['p50'],'retest_p50_us':current['modes'][mode]['p50'],
        'p50_change_percent':100*(current['modes'][mode]['p50']/previous['modes'][mode]['p50']-1),
        'previous_p95_us':previous['modes'][mode]['p95'],'retest_p95_us':current['modes'][mode]['p95'],
        'p95_change_percent':100*(current['modes'][mode]['p95']/previous['modes'][mode]['p95']-1)} for mode in 'AB'}
    result=dict(stage='RANK_OFFSET_ABBA_PERFORMANCE_RETEST_COMPLETE',nodes=[58,59],rank_offset_bytes=1024,
        host_lock_path=LOCK,modes=modes,
        previous_paired_delta_us=previous['paired_delta_us'],retest_paired_delta_us=current['paired_delta_us'],
        previous_paired_delta_percent=previous['paired_delta_percent'],retest_paired_delta_percent=current['paired_delta_percent'],
        previous_blocks_B_slower=previous['blocks_b_slower'],retest_blocks_B_slower=current['blocks_b_slower'],
        performance_cases_launched=1,new_profiling_cases=0,raw=current['raw'],
        baseline_summary=str(PREVIOUS),retest_summary=str(OUTPUT/'perf-summary.json'),
        interpretation='One new independent process-group/workspace allocation. Two performance batches are compared; execution PASS does not by itself establish stability.')
    (OUTPUT/'repeat-comparison.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(result,separators=(',',':')),flush=True)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path)
    args=parser.parse_args();params=json.loads(args.args_file.read_text(encoding='utf-8')) if args.args_file else {}
    assert params in ({},{'phase':'perf'},{'phase':'status'})
    assert PREVIOUS.is_file(),'PREVIOUS_OFFSET_PERFORMANCE_REQUIRED'
    module=make_driver()
    collector.EXPORT_ID_PREFIX='rr2-';collector.EXPORTER_SOURCE=None
    code=module.main()
    if code==0 and params.get('phase','perf')=='perf':comparison()
    return code


if __name__=='__main__':raise SystemExit(main())
