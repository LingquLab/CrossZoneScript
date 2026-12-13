"""只读导出已保存E192 ABBA精简统计；不重复汇总、不访问服务器或NPU。"""
import argparse
import hashlib
import json
import math
from pathlib import Path

from run_e192_full_window import BATCHES,CANDIDATE,FULL_SHA,ORDER


def compact_saved_summary(source,windows):
    assert source['status']=='PASS' and source['world_size']==32 and source['num_experts']==192
    assert source['formal_abba_completed'] and source['iterations_per_side']==60 and source['source_iterations']==[3,4,5,6]
    assert source['b1_recovery_iteration']==1 and source['batches']==BATCHES and source['transport']=='mte'
    assert source['cleanup_confirmed'] and not source['npu_workloads_started'] and not source['original_samples_modified']
    assert source['candidate']==CANDIDATE and source['worker_sha256']==FULL_SHA
    assert [(w['backend'],w['trial']) for w in windows]==ORDER
    for w in windows:
        assert w['status']=='PASS' and w['cleanup_confirmed'] and w['num_experts']==192
        assert w['output_hashes_sha256']==source['output_hashes_sha256'] and w['output_records_verified']==384
        assert w['clock']==1 and w['align_mode']=='at-first' and w['phase_trace'] is False
        assert w['warmups']==10 and w['iterations']==30 and w['candidate']==CANDIDATE and w['worker_sha256']==FULL_SHA
    cases=[]
    assert [(c['bs'],c['timer']) for c in source['cases']]==[(b,t) for b in BATCHES for t in (0,1)]
    for c in source['cases']:
        out={k:c[k] for k in ('bs','timer','clock','tilexr_vs_native_percent')}
        for side in ('native','tilexr'):
            record=c[side]
            assert record['measured']==60 and len(record['iterations'])==60
            assert [r['iteration'] for r in record['iterations']]==list(range(1,61))
            assert record['all_rank_duration_us']['count']==1920 and record['rank_range_us']['count']==60
            stats=record['slowest_rank_us'];assert stats['count']==60
            assert all(math.isfinite(stats[k]) for k in ('min','p50','p95','p99','max','range'))
            assert 0<stats['min']<=stats['p50']<=stats['p95']<=stats['p99']<=stats['max']
            out[side]={k:stats[k] for k in ('count','min','p50','p95','p99','max','range')}
        assert abs((out['tilexr']['p50']/out['native']['p50']-1)*100-out['tilexr_vs_native_percent'])<1e-9
        cases.append(out)
    selected={k:source[k] for k in ('status','world_size','num_experts','formal_abba_completed','iterations_per_side','source_iterations',
        'b1_recovery_iteration','batches','transport','worker_sha256','candidate','output_hashes_sha256','cleanup_confirmed',
        'original_samples_modified','npu_workloads_started','sampler_sha256','reference_policy','statistics')}
    selected.update(op_mode='full',experts_per_rank=6,cases=cases,paired_timer_cases=12,clock=1,align_mode='at-first',phase_trace=False,
        lead_us=200000,warmups=10,host_model_assertions_all_ranks=True,paired_reference_agreement=True,
        control=dict(native='hccl',tilexr='tilexr-bootstrap'),
        control_dirs=dict(native=windows[0]['control_dir'],tilexr=windows[1]['control_dir']),
        abba_control_dirs={w['backend']+'-'+w['trial']:w['control_dir'] for w in windows},
        export_scope='仅导出已保存的12项Count/Min/P50/P95/P99/Max/Range与配置；原始轮次数组留绿区，不重复汇总')
    return selected


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--args-file',type=Path,required=True,help='显式空JSON；只读full-abba/2已保存summary和四窗摘要，逐项核验60轮统计后导出精简JSON；不重新汇总、不访问主机、不启动NPU，不修改原文件。')
    args=p.parse_args();assert json.loads(args.args_file.read_text(encoding='utf-8'))=={}
    output=args.args_file.resolve().parent;runs=Path.cwd()/'runs'
    path=runs/'pr3-pod2-e192-full-abba-20261214/2/execution/e192-full-abba-summary.json'
    raw=path.read_bytes();source=json.loads(raw);windows=[]
    for iteration,(backend,trial) in zip((3,4,5,6),ORDER):
        summary=runs/f'pr3-pod2-e192-full-window-20261213/{iteration}/execution/e192-full-window-summary.json'
        if trial=='B1':summary=runs/'pr3-pod2-e192-b1-record-reverify-20261214/1/execution/e192-full-window-summary.json'
        windows.append(json.loads(summary.read_text(encoding='utf-8')))
    result=compact_saved_summary(source,windows)
    result.update(saved_summary_sha256=hashlib.sha256(raw).hexdigest(),saved_summary_bytes=len(raw),
        saved_summary='runs/pr3-pod2-e192-full-abba-20261214/2/execution/e192-full-abba-summary.json',
        export_only=True,aggregation_rerun=False,host_commands_run=False)
    encoded=json.dumps(result);assert len(encoded.encode())<24000,'compact export exceeds local budget; do not rerun workload'
    assert hashlib.sha256(path.read_bytes()).hexdigest()==result['saved_summary_sha256']
    (output/'e192-full-abba-compact.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    print(encoded,flush=True)


if __name__=='__main__':main()
