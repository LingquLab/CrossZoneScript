"""Repeat V0-V3 with a fresh idle gate and PID observation for each phase."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import argparse
import json
import math
import statistics
import sys
import time
import uuid
import combine_ep16_correctness as runner
import combine_ep16_wait as occupancy
from combine_a1c7be3_variants_prepare import REVISION,HOSTS,DESTINATION,VARIANTS,SDK_HASH
from combine_a1c7be3_variants_profile import compare_native_reports
from combine_each_clock_merge import phase_clocks
from combine_00d682d_light_analyze import summarize

SUMMARY=Path('combine-6162-a1c7be3-variants-clean-summary.json')
EXCLUDED_RUN='combine-6162-a1c7be3-variants-bc89a357de99'
RUN=r'''from pathlib import Path
import hashlib,json,os,re,shlex,signal,subprocess,sys,threading,traceback
root=Path(destination)
deployment=json.loads((root/'.combine-deployment.json').read_text())
assert deployment['commit']==revision
for relative in ('tests/megamoe_pooled/run_combine_variants.py','tests/megamoe_pooled/run_combine_distributed.py'):
    assert hashlib.sha256((root/relative).read_bytes()).hexdigest()==deployment['files'][relative]
sys.path.insert(0,str(root/'tests/megamoe_pooled'))
import run_combine_variants as variants
folder=variants.directory(selected,False)
assert list(variants.VARIANTS[selected])==expected[selected]
assert variants.hashes(folder)==expected_builds[selected]['hashes']
logs=Path('/home/cyj')/run_name/(selected+'-attempt'+str(attempt)+'-node'+str(node))
logs.mkdir(parents=True,exist_ok=False)
run_root=variants.ROOT/('clean-'+run_name+'-'+selected+'-a'+str(attempt)+'-node'+str(node))
run_root.mkdir(exist_ok=False)
cann=Path('/usr/local/Ascend/cann-9.2.0');sdk=Path('/home/cyj/combine32-compare/install')
assert hashlib.sha256((sdk/'lib64/libtile-comm.so').read_bytes()).hexdigest()==sdk_hash
setup=next(p for p in (cann/'set_env.sh',cann.parent/'set_env.sh') if p.is_file())
worker_source=('from pathlib import Path\nfrom types import SimpleNamespace\nimport json,signal,sys\n'+
    'sys.path.insert(0,'+repr(str(root/'tests/megamoe_pooled'))+')\n'+
    'import run_combine_variants as variants\n'+
    'signal.signal(signal.SIGTERM,signal.default_int_handler)\n'+
    'node='+repr(node)+'\nselected='+repr(selected)+'\nrun_root=Path('+repr(str(run_root))+')\n'+
    'args=SimpleNamespace(light=None,node_rank=node,master_addr="7.248.102.61",port=29930,dry_run=False)\n'+
    'phase=variants.run_phase(args,selected,run_root)\n'+
    '(run_root/("node"+str(node)+".json")).write_text(json.dumps({"node":node,"master":"7.248.102.61","phases":{selected:phase}},indent=2)+"\\n")\n')
worker=logs/'phase-worker.py';worker.write_text(worker_source)
command=['set -e','source '+shlex.quote(str(setup)),
    'export TILEXR_PREFIX='+shlex.quote(str(sdk)),
    'export LD_LIBRARY_PATH='+shlex.quote(str(sdk/'lib64'))+':"${LD_LIBRARY_PATH:-}"',
    'export PATH='+shlex.quote(str(cann/'tools/profiler/bin'))+':"$PATH"',
    'export TILEXR_UDMA_ROOTINFO_PATH=/etc/hccl_rootinfo.json','export PYTHONDONTWRITEBYTECODE=1',
    'cd '+shlex.quote(str(root)),'exec '+shlex.join([sys.executable,str(worker)])]
report={'host':host,'node_rank':node,'revision':revision,'variant':selected,'attempt':attempt,
        'log_root':str(logs),'run_root':str(run_root),'npu_launched':None,'status':'FAIL'}
observations=[];stop=threading.Event()
with (logs/'phase-worker.log').open('wb') as capture:
    process=subprocess.Popen(['bash','-lc','\n'.join(command)],stdin=subprocess.DEVNULL,
        stdout=capture,stderr=subprocess.STDOUT,start_new_session=True)
    report['worker_pid']=process.pid
    (logs/'receipt.json').write_text(json.dumps(report,indent=2))
    watch=threading.Thread(target=watch_phase,args=(process.pid,stop,observations),daemon=True);watch.start()
    try:
        code=process.wait(timeout=710)
    except subprocess.TimeoutExpired:
        process.send_signal(signal.SIGTERM)
        try:code=process.wait(timeout=20)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid,signal.SIGKILL);code=process.wait(timeout=5);report['cleanup_indeterminate']=True
        report['outer_timeout']=True
    finally:
        stop.set();watch.join(timeout=15)
report['exit_code']=code
report['monitor']=watch_summary(observations)
report['monitor']['thread_stopped']=not watch.is_alive()
if watch.is_alive():report['monitor']['performance_valid']=False
(logs/'occupancy-observations.json').write_text(json.dumps(observations,indent=2))
text=(logs/'phase-worker.log').read_text(encoding='utf-8',errors='replace')
if re.search(r'^Run '+selected+' on node '+str(node)+r' port \d+\r?$',text,re.M):report['npu_launched']=True
elif code!=0 and not report.get('outer_timeout'):report['npu_launched']=False
if code==0:
    try:report.update(collect_plain_node(root,run_root,node,expected_builds,selected=selected))
    except Exception as error:
        (logs/'analysis-error.log').write_text(traceback.format_exc())
        report.update(status='FAIL',analysis_error=type(error).__name__)
remaining=[];native=str(folder/'combine_distributed_host').encode();port=str(29930+list(variants.VARIANTS).index(selected)).encode()
for path in Path('/proc').glob('[0-9]*/cmdline'):
    try:
        parts=path.read_bytes().split(b'\0')
        if native in parts and port in parts:remaining.append(int(path.parent.name))
    except OSError:pass
report['own_ranks_remaining']=remaining
if remaining or report.get('cleanup_indeterminate'):report['status']='FAIL'
report['correctness_status']=report['status']
if report['status']=='PASS' and not report['monitor']['performance_valid']:report['status']='CONTAMINATED'
(logs/'node-summary.json').write_text(json.dumps(report,indent=2))
print('CZD_VARIANTS_CLEAN_NODE '+json.dumps(report,sort_keys=True))
'''


def program(host,node,prepared,run_name,selected,attempt):
    helper=Path(__file__).with_name('combine_a1c7be3_variants_collect.py').read_text(encoding='utf-8')
    helper=helper.replace('    from combine_each_clock_analyze import read_clock_rank\n','')
    clock=Path(__file__).with_name('combine_each_clock_analyze.py').read_text(encoding='utf-8')
    watch=Path(__file__).with_name('combine_a1c7be3_conflict_watch.py').read_text(encoding='utf-8')
    prelude=('host='+repr(host)+'\nnode='+repr(node)+'\nrevision='+repr(REVISION)+'\ndestination='+repr(DESTINATION)+
        '\nexpected='+repr(VARIANTS)+'\nexpected_builds='+repr(prepared['nodes'][node]['builds'])+
        '\nsdk_hash='+repr(SDK_HASH)+'\nrun_name='+repr(run_name)+'\nselected='+repr(selected)+'\nattempt='+repr(attempt)+'\n')
    return prelude+clock+'\n'+helper+'\n'+watch+'\n'+RUN


def compact_node(node):
    output={k:node[k] for k in ('host','node_rank','status','revision','variant','attempt','log_root','run_root',
        'report_path','exit_code','npu_launched','own_ranks_remaining','correctness_status','analysis_error','outer_timeout',
        'cleanup_indeterminate','reason','monitor') if k in node}
    output['checks']={name:{k:v for k,v in row.items() if k!='clock_checks'} for name,row in node.get('checks',{}).items()}
    return output


def emit(result):
    SUMMARY.write_text(json.dumps(result,indent=2),encoding='utf-8')
    output={k:v for k,v in result.items() if k not in ('attempts','availability','accepted','nodes')}
    output['nodes']=[compact_node(n) for n in result.get('nodes',[])]
    output['attempts']=[{'variant':row['variant'],'attempt':row['attempt'],'accepted':row['accepted'],
        'nodes':[compact_node(n) for n in row['nodes']]} for row in result['attempts']]
    if result['status']!='PASS':
        output={k:output[k] for k in ('status','revision','run_name','npu_launched','launch_state','reason',
            'completed_variants','excluded_run') if k in output}
        output['last_attempt']=[{k:n[k] for k in ('host','status','log_root','correctness_status','exit_code','monitor','own_ranks_remaining','analysis_error','reason') if k in n}
                                for n in result['attempts'][-1]['nodes']] if result['attempts'] else []
    text=json.dumps(output,sort_keys=True)
    assert len(text.encode())<(60000 if result['status']=='PASS' else 3800)
    print(text,file=sys.stdout if result['status']=='PASS' else sys.stderr)
    return 0 if result['status']=='PASS' else 1


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    assert args['revision']==REVISION and args['excluded_run']==EXCLUDED_RUN
    prepared=json.loads(Path('combine-6162-a1c7be3-variants-prepared.json').read_text(encoding='utf-8'))
    assert prepared['status']=='PASS' and prepared['revision']==REVISION and prepared['hosts']==list(HOSTS)
    assert prepared['variants']==VARIANTS
    for name in VARIANTS:assert prepared['nodes'][0]['builds'][name]['hashes']==prepared['nodes'][1]['builds'][name]['hashes']
    result={'status':'BLOCKED','revision':REVISION,'hosts':list(HOSTS),'variants':VARIANTS,
        'run_name':'combine-6162-a1c7be3-clean-'+uuid.uuid4().hex[:12],'excluded_run':{'run_name':EXCLUDED_RUN,
        'reason':'USER_REPORTED_PROCESS_CONFLICT','performance_valid':False},'npu_launched':False,'launch_state':'PRELAUNCH',
        'world':16,'tokens_per_rank':256,'hidden':5120,'topk':6,'dtype':'BF16','aivs':16,'shared':0,'rms':False,
        'iterations':30,'warmup':10,'measured':20,'clock_align':1,'clock_align_mode':'each',
        'metric':'Exact named Combine msprof Task Duration(us), per-epoch maximum over 16 ranks',
        'availability':[],'attempts':[],'accepted':{},'completed_variants':[]}
    Path('combine-6162-a1c7be3-excluded-runs.json').write_text(json.dumps({
        'revision':REVISION,'excluded_runs':[result['excluded_run']],'retest_run':result['run_name']},indent=2),encoding='utf-8')
    deadline=time.monotonic()+4800
    for name in VARIANTS:
        for attempt in range(1,4):
            if deadline-time.monotonic()<1000:
                result['reason']='BOUNDED_RUN_TIME_EXHAUSTED';return emit(result)
            with ThreadPoolExecutor(max_workers=2) as pool:states=list(pool.map(occupancy.wait_host,HOSTS))
            result['availability'].append({'variant':name,'attempt':attempt,'hosts':states})
            SUMMARY.write_text(json.dumps(result,indent=2),encoding='utf-8')
            if not all(s.get('safe_to_use') is True for s in states):
                result['reason']='OCCUPANCY_INDETERMINATE' if any(s.get('status') not in ('idle','busy') for s in states) else 'DEVICES_OCCUPIED'
                return emit(result)
            result.update(launch_state='PENDING_REMOTE_RESULTS',npu_launched=None)
            SUMMARY.write_text(json.dumps(result,indent=2),encoding='utf-8')
            def run(item):
                node,host=item
                return runner.remote_program(host,program(host,node,prepared,result['run_name'],name,attempt),'CZD_VARIANTS_CLEAN_NODE ',790)
            with ThreadPoolExecutor(max_workers=2) as pool:nodes=list(pool.map(run,enumerate(HOSTS)))
            result['launch_state']='REMOTE_RESULTS_RECEIVED'
            result['npu_launched']=True if any(n.get('npu_launched') is True for n in nodes) else None
            accepted=all(n.get('status')=='PASS' and n.get('monitor',{}).get('performance_valid') is True for n in nodes)
            result['attempts'].append({'variant':name,'attempt':attempt,'accepted':accepted,'nodes':nodes})
            SUMMARY.write_text(json.dumps(result,indent=2),encoding='utf-8')
            if accepted:
                result['accepted'][name]=nodes;result['completed_variants'].append(name);break
            if not all(n.get('status') in ('PASS','CONTAMINATED') and n.get('correctness_status')=='PASS' and not n.get('own_ranks_remaining') for n in nodes):
                result.update(status='FAIL',reason='NATIVE_RUN_OR_VALIDATION_FAILED');return emit(result)
            if attempt==3:result['reason']='REPEATED_CONFLICT_OR_INDETERMINATE_MONITOR';return emit(result)
    aggregate=[]
    for node,host in enumerate(HOSTS):
        aggregate.append({'host':host,'node_rank':node,'status':'PASS','own_ranks_remaining':[],
            'native_report':{'node':node,'master':'7.248.102.61','phases':{
                name:result['accepted'][name][node]['native_report']['phases'][name] for name in VARIANTS}},
            'checks':{name:result['accepted'][name][node]['checks'][name] for name in VARIANTS}})
    native=compare_native_reports(aggregate,result['run_name']);result['native_summary']=native
    phases={}
    for name,flags in VARIANTS.items():
        nodes=result['accepted'][name]
        assert nodes[0]['native_report']['phases'][name]['hashes']==nodes[1]['native_report']['phases'][name]['hashes']
        samples={rank:nodes[rank//8]['native_report']['phases'][name]['samples_us'][str(rank)] for rank in range(16)}
        maxima=[max(v[i] for v in samples.values()) for i in range(20)]
        stat=summarize(maxima);clocks,_=phase_clocks([n['checks'][name] for n in nodes],10,30)
        clocks.pop('release_skew_by_epoch',None)
        for key,full in (('p50_us','median_us'),('mean_us','mean_us'),('p95_us','p95_us')):
            assert math.isclose(native['results'][name][key],stat[full],rel_tol=0,abs_tol=1e-10)
        phases[name]={'status':'PASS','flags':flags,'hashes':nodes[0]['native_report']['phases'][name]['hashes'],
            'statistics':stat,'epoch_maxima_us':maxima,'clock_alignment':clocks,
            'rank_medians_us':{str(rank):statistics.median(v) for rank,v in samples.items()},
            'checked_rank_rounds':480,'retained_rank_samples':320,'performance_valid':True,
            'accepted_attempt':nodes[0]['attempt'],'monitor':[n['monitor'] for n in nodes]}
    for name,phase in phases.items():
        phase['change_pct_vs_v0']={k:100*(phase['statistics'][k]/phases['v0']['statistics'][k]-1) for k in ('median_us','mean_us','p95_us')}
    result['phases']=phases;result['fastest']=min(phases,key=lambda name:phases[name]['statistics']['median_us'])
    assert result['fastest']==native['fastest']
    result['nodes']=aggregate
    result['status']='PASS';return emit(result)


if __name__=='__main__':
    try:sys.exit(main())
    except Exception as error:
        print(json.dumps({'status':'BLOCKED','category':type(error).__name__,'launch_state':'INSPECT_SAVED_RECEIPTS'}),file=sys.stderr)
        sys.exit(1)
