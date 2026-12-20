"""Run the already-built per-AIV diagnostic once with official pipeline metrics."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import argparse
import json
import sys
import uuid
import combine_deploy_ep16 as deploy
import combine_ep16_correctness as runner
import combine_ep16_perf as baseline
import combine_ep16_wait as occupancy
from combine_ep16_perf_analyze import summarize

HOSTS=('7.248.102.63','7.248.102.64')

def emit(result):
    Path('combine-6364-stage-profile-summary.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    output=json.loads(json.dumps(result))
    for node in output.get('nodes',[]):
        profiles=node.get('profiles',[])
        good=[item for item in profiles if item.get('status')=='PASS']
        if good:
            slow=max(good,key=lambda item:item['statistics']['median_us'])
            node['representative']=slow['representative']
            node['pipeline_means']=slow['pipeline_means']
        for profile in profiles:
            profile.pop('samples_us',None)
            profile.pop('representative',None)
            profile.pop('pipeline_means',None)
            if output['status']!='PASS':
                profile.pop('stage_us',None)
    if output['status']!='PASS':
        for node in output.get('nodes',[]):
            node.pop('profiles',None)
    print(json.dumps(output,sort_keys=True),file=sys.stdout if output['status']=='PASS' else sys.stderr)
    return 0 if output['status']=='PASS' else 1

def main(hosts=None):
    hosts=tuple(hosts or HOSTS)
    parser=argparse.ArgumentParser()
    parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    prepared_file='combine-6162-trace-prepared.json' if hosts==('7.248.102.61','7.248.102.62') else 'combine-6364-trace-prepared.json'
    prepared=json.loads(Path(prepared_file).read_text(encoding='utf-8'))
    assert prepared['status']=='PASS' and prepared['archive_eol']=='LF'
    assert prepared['revision']==args['revision']
    result={'status':'BLOCKED','revision':prepared['revision'],'world':16,'tokens_per_rank':256,
            'hidden':5120,'topk':6,'aivs':16,'warmup':3,'measured':10,'instrumented':True,
            'clock_ticks_per_us':1000,'profiler':'task-time=on ai-core=on aic-metrics=PipeUtilization aicpu=off',
            'hosts':list(hosts)}
    with ThreadPoolExecutor(max_workers=2) as pool:
        states=list(pool.map(occupancy.wait_host,hosts))
    if not all(item.get('safe_to_use') for item in states):
        result.update(reason='DEVICES_OCCUPIED',occupancy=states)
        return emit(result)
    build=prepared['builds'][0]
    target=baseline.TARGET
    replacements={
        '/home/cyj/DeepGEMM-Ascend-combine-30734fba0783':prepared['destination'],
        '30734fba0783ca100ed870a3d8d99407ce8a6bc3':prepared['revision'],
        '.build/pooled_combine':'.build/pooled_combine_trace',
        '440106ccff57711592faa0db9c2fc829673a89fae6f112fbf271194bae80c313':build['combine.o']['sha256'],
        'c5e7a7aeb452dc52a3c8384ac5973e4da6479398bae3a069945b5df1ca578dd0':build['combine_distributed_host']['sha256'],
        '7.248.102.61':hosts[0],
        '29823':'29834',
        'count = 60 if profile else 2':'count = 13 if profile else 2',
        '"--ai-core=off"':'"--ai-core=on","--aic-metrics=PipeUtilization"',
        'assert shutil.disk_usage(logs).free > 2*1024**3':'assert shutil.disk_usage(logs).free > 512*1024**2',
    }
    for old,new in replacements.items():
        assert old in target,old
        target=target.replace(old,new)
    official=Path(__file__).with_name('combine_ep16_perf_analyze.py').read_text(encoding='utf-8')
    official=official.replace('def read_rank(','def official_samples(')
    analysis=Path(__file__).with_name('combine_6364_trace_analyze.py').read_text(encoding='utf-8')
    pair='6162' if hosts==('7.248.102.61','7.248.102.62') else '6364'
    run_name='combine-'+pair+'-stage-profile-'+uuid.uuid4().hex[:12]
    def run(item):
        node,host=item
        code=('host='+repr(host)+'\nnode='+repr(node)+'\nphase="profile"\nrun_name='+repr(run_name)
              +'\nimport socket\nwith socket.socket() as task_socket:\n    task_socket.bind(("0.0.0.0",29834))\n'
              +official+'\n'+analysis+'\n'+target)
        return runner.remote_program(host,code,'CZD_EP16_PERF_NODE ',850)
    with ThreadPoolExecutor(max_workers=2) as pool:
        result['nodes']=list(pool.map(run,enumerate(hosts)))
    if not all(node.get('status')=='PASS' for node in result['nodes']):
        result['status']='FAIL'
        return emit(result)
    profiles=[profile for node in result['nodes'] for profile in node['profiles']]
    assert sorted(item['rank'] for item in profiles)==list(range(16))
    result['critical_rank_statistics']=summarize([max(item['samples_us'][i] for item in profiles) for i in range(10)])
    critical=max(profiles,key=lambda item:item['statistics']['median_us'])
    result['critical_rank']=critical['rank']
    result['critical_rank_stage_us']=critical['stage_us']
    result['status']='PASS'
    return emit(result)

if __name__=='__main__':
    try:
        sys.exit(main())
    except Exception as error:
        print(json.dumps({'status':'BLOCKED','category':type(error).__name__}),file=sys.stderr)
        sys.exit(1)
