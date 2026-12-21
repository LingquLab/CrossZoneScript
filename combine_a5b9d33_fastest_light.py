"""Use the unified --light command only for the winner of the saved plain run."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import argparse
import json
import statistics
import sys
import combine_ep16_correctness as runner
import combine_ep16_wait as occupancy
from combine_a5b9d33_variants_prepare import REVISION,HOSTS,DESTINATION,VARIANTS,SDK_HASH,OPTIMIZATIONS
from combine_each_clock_merge import phase_clocks
from combine_00d682d_light_clock_merge import merge_light_clocks
from combine_00d682d_light_analyze import summarize

SUMMARY=Path('combine-6162-a5b9d33-fastest-light-summary.json')
RUN=r'''from pathlib import Path
import hashlib,json,os,re,shlex,shutil,signal,subprocess,sys,threading,traceback
root=Path(destination)
deployment=json.loads((root/'.combine-deployment.json').read_text())
assert deployment['commit']==revision
# The unified light command compiles again: verify its tracked input snapshot.
for relative,digest in deployment['files'].items():
    assert hashlib.sha256((root/relative).read_bytes()).hexdigest()==digest,'SOURCE_MODIFIED'
sys.path.insert(0,str(root/'tests/megamoe_pooled'))
import run_combine_variants as variants
assert list(variants.VARIANTS[winner])==expected_flags
assert list(variants.OPTIMIZATIONS[winner])==expected_optimizations
port=29930+list(variants.VARIANTS).index(winner)+len(variants.VARIANTS)
logs=Path('/home/cyj')/run_name/('light-node'+str(node))
logs.mkdir(parents=True,exist_ok=False)
assert shutil.disk_usage(logs).free>512*1024**2
cann=Path('/usr/local/Ascend/cann-9.2.0');sdk=Path('/home/cyj/combine32-compare/install')
assert hashlib.sha256((sdk/'lib64/libtile-comm.so').read_bytes()).hexdigest()==sdk_hash
setup=next(p for p in (cann/'set_env.sh',cann.parent/'set_env.sh') if p.is_file())
command=['set -e','source '+shlex.quote(str(setup)),
         'export TILEXR_PREFIX='+shlex.quote(str(sdk)),
         'export LD_LIBRARY_PATH='+shlex.quote(str(sdk/'lib64'))+':"${LD_LIBRARY_PATH:-}"',
         'export PATH='+shlex.quote(str(cann/'tools/profiler/bin'))+':"$PATH"',
         'export TILEXR_UDMA_ROOTINFO_PATH=/etc/hccl_rootinfo.json',
         'export PYTHONDONTWRITEBYTECODE=1','cd '+shlex.quote(str(root)),
         'exec '+shlex.join([sys.executable,'tests/megamoe_pooled/run_combine_variants.py','run',str(node),'7.248.102.61','--port','29930','--light',winner])]
report={'host':host,'node_rank':node,'revision':revision,'winner':winner,'flags':expected_flags,'optimizations':expected_optimizations,
        'log_root':str(logs),'npu_launched':None,'status':'FAIL'}
observations=[];stop=threading.Event()
with (logs/'unified-light.log').open('wb') as capture:
    process=subprocess.Popen(['bash','-lc','\n'.join(command)],stdin=subprocess.DEVNULL,
                             stdout=capture,stderr=subprocess.STDOUT,start_new_session=True)
    report['launcher_pid']=process.pid
    (logs/'receipt.json').write_text(json.dumps(report,indent=2))
    watch=threading.Thread(target=watch_phase,args=(process.pid,stop,observations),daemon=True);watch.start()
    try:code=process.wait(timeout=1250)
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
text=(logs/'unified-light.log').read_text(encoding='utf-8',errors='replace')
started=re.findall(r'^Run (v[0-7]) on node '+str(node)+r' port '+str(port)+r'\r?$',text,re.M)
report['started_variants']=started
if started==[winner]:report['npu_launched']=True
elif code!=0 and not report.get('outer_timeout'):report['npu_launched']=False
roots=re.findall(r'^Logs (.+)\r?$',text,re.M);paths=re.findall(r'^Report (.+)\r?$',text,re.M)
if len(roots)==1:
    run_root=Path(roots[0].strip()).resolve()
    if run_root.is_relative_to(variants.ROOT):report['run_root']=str(run_root)
if code==0 and len(paths)==1 and 'run_root' in report:
    try:
        assert Path(paths[0].strip()).resolve()==Path(report['run_root'])/('node'+str(node)+'.json')
        report.update(collect_light_node(root,Path(report['run_root']),node,winner,expected_flags))
    except Exception as error:
        (logs/'analysis-error.log').write_text(traceback.format_exc())
        report.update(status='FAIL',analysis_error=type(error).__name__)
else:report['failure_stage']='UNIFIED_LIGHT_RUN_OR_REPORT'
remaining=[]
native=str(variants.directory(winner,True)/'combine_distributed_host').encode()
for path in Path('/proc').glob('[0-9]*/cmdline'):
    try:
        parts=path.read_bytes().split(b'\0')
        if native in parts and str(port).encode() in parts:remaining.append(int(path.parent.name))
    except OSError:pass
report['own_ranks_remaining']=remaining
if remaining or report.get('cleanup_indeterminate'):report['status']='FAIL'
report['correctness_status']=report['status']
if report['status']=='PASS' and not report['monitor']['performance_valid']:report['status']='CONTAMINATED'
(logs/'node-summary.json').write_text(json.dumps(report,indent=2))
print('CZD_VARIANTS_LIGHT_NODE '+json.dumps(report,sort_keys=True))
'''


def program(host,node,winner,run_name):
    common=Path(__file__).with_name('combine_00d682d_light_analyze.py').read_text(encoding='utf-8').split('\ndef read_rank(',1)[0]
    clock=Path(__file__).with_name('combine_each_clock_analyze.py').read_text(encoding='utf-8')
    watch=Path(__file__).with_name('combine_a5b9d33_conflict_watch.py').read_text(encoding='utf-8')
    collect=Path(__file__).with_name('combine_a5b9d33_light_collect.py').read_text(encoding='utf-8')
    collect=collect.replace('from combine_00d682d_light_analyze import validate_light, interval_stats, official_samples\n','')
    collect=collect.replace('from combine_each_clock_analyze import read_clock_rank\n','')
    return ('host='+repr(host)+'\nnode='+repr(node)+'\nrevision='+repr(REVISION)+'\ndestination='+repr(DESTINATION)+
            '\nwinner='+repr(winner)+'\nexpected_flags='+repr(VARIANTS[winner])+'\nexpected_optimizations='+repr(OPTIMIZATIONS[winner])+'\nsdk_hash='+repr(SDK_HASH)+
            '\nrun_name='+repr(run_name)+'\n'+common+'\n'+clock+'\n'+collect+'\n'+watch+'\n'+RUN)


def emit(result):
    SUMMARY.write_text(json.dumps(result,indent=2),encoding='utf-8')
    output={k:v for k,v in result.items() if k not in ('nodes','availability','entry_skew_records','attempts')}
    output['nodes']=[{k:n[k] for k in ('host','node_rank','status','revision','winner','flags','optimizations','exit_code','log_root','run_root','log_dir',
        'report_path','manifest','binary_bytes','passed_ranks','round_passes','cleanup_errors','npu_launched','own_ranks_remaining',
        'started_variants','monitor','correctness_status','failure_stage','analysis_error','outer_timeout','cleanup_indeterminate','reason') if k in n} for n in result.get('nodes',[])]
    output['attempts']=[{'attempt':row['attempt'],'accepted':row['accepted'],
        'nodes':[{k:n[k] for k in ('host','status','log_root','monitor','correctness_status') if k in n} for n in row['nodes']]}
        for row in result.get('attempts',[])]
    if result['status']!='PASS':
        output={k:output[k] for k in ('status','revision','run_name','winner','flags','npu_launched','launch_state','reason','nodes') if k in output}
    if result['status']!='PASS':
        for node in output.get('nodes',[]):
            for key in ('manifest','binary_bytes','passed_ranks','report_path','log_dir'):node.pop(key,None)
    text=json.dumps(output,sort_keys=True)
    assert len(text.encode())<(60000 if result['status']=='PASS' else 3800)
    print(text,file=sys.stdout if result['status']=='PASS' else sys.stderr)
    return 0 if result['status']=='PASS' else 1


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    plain=json.loads(Path('combine-6162-a5b9d33-variants-clean-summary.json').read_text(encoding='utf-8'))
    assert plain['status']=='PASS' and plain['revision']==args['revision']==REVISION and plain['hosts']==list(HOSTS)
    assert plain['run_name']==args['plain_run_name'] and all(n['status']=='PASS' and not n['own_ranks_remaining'] for n in plain['nodes'])
    winner=min(VARIANTS,key=lambda name:plain['phases'][name]['statistics']['median_us'])
    assert winner==args['variant']==plain['fastest']==plain['native_summary']['fastest']
    assert all(plain['phases'][name]['performance_valid'] is True for name in VARIANTS)
    result={'status':'BLOCKED','revision':REVISION,'hosts':list(HOSTS),'winner':winner,'flags':VARIANTS[winner],'optimizations':OPTIMIZATIONS[winner],
            'plain_run_name':plain['run_name'],'run_name':plain['run_name']+'-light',
            'world':16,'tokens_per_rank':256,'hidden':5120,'topk':6,'dtype':'BF16','aivs':16,'shared':0,'rms':False,
            'iterations':13,'warmup':3,'measured':10,'clock_align':1,'clock_align_mode':'each',
            'kernel':'pooled_combine_snapshot_light','metric':'Exact named Combine msprof Task Duration(us), per-epoch maximum over 16 ranks',
            'trace_record_bytes':128,'output_bytes_per_rank_epoch':2048,'clock_ticks_per_us':1000,
            'npu_launched':False,'launch_state':'PRELAUNCH','availability':[],'attempts':[]}
    for attempt in range(1,4):
        with ThreadPoolExecutor(max_workers=2) as pool:states=list(pool.map(occupancy.wait_host,HOSTS))
        result['availability'].append({'attempt':attempt,'hosts':states})
        SUMMARY.write_text(json.dumps(result,indent=2),encoding='utf-8')
        if not all(s.get('safe_to_use') is True for s in states):
            result['reason']='OCCUPANCY_INDETERMINATE' if any(s.get('status') not in ('idle','busy') for s in states) else 'DEVICES_OCCUPIED'
            return emit(result)
        result.update(launch_state='PENDING_REMOTE_RESULTS',npu_launched=True if result['npu_launched'] is True else None)
        SUMMARY.write_text(json.dumps(result,indent=2),encoding='utf-8')
        def run(item):
            node,host=item
            return runner.remote_program(host,program(host,node,winner,result['run_name']+'-attempt'+str(attempt)),
                                         'CZD_VARIANTS_LIGHT_NODE ',1360)
        with ThreadPoolExecutor(max_workers=2) as pool:nodes=list(pool.map(run,enumerate(HOSTS)))
        result['nodes']=nodes;result['launch_state']='REMOTE_RESULTS_RECEIVED'
        result['npu_launched']=True if result['npu_launched'] is True or any(n.get('npu_launched') is True for n in nodes) else None
        accepted=all(n.get('status')=='PASS' and n.get('monitor',{}).get('performance_valid') is True for n in nodes)
        result['attempts'].append({'attempt':attempt,'accepted':accepted,'nodes':nodes})
        SUMMARY.write_text(json.dumps(result,indent=2),encoding='utf-8')
        if accepted:
            result.update(accepted_attempt=attempt,performance_valid=True);break
        if not all(n.get('status') in ('PASS','CONTAMINATED') and n.get('correctness_status')=='PASS' and not n.get('own_ranks_remaining') for n in nodes):
            result.update(status='FAIL',reason='UNIFIED_LIGHT_RUN_OR_VALIDATION_FAILED');return emit(result)
        if attempt==3:
            result['reason']='REPEATED_CONFLICT_OR_INDETERMINATE_MONITOR';return emit(result)
    assert nodes[0]['manifest']==nodes[1]['manifest']
    clock,rows=phase_clocks(nodes,3,13);clock.pop('release_skew_by_epoch',None);result['clock_alignment']=clock
    profiles=sorted((p for n in nodes for p in n['profiles']),key=lambda p:p['rank'])
    assert [p['rank'] for p in profiles]==list(range(16))
    maxima=[max(p['samples_us'][i] for p in profiles) for i in range(10)]
    result['statistics']=summarize(maxima);result['epoch_maxima_us']=maxima
    result.update(merge_light_clocks(profiles,rows))
    result['rank_medians_us']={str(p['rank']):p['statistics']['median_us'] for p in profiles}
    slow=max(profiles,key=lambda p:p['statistics']['median_us']);result['critical_rank']=slow['rank']
    result['critical_rank_stage_us']=slow['stage_us'];result['representative']=slow['representative']
    result['stage_by_rank']={str(p['rank']):p['stage_us'] for p in profiles}
    result['span_to_msprof_ratios']={str(p['rank']):p['span_to_msprof_ratio'] for p in profiles}
    result['pipeline_means']={**slow['pipeline_means'],'Task Duration(us)':statistics.mean(slow['samples_us'])}
    result['checked_trace_records']=sum(p['checked_trace_records'] for p in profiles)
    result['retained_trace_records']=sum(p['retained_trace_records'] for p in profiles)
    assert result['checked_trace_records']==3328 and result['retained_trace_records']==2560
    result['plain_statistics']=plain['phases'][winner]['statistics']
    result['light_minus_plain_pct']={k:100*(result['statistics'][k]/result['plain_statistics'][k]-1) for k in ('median_us','mean_us','p95_us')}
    result['scope']='Stage timestamps and row/token coverage only; no per-call timers, CQ/Stop attribution or Ready-source observations. Plain and light use different profiler settings.'
    result['status']='PASS';return emit(result)


if __name__=='__main__':
    try:sys.exit(main())
    except Exception as error:
        print(json.dumps({'status':'BLOCKED','category':type(error).__name__,'launch_state':'INSPECT_SAVED_RECEIPTS'}),file=sys.stderr)
        sys.exit(1)
