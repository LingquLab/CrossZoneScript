"""Build only the requested plain and light modes on the existing .61/.62 pair."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import argparse
import contextlib
import io
import json
import sys
import combine_deploy_ep16 as deploy
import combine_ep16_correctness as runner
import combine_ep16_readiness as readiness
import combine_5961_environment as environment
import combine_5961_prepare as builder

REVISION='00d682d6f8579b20da13a8fd7ec59e7458772df3'
HOSTS=('7.248.102.61','7.248.102.62')
DESTINATION='/home/cyj/DeepGEMM-Ascend-combine-'+REVISION[:12]+'-6162-light-lf'
REPORT=Path('combine-6162-00d682d-light-prepared.json')
POINTS=('entry','initialized','first_send','data_done','notify_done','first_reduce','reduce_done','c_end','exit')
SDK_HASH='ce5567f8e3d117a7b443095f49a37917ebcc0450d4ceb094c0afed3b6619104b'


def layout_checks(destination):
    return 'destination='+repr(destination)+'\n'+r'''from pathlib import Path
import re
root=Path(destination)
header=(root/'tests/megamoe_pooled/combine_trace.hpp').read_text()
assert re.search(r'sizeof\(LightRecord\)\s*==\s*128',header), 'LIGHT_ABI'
assert 'using Output = LightRecord;' in header
fields=header.split('enum Point : uint32_t {',1)[1].split('point_count',1)[0]
assert tuple(re.findall(r'\b[a-z_]+\b',fields))==('entry','initialized','first_send','data_done','notify_done','first_reduce','reduce_done','c_end','exit')
host=(root/'tests/megamoe_pooled/combine_distributed_host.cpp').read_text()
assert 'pooled_combine_snapshot_light' in host and 'COMBINE_TRACE_LIGHT' in host
assert 'runtime.traces.allocate(records_bytes);' in host
assert 'options.aivs * sizeof(pooled_combine_trace::Output)' in host
assert 'prepare_clock' in host and 'align_epoch' in host
options=(root/'tests/megamoe_pooled/combine_distributed.hpp').read_text()
assert 'bool align_each = true' in options and '--clock-align-mode' in options
build=(root/'tests/megamoe_pooled/run_combine_distributed.sh').read_text()
assert 'light) build_name=pooled_combine_light' in build
assert 'DEEP_GEMM_COMBINE_TRACE_LIGHT=1' in build and 'COMBINE_WQE_BATCH:-32' in build
assert 'combine_clock.asc' in build and 'clock.rel.o' in build
clock=(root/'tests/megamoe_pooled/combine_clock.asc').read_text()
assert 'pooled_clock_sample' in clock and 'pooled_clock_release' in clock
'''


def probe(host):
    checker=Path(__file__).with_name('combine_npu_status.py').read_text(encoding='utf-8')
    extra=environment.EXTRA.replace('(29852,29853,29854)','(29922,29923)')
    program='host='+repr(host)+'\nchecker='+repr(checker)+'\n'+readiness.PROBE.replace('29819','29922')+'\n'+extra
    return runner.remote_program(host,program,'CZD_5961_ENVIRONMENT ',110)


def build_program(host,mode):
    assert mode in ('baseline','light')
    program=builder.build_program(host,REVISION,DESTINATION,mode=='light')
    if mode=='light':
        assert 'pooled_combine_trace' in program and 'export COMBINE_TRACE=1' in program
        program=program.replace('pooled_combine_trace','pooled_combine_light').replace('export COMBINE_TRACE=1','export COMBINE_TRACE=light').replace('trace-build','light-build')
    program=program.replace("'export COMBINE_TRACE=","'export COMBINE_WQE_BATCH=32','export COMBINE_TRACE=")
    return layout_checks(DESTINATION)+program


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    assert args['revision']==REVISION
    result={'status':'BLOCKED','revision':REVISION,'hosts':list(HOSTS),'destination':DESTINATION,
            'archive_eol':'LF','wqe_batch':32,'clock_align_mode':'each','npu_launched':False,
            'dependencies_installed':False,'modes':['baseline','light'],'light_record_bytes':128,
            'light_output_bytes_per_rank_epoch':2048,'light_point_names':list(POINTS)}
    with ThreadPoolExecutor(max_workers=2) as pool:environments=list(pool.map(probe,HOSTS))
    result['environment']=environments
    if not all(row.get('environment_ready') and row.get('sdk',{}).get('sha256')==SDK_HASH
               and row.get('cann',{}).get('path')=='/usr/local/Ascend/cann-9.2.0' for row in environments):
        result['reason']='PREVIOUS_ENVIRONMENT_NOT_READY'
        REPORT.write_text(json.dumps(result,indent=2),encoding='utf-8')
        print(json.dumps({'status':'BLOCKED','revision':REVISION,'hosts':list(HOSTS),
                          'reason':result['reason'],'npu_launched':False}),file=sys.stderr)
        return 1
    deploy.HOSTS,deploy.REVISION,deploy.DESTINATION=HOSTS,REVISION,DESTINATION
    with contextlib.redirect_stdout(io.StringIO()):
        if deploy.main():raise RuntimeError('SOURCE_DEPLOYMENT_FAILED')
    def build(host):
        output={}
        for mode in ('baseline','light'):
            output[mode]=runner.remote_program(host,build_program(host,mode),'CZD_6364_TRACE_BUILD ',500)
            if output[mode].get('status')!='PASS':break
        return output
    with ThreadPoolExecutor(max_workers=2) as pool:built=list(pool.map(build,HOSTS))
    result['baseline_builds']=[row.get('baseline',{}) for row in built]
    result['light_builds']=[row.get('light',{}) for row in built]
    ok=all(row.get(mode,{}).get('status')=='PASS' for row in built for mode in ('baseline','light'))
    if ok:
        ok=all(built[0][mode][name]['sha256']==built[1][mode][name]['sha256'] for mode in ('baseline','light') for name in ('combine.o','combine_distributed_host'))
        ok=ok and all(row[mode]['tilexr_library_sha256']==SDK_HASH for row in built for mode in ('baseline','light'))
    result['status']='PASS' if ok else 'FAIL'
    REPORT.write_text(json.dumps(result,indent=2),encoding='utf-8')
    output={k:v for k,v in result.items() if k not in ('environment','baseline_builds','light_builds')}
    output['environment']=[{k:row[k] for k in ('host','arch','cann','device_models','occupancy','free_bytes') if k in row} for row in environments]
    for mode in ('baseline','light'):
        output[mode]=[{k:row[k] for k in ('host','status','exit_code','errors','build_dir','combine.o','combine_distributed_host','tilexr_library_sha256') if k in row} for row in result[mode+'_builds']]
    text=json.dumps(output,sort_keys=True)
    if not ok and len(text.encode())>3200:
        output={k:v for k,v in output.items() if k!='environment'};text=json.dumps(output,sort_keys=True)
    assert len(text.encode())<16000
    print(text,file=sys.stdout if ok else sys.stderr)
    return 0 if ok else 1


if __name__=='__main__':
    try:sys.exit(main())
    except Exception as exc:
        print(json.dumps({'status':'BLOCKED','category':type(exc).__name__,'npu_launched':False,
                          'reason':str(exc) if isinstance(exc,deploy.StepFailure) else ''}),file=sys.stderr)
        sys.exit(1)
