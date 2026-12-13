"""只读核验E192 full窗口的逐rank记录，生成输出指纹并合并真实采样。"""
import ast
import copy
import hashlib
import json
from pathlib import Path
import re

RESULT_ROOT=Path('/share/c00996840/ai/DeepGEMM-Ascend/pr3-green64-20261212/work/runs')
CANDIDATE='718e93f0fdfb5ff2d759bb2463849f94593a6a0a'
FULL_WORKER_SHA='6dfe1edaba26b46ddb12fbfbe07854fcca5d09a0902c3f00c65375f1f10f48b5'


def verify_alignment(row,backend,worker_source=None):
    """字段缺失仅接受已知worker源码证明；不补写字段或默认推断。"""
    assert row['clock_align']==1
    if 'align_mode' in row:
        assert row['align_mode']=='at-first'
    else:
        assert backend=='tilexr' and isinstance(worker_source,str),'missing align_mode needs pinned TileXR worker source'
        assert hashlib.sha256(worker_source.encode()).hexdigest()==FULL_WORKER_SHA,'alignment worker source hash mismatch'
        fn=next(n for n in ast.parse(worker_source).body if isinstance(n,ast.FunctionDef) and n.name=='tilexr_worker')
        calls=[n for n in ast.walk(fn) if isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and n.func.id=='SimpleNamespace']
        assert len(calls)==1 and any(k.arg=='align_mode' and isinstance(k.value,ast.Constant) and k.value.value=='at-first' for k in calls[0].keywords)
    if backend=='tilexr':
        alignments=row['clock_alignment'];assert alignments
        assert all(a['control_backend']=='tilexr-bootstrap' and a['reference_cycle']>0 and
            a['release_cycle']>=a['reference_cycle'] and a['error_bound_cycles']>=0 for a in alignments)


def load_window_records(window,batches,worker_source=None):
    root=Path(window['control_dir'])
    assert root.parent==RESULT_ROOT and re.fullmatch(r'ep32-e192-perf-full-(mte|urma6|urma6p2)-(A1|B1|B2|A2)-[0-9a-f]{10}',root.name)
    summary=json.loads((root/'summary.json').read_text())
    assert summary['status']=='PASS' and summary['world_size']==32
    assert summary['candidate']==CANDIDATE and summary['worker_sha256']==FULL_WORKER_SHA
    assert summary['backend']==window['backend'] and summary['trial']==window['trial'] and summary['transport']==window['transport']
    for node in range(4):
        result=json.loads((root/f'node{node}-result.json').read_text())
        assert result['status']=='PASS' and result['exit_code']==0 and result['cleanup_confirmed'] is True
        assert result['ranks_verified']==8 and result['cases_verified']==len(batches)*2
        assert set(result['occupancy_after'])=={str(i) for i in range(8)} and all(v=='idle' for v in result['occupancy_after'].values())
    paths=sorted(root.glob('node*/*/rank*_benchmark.json'))
    assert len(paths)==32*len(batches)*2,'full benchmark count mismatch'
    records={};fingerprints={}
    for path in paths:
        assert path.resolve().is_relative_to(root.resolve()) and path.stat().st_size<=2*1024*1024
        row=json.loads(path.read_text());case=row['case'];rank=row['rank'];bs=case['tokens'];timer=row['timer']
        assert type(rank) is int and 0<=rank<32 and bs in batches and timer in (0,1)
        key=(rank,bs,timer);assert key not in records,'duplicate full rank/case record'
        assert row['world_size']==32 and row['candidate']==CANDIDATE and row['correctness']=='PASS'
        assert row['num_experts']==192 and row['experts_per_rank']==6 and row['model_variant']=='e192'
        assert case['mode']=='full' and case['num_experts']==192 and row['allocation_capacity']==1024
        verify_alignment(row,window['backend'],worker_source)
        assert row['validation_control']==('hccl' if window['backend']=='native' else 'tilexr-bootstrap')
        assert row['torch_process_group_initialized']==(window['backend']=='native')
        assert len(row['measurement']['samples'])==30 and row['measurement']['timer']==bool(timer)
        digest=row['output_sha256'];assert isinstance(digest,str) and re.fullmatch(r'[0-9a-f]{64}',digest)
        records[key]=row
        fingerprints[f'{bs}/{timer}/{rank}']=digest
    assert set(records)=={(r,bs,t) for r in range(32) for bs in batches for t in (0,1)}
    if window['backend']=='tilexr':
        for bs in batches:
            for timer in (0,1):
                reference=[a['reference_cycle'] for a in records[(0,bs,timer)]['clock_alignment']]
                assert all([a['reference_cycle'] for a in records[(rank,bs,timer)]['clock_alignment']]==reference for rank in range(32))
    digest=hashlib.sha256(json.dumps(fingerprints,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    return records,digest


def merge_rank_measurements(first,second,bs,timer):
    """每rank合并两窗30+30原始采样，窗口原文件及采样值不修改。"""
    result={}
    for rank in range(32):
        a=first[(rank,bs,timer)]['measurement'];b=second[(rank,bs,timer)]['measurement']
        assert len(a['samples'])==len(b['samples'])==30
        assert a['measured']==b['measured']==30 and a['warmups']==b['warmups']==10 and a['timing']==b['timing']
        assert [s['iteration'] for s in a['samples']]==[s['iteration'] for s in b['samples']]==list(range(1,31))
        assert a['timer']==b['timer']==bool(timer)
        merged=copy.deepcopy(a);merged['samples']=copy.deepcopy(a['samples']+b['samples'])
        for index,sample in enumerate(merged['samples'],1):
            if isinstance(sample,dict) and 'iteration' in sample:sample['iteration']=index
        for key in ('iterations','measured','measured_iterations','num_samples'):
            if key in merged:merged[key]=60
        assert len(merged['samples'])==60
        result[rank]=merged
    return result


def summarize_merged_rank_samples(measure,first,second,bs,timer):
    """显式使用60轮元数据和真实sampler的60轮校验契约。"""
    records=merge_rank_measurements(first,second,bs,timer)
    return measure.summarize_rank_samples(records,32,iterations=60)
