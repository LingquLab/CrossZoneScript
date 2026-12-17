"""使用随候选源码固定的导出器复算 100 次记录，检查全部 rank 和归属清理。"""
import base64
import json
from pathlib import Path
import tempfile


def validate(config, result):
    states=result.get('states',[])
    errors=[]
    if result.get('phase')!='FINISHED':errors.append('batch_not_finished')
    if len(states)!=2 or any(s.get('exit')!=0 or s.get('errors') for s in states):errors.append('rank_exit_or_error')
    if len(result.get('cleanup',[]))!=2 or any(r.get('owned_remaining')!=0 for r in result.get('cleanup',[])):errors.append('cleanup_unconfirmed')
    if result.get('performance_contended'):errors.append('external_occupancy_observed')
    records=[]
    for state in states:
        for field in ['ready','closed','addresses','copy_trace_iterations','copy_trace_summaries']:
            records.extend(state.get(field,[]))
    namespace={'__name__':'tilexr_pinned_copy_trace_exporter'}
    exec(compile(base64.b64decode(config['exporter64']).decode(),'export_copy_trace.py','exec'),namespace)
    summaries=[]
    try:
        with tempfile.TemporaryDirectory(prefix='tilexr-copy-trace-validate-') as temp:
            log=Path(temp)/'records.jsonl'
            log.write_text('\n'.join(json.dumps(row) for row in records)+'\n',encoding='utf-8')
            rows,summary,trace=namespace['convert']([log])
        assert len(rows)==200 and len(summary['groups'])==2
        assert all(row['policy']==config['trace_policy'] for row in summary['groups'])
        summaries=summary['groups']
    except (AssertionError,ValueError,KeyError,TypeError,IndexError,OverflowError) as exc:
        errors.append('copy_trace_validation:'+type(exc).__name__)
    return dict(status='NOT_PASS' if errors else 'PASS',validation_errors=errors,
                ranks_verified=sum(len(state.get('closed',[])) for state in states),
                address_alignment_verified=not errors,packet_bytes=512,source_local_device=0,
                iterations_per_kernel=100,warmup_iterations_per_kernel=20,measured_iterations_per_kernel=80,
                cases=summaries,addresses=[row for state in states for row in state.get('addresses',[])])
