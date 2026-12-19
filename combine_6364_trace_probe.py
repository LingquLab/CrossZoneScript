"""Build the evidence-only Host revision and reproduce one diagnostic epoch."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import argparse
import json
import sys
import uuid
import combine_6364_trace_prepare as prepare
import combine_ep16_perf as baseline
import combine_ep16_correctness as runner
import combine_ep16_wait as occupancy

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    if not args.get('prepared'):
        if prepare.main():
            return 1
    prepared=json.loads(Path('combine-6364-trace-prepared.json').read_text(encoding='utf-8'))
    assert prepared['status']=='PASS' and prepared['revision']==args['revision']
    hosts=('7.248.102.63','7.248.102.64')
    with ThreadPoolExecutor(max_workers=2) as pool:
        states=list(pool.map(occupancy.wait_host,hosts))
    if not all(item.get('safe_to_use') for item in states):
        Path('combine-6364-occupied-evidence.json').write_text(json.dumps(states,indent=2),encoding='utf-8')
        print(json.dumps({'status':'BLOCKED','reason':'DEVICES_OCCUPIED',
                          'hosts':[{'host':item['host'],'status':item.get('status'),
                                    'busy_processes':item.get('busy_processes',[])} for item in states]}),file=sys.stderr)
        return 1
    build=prepared['builds'][0]
    target=baseline.TARGET
    replacements={
        '/home/cyj/DeepGEMM-Ascend-combine-30734fba0783':prepared['destination'],
        '30734fba0783ca100ed870a3d8d99407ce8a6bc3':prepared['revision'],
        '.build/pooled_combine':'.build/pooled_combine_trace',
        '440106ccff57711592faa0db9c2fc829673a89fae6f112fbf271194bae80c313':build['combine.o']['sha256'],
        'c5e7a7aeb452dc52a3c8384ac5973e4da6479398bae3a069945b5df1ca578dd0':build['combine_distributed_host']['sha256'],
        '7.248.102.61':'7.248.102.63','29823':'29835',
        'count = 60 if profile else 2':'count = 1 if profile else 2',
        '"--ai-core=off"':'"--ai-core=on","--aic-metrics=PipeUtilization"',
        "line.startswith('POOLED_COMBINE_FAIL')":"line.startswith(('POOLED_COMBINE_FAIL','COMBINE_TRACE_INVALID '))",
        'errors=errors[:3]':'errors=errors[:2]',
    }
    for old,new in replacements.items():
        assert old in target,old
        target=target.replace(old,new)
    analyzer=Path(__file__).with_name('combine_ep16_perf_analyze.py').read_text(encoding='utf-8')
    analyzer=analyzer.replace('def read_rank(','def official_samples(')
    analyzer+='\ndef read_rank(directory,rank):\n    return official_samples(directory,rank,warmup=0,measured=1)\n'
    run_name='combine-6364-trace-evidence-'+uuid.uuid4().hex[:12]
    def run(item):
        node,host=item
        code=('host='+repr(host)+'\nnode='+repr(node)+'\nphase="profile"\nrun_name='+repr(run_name)+'\n'+analyzer+'\n'+target)
        return runner.remote_program(host,code,'CZD_EP16_PERF_NODE ',850)
    with ThreadPoolExecutor(max_workers=2) as pool:
        nodes=list(pool.map(run,enumerate(hosts)))
    result={'revision':prepared['revision'],'purpose':'single_epoch_trace_validation_evidence',
            'nodes':nodes,'status':'PASS' if all(item.get('status')=='PASS' for item in nodes) else 'FAIL'}
    Path('combine-6364-trace-validation-evidence.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    for node in nodes:
        node.pop('profiles',None)
        node.pop('device_models',None)
        node.pop('frequency_device0',None)
    print(json.dumps(result,sort_keys=True),file=sys.stdout if result['status']=='PASS' else sys.stderr)
    return 0 if result['status']=='PASS' else 1

if __name__=='__main__':
    try:
        sys.exit(main())
    except Exception as error:
        print(json.dumps({'status':'BLOCKED','category':type(error).__name__}),file=sys.stderr)
        sys.exit(1)
