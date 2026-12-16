"""仅在新 Sentinel 的隔离快照中构建和运行输入边界诊断。"""
import argparse
import json
from pathlib import Path
import shlex
import struct
import subprocess as sp
import sys

import make_bench
import native_trace
import node_case
import node_tilexr_reduce1216 as candidate
from node_preload_diagnose import SNAPSHOT

ROOT=node_case.ROOT
BASE='c6b9053535e338f7173e74f3f0a4aa84900bfc06'
PIN='84701859383cb437dfc53c49bba1b6b2a2117ebc'
TARGET='sentinel-correctness1216'
RECIPE=ROOT/'tilexr1216/correctness/recipe'
CASE='sentinel-32p-bs256-tilexr1216-inputdiag1-mte'


def bind():
    assert (ROOT/'tilexr1216/PERFORMANCE.PAUSED').is_file(),'PERFORMANCE_PAUSE_REQUIRED'
    candidate.verify_source(ROOT/'tilexr-reduce1216',BASE)
    candidate.PIN,candidate.TARGET,candidate.RECIPE=PIN,TARGET,RECIPE
    candidate.PINS=dict(original=candidate.CONTROLS['original'],sentinel=PIN)
    node_case.RECIPE=RECIPE


def build():
    bind()
    candidate.build()
    source=(RECIPE/'correctness_bench.py').read_text()
    source=make_bench.once(source,'get_dispatch_phase_trace_shape(1024)','get_dispatch_phase_trace_shape(4096)')
    source=make_bench.once(source,'capture_trace = args.profile and (iteration == 0 or iteration == args.warmups + args.rounds - 1)',
        'capture_trace = args.profile')
    marker="                    if mismatch or nan or tail_mismatch:\n                        raise RuntimeError(f'OUTPUT_CHECK_FAILED rank={rank} mismatch={mismatch} nan={nan} tail={tail_mismatch}')\n"
    replacement='''                    local_bad = bool(mismatch or nan or tail_mismatch)
                    global_bad = torch.tensor([int(local_bad)], dtype=torch.int64)
                    dist.all_reduce(global_bad)
                    if local_bad:
'''+SNAPSHOT+'''                    if int(global_bad.item()):
                        raise RuntimeError(f'COLLECTIVE_OUTPUT_CHECK_FAILED rank={rank} local_bad={local_bad} mismatch={mismatch} nan={nan} tail={tail_mismatch}')
'''
    source=make_bench.once(source,marker,replacement)
    compile(source,'input_diagnostic_bench.py','exec')
    (RECIPE/'input_diagnostic_bench.py').write_text(source)
    plan=json.loads((RECIPE/'benchmark-plan.json').read_text())
    plan['input_diagnostic']=dict(base=BASE,revision=PIN,warmups=0,rounds=4,output_check='every iteration',
        profile='every iteration; failure trace retained',capacity=4096,
        sample_scope='first BF16 of each 128B segment and last two BF16 per bad 512B packet',
        diagnostic_bench_sha256=candidate.sha(RECIPE/'input_diagnostic_bench.py'))
    (RECIPE/'benchmark-plan.json').write_text(json.dumps(plan,indent=2))
    print(json.dumps(dict(stage='SENTINEL_INPUT_DIAG_READY',base=BASE,revision=PIN,
        target=TARGET,native_sources='PINNED_UNMODIFIED',performance='PAUSED',
        benchmark_sha256=plan['generated']['bench.py'],diagnostic_bench_sha256=plan['input_diagnostic']['diagnostic_bench_sha256'])),flush=True)


def unpack_samples(value):
    return [(value>>(16*index))&0xffff for index in range(4)]


