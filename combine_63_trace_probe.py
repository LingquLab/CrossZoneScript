"""Use the idle .63 host for one EP8 trace-observer diagnostic epoch."""
from pathlib import Path
import json
import sys
import uuid
import combine_ep16_correctness as runner
import combine_ep16_perf as baseline
import combine_ep16_wait as occupancy

def main(expected_revision='8dba15f0ce95333fdf010794e4a9a71320b18176',profiling=True,host='7.248.102.63'):
    prepared_file='combine-6162-trace-prepared.json' if host in ['7.248.102.61','7.248.102.62'] else 'combine-6364-trace-prepared.json'
    prepared=json.loads(Path(prepared_file).read_text(encoding='utf-8'))
    assert prepared['status']=='PASS' and prepared['revision']==expected_revision
    state=occupancy.wait_host(host)
    if not state.get('safe_to_use'):
        print(json.dumps({'status':'BLOCKED','occupancy':state}),file=sys.stderr)
        return 1
    build=next(item for item in prepared['builds'] if item['host']==host)
    target=baseline.TARGET
    replacements={
        '/home/cyj/DeepGEMM-Ascend-combine-30734fba0783':prepared['destination'],
        '30734fba0783ca100ed870a3d8d99407ce8a6bc3':prepared['revision'],
        '.build/pooled_combine':'.build/pooled_combine_trace',
        '440106ccff57711592faa0db9c2fc829673a89fae6f112fbf271194bae80c313':build['combine.o']['sha256'],
        'c5e7a7aeb452dc52a3c8384ac5973e4da6479398bae3a069945b5df1ca578dd0':build['combine_distributed_host']['sha256'],
        '7.248.102.61':host,'29823':'29836','29822':'29836',
        "'--nnodes','2'":"'--nnodes','1'",'world=16':'world=8',
        "'--timeout','600'":"'--timeout','180'",
        'count = 60 if profile else 2':'count = 1',
        '"--ai-core=off"':'"--ai-core=on","--aic-metrics=PipeUtilization"',
        "line.startswith('POOLED_COMBINE_FAIL')":"line.startswith(('POOLED_COMBINE_FAIL','COMBINE_TRACE_INVALID '))",
        'errors=errors[:3]':'errors=errors[:2]',
    }
    for old,new in replacements.items():
        assert old in target,old
        target=target.replace(old,new)
    if not profiling:
        old='assert shutil.disk_usage(logs).free > 2*1024**3'
        assert old in target
        target=target.replace(old,'assert shutil.disk_usage(logs).free > 128*1024**2')
    analyzer=Path(__file__).with_name('combine_ep16_perf_analyze.py').read_text(encoding='utf-8')
    analyzer=analyzer.replace('def read_rank(','def official_samples(')
    analyzer+='\ndef read_rank(directory,rank):\n    return official_samples(directory,rank,warmup=0,measured=1)\n'
    suffix=host.split('.')[-1]
    name='combine-'+suffix+'-ep8-trace-evidence-'+uuid.uuid4().hex[:12]
    phase='profile' if profiling else 'debug'
    code='host='+repr(host)+'\nnode=0\nphase='+repr(phase)+'\nrun_name='+repr(name)+'\n'+analyzer+'\n'+target
    result=runner.remote_program(host,code,'CZD_EP16_PERF_NODE ',500)
    result['purpose']='EP8_one_epoch_trace_observer_debug_only'
    Path('combine-'+suffix+'-ep8-trace-evidence.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    result.pop('profiles',None)
    print(json.dumps(result,sort_keys=True),file=sys.stdout if result.get('status')=='PASS' else sys.stderr)
    return 0 if result.get('status')=='PASS' else 1

if __name__=='__main__':
    try:
        sys.exit(main())
    except Exception as error:
        print(json.dumps({'status':'BLOCKED','category':type(error).__name__}),file=sys.stderr)
        sys.exit(1)