def inspect_trace(path):
    meta=json.loads(path.with_suffix('.json').read_text())
    shape,data=native_trace.npy_payload(path)
    assert shape[0]==96 and shape[2]==8
    checks,bad_routes,samples,by_key,readiness=0,0,[],{},{}
    dropped=0
    for lane in range(shape[0]):
        offset=lane*shape[1]*64
        records,lost,start,stop,ll,magic=struct.unpack_from('<6q',data,offset)
        assert magic==native_trace.MAGIC and ll==1 and 0<=records<=shape[1]-2
        dropped+=lost
        for begin,end,event,token,d0,d1,flags,reserved in struct.iter_unpack('<8q',data[offset+64:offset+64*(records+1)]):
            if event==62:
                readiness[(lane,token)]=dict(pending=d0,ready=d1)
            elif event==65:
                checks+=1;bad_routes+=int(d1>0)
            elif event in (66,67):
                route,packet=(d0>>32)&0xffffffff,d0&0xffffffff
                key=(lane,token,route,packet)
                row=by_key.setdefault(key,dict(lane=lane,aiv=(lane//3)*2+(lane%3)-1,
                    token=token,route=route,packet=packet))
                label='ub' if event==66 else 'later_scalar_gm'
                row[label+'_samples']=unpack_samples(d1)
                row[label+'_last_two']=[flags&0xffff,(flags>>16)&0xffff]
    for key,row in sorted(by_key.items()):
        assert 'ub_samples' in row or dropped>0
        row['last_probe']=readiness.get(key[:2])
        samples.append(row)
    if meta['complete'] and dropped==0:
        assert checks==256*7,'DIAGNOSTIC_INPUT_COVERAGE_INCOMPLETE'
    return dict(file=path.name,complete=bool(meta['complete']),dropped=dropped,
        input_checks=checks,routes_with_sample_nan=bad_routes,bad_packets=len(samples),samples=samples[:4])


def evidence(node):
    output=ROOT/CASE/('node'+str(node-65))
    code=int((output/'exit').read_text())
    failures=[]
    for path in sorted(output.glob('rank[0-9][0-9]-failure.json')):
        row=json.loads(path.read_text())
        failure={key:row[key] for key in ('rank','iteration','bank','mismatch','nan','tail_mismatch','bad_packets')}
        failure['packets']=row['packets'][:1]
        trace=path.with_name(f"rank{row['rank']:02d}-failure-phase.npy")
        failure['trace']=inspect_trace(trace) if trace.is_file() else None
        if failure['trace']:
            for sample in failure['trace']['samples']:
                route,token=sample['route'],sample['token']
                assert sample['aiv']==token%64
                source_rank=(row['rank']*256*6+token*6+route)%32 if route<6 else row['rank']
                sample.update(stage=route%2,role='routed' if route<6 else 'shared',source_rank=source_rank,
                    transfer='shared-local' if route==6 else 'same-rank' if source_rank==row['rank'] else
                             'intra-node' if source_rank//8==row['rank']//8 else 'cross-node')
        failures.append(failure)
    errors=[]
    if code:
        text=(output/'run.log').read_text(errors='replace')
        errors=list(dict.fromkeys(line[:320] for line in text.splitlines() if any(word in line for word in
            ('fatal error:','error:','AssertionError','RuntimeError:'))))
        assert any('RuntimeError: COLLECTIVE_OUTPUT_CHECK_FAILED' in line for line in errors), 'NON_OUTPUT_DIAGNOSTIC_FAILURE_SEE_NODE_LOG'
        assert not failures or all(row['trace'] for row in failures), 'LOCAL_FAILURE_TRACE_MISSING'
    else:
        for rank in range((node-65)*8,(node-64)*8):
            rows=json.loads((output/f'rank{rank:02d}.json').read_text())
            assert len(rows)==4 and all(row['world_size']==32 and row['sentinel'] and row['profiled']
                and row['mismatch']==row['nan']==row['tail_mismatch']==0 for row in rows)
        failures=[]
    mounts=sum('/home/cyj/verified32-sentinel/.image-run.' in line for line in Path('/proc/self/mountinfo').read_text().splitlines())
    assert mounts==0,'DIAGNOSTIC_IMAGE_MOUNTS_REMAIN'
    return dict(stage='SENTINEL_INPUT_DIAG_EVIDENCE',node=node,base=BASE,revision=PIN,
        output_status='FAIL' if code else 'PASS',inner_exit=code,
        failure_ranks=len(failures),ranks_with_trace=sum(row['trace'] is not None for row in failures),
        routes_with_sample_nan=sum(row['trace']['routes_with_sample_nan'] for row in failures if row['trace']),
        failures=failures[:2],errors=errors[:2],temporary_mounts=mounts,
        limitation='Sparse UB samples; later Scalar GM is not a simultaneous MTE2 snapshot; trace timing may mask failure')


def run(node):
    bind()
    assert node in (65,66,67,68)
    candidate.verify_source(ROOT/TARGET,PIN)
    plan=json.loads((RECIPE/'benchmark-plan.json').read_text())
    assert plan['input_diagnostic']['revision']==PIN and plan['input_diagnostic']['base']==BASE
    assert candidate.sha(RECIPE/'input_diagnostic_bench.py')==plan['input_diagnostic']['diagnostic_bench_sha256']
    output=ROOT/CASE/('node'+str(node-65))
    if output.exists():
        assert (output/'exit').is_file(),'EXISTING_DIAGNOSTIC_EXECUTION_UNRESOLVED'
        return dict(evidence(node),reused=True)
    states=node_case.occupancy()
    if set(states.values())!={'idle'}:return dict(stage='SENTINEL_INPUT_DIAG_NOT_IDLE',node=node,occupancy=states)
    log=ROOT/'logs'/(CASE+'-node'+str(node-65)+'.log')
    assert not log.exists(),'DIAGNOSTIC_LOG_EXISTS_WITHOUT_RESULT'
    script='set -eo pipefail\nsource '+shlex.quote(str(RECIPE/'run-env.sh'))+'\n'
    script+='export MEGAMOE_BS=256 MEGAMOE_WARMUPS=0 MEGAMOE_ROUNDS=4 MEGAMOE_PROFILE=1 MEGAMOE_CHECK_OUTPUT=1 MEGAMOE_BENCH_FILE=input_diagnostic_bench.py\n'
    script+=shlex.join(['bash',str(RECIPE/'run-case.sh'),str(ROOT),str(node-65),CASE,'63501','2501'])+'\n'
    with log.open('x') as stream:
        execution=sp.run(['timeout','-k','20s','620s','bash',str(node_case.RUNTIME),'/bin/bash','-c',script],
            stdout=stream,stderr=sp.STDOUT,timeout=650)
    assert (output/'exit').is_file(),'DIAGNOSTIC_INNER_EXIT_UNAVAILABLE'
    assert int((output/'exit').read_text())==execution.returncode,'DIAGNOSTIC_EXIT_MISMATCH'
    return evidence(node)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--build',action='store_true')
    parser.add_argument('--node',type=int,choices=(65,66,67,68));args=parser.parse_args()
    try:
        if args.build:build()
        else:print(json.dumps(run(args.node)),flush=True)
    except Exception as error:
        print('SENTINEL_INPUT_DIAG_ERROR '+type(error).__name__+': '+str(error)[:350],file=sys.stderr)
        raise SystemExit(1)
