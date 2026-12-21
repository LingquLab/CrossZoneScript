"""Collect only the requested plain 30/10 and light 13/3 WQE32 runs."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import argparse
import json
import sys
import uuid
import combine_ep16_correctness as runner
import combine_ep16_perf as baseline
import combine_ep16_wait as occupancy
from combine_00d682d_light_analyze import summarize
from combine_each_clock_merge import phase_clocks
from combine_00d682d_light_clock_merge import merge_light_clocks
from combine_00d682d_light_prepare import REVISION,HOSTS,POINTS,SDK_HASH

SUMMARY=Path('combine-6162-00d682d-light-performance-summary.json')
CONFIG={'baseline':{'iterations':30,'warmup':10,'measured':20,'port':29922,'kernel':'pooled_combine_snapshot'},
        'light':{'iterations':13,'warmup':3,'measured':10,'port':29923,'kernel':'pooled_combine_snapshot_light'}}


def program(prepared,node,host,phase,run_name):
    config=CONFIG[phase];light=phase=='light';build=prepared[phase+'_builds'][node]
    target=baseline.TARGET
    edits=[('/home/cyj/DeepGEMM-Ascend-combine-30734fba0783',prepared['destination']),
           ('30734fba0783ca100ed870a3d8d99407ce8a6bc3',REVISION),
           ('440106ccff57711592faa0db9c2fc829673a89fae6f112fbf271194bae80c313',build['combine.o']['sha256']),
           ('c5e7a7aeb452dc52a3c8384ac5973e4da6479398bae3a069945b5df1ca578dd0',build['combine_distributed_host']['sha256']),
           ('[-262144:]','[-8388608:]'),("profile = phase=='profile'",'profile = True'),
           ('count = 60 if profile else 2','count = '+str(config['iterations'])+'\nwarmup = '+str(config['warmup'])),
           ('port = 29823 if profile else 29822','port = '+str(config['port'])),
           ("'--iterations',str(count),","'--iterations',str(count),'--warmup',str(warmup),'--clock-align','1','--clock-align-mode','each',"),
           ('assert shutil.disk_usage(logs).free > 2*1024**3','assert shutil.disk_usage(logs).free > 512*1024**2')]
    if light:
        edits += [('.build/pooled_combine','.build/pooled_combine_light'),
                  ('"--ai-core=off"','"--ai-core=on","--aic-metrics=PipeUtilization"')]
    for old,new in edits:
        assert old in target,old
        target=target.replace(old,new)
    before='if profile and ok:'
    assert before in target
    target=target.replace(before,"""if ok:
    try:
        report['clock_checks']=[read_clock_rank(results[0].parent/('rank_'+str(rank)+'.log'),rank,warmup,count,phase=='light')
                                for rank in range(node*8,node*8+8)]
    except (OSError,ValueError,AssertionError) as error:
        report['clock_failure']=str(error)[:160]
        ok=False
if profile and ok:""")
    analyzer=Path(__file__).with_name('combine_00d682d_light_analyze.py').read_text(encoding='utf-8')
    if not light:
        analyzer+='\ndef read_rank(directory,rank):\n    return official_samples(directory,rank,10,20,"pooled_combine_snapshot")\n'
    clock=Path(__file__).with_name('combine_each_clock_analyze.py').read_text(encoding='utf-8')
    return ('host='+repr(host)+'\nnode='+repr(node)+'\nphase='+repr(phase)+'\nrun_name='+repr(run_name)+
            '\nimport socket\nwith socket.socket() as task_socket:\n    task_socket.bind(("0.0.0.0",'+str(config['port'])+'))\n'+
            analyzer+'\n'+clock+'\n'+target)


def compact_node(node):
    return {key:node[key] for key in ('host','status','node_rank','source_commit','launcher_exit_code','launcher_status',
            'round_passes','passed_ranks','log_root','log_dir','cleanup_errors','own_ranks_remaining',
            'profile_failure','clock_failure','errors','reason','npu_launched') if key in node}


def emit(result):
    SUMMARY.write_text(json.dumps(result,indent=2),encoding='utf-8')
    output={key:value for key,value in result.items() if key!='phases'};output['phases']={}
    for phase,data in result['phases'].items():
        row={key:value for key,value in data.items() if key not in ('nodes','entry_skew_records','host_timing_by_rank')}
        row['clock_alignment']=dict(row.get('clock_alignment',{}));row['clock_alignment'].pop('release_skew_by_epoch',None)
        row['nodes']=[compact_node(node) for node in data['nodes']]
        output['phases'][phase]=row
    if result['status']!='PASS':
        output['phases']={phase:{'status':row.get('status'),'nodes':row['nodes']} for phase,row in output['phases'].items()}
    text=json.dumps(output,sort_keys=True)
    if len(text.encode())>52000:
        for row in output['phases'].values():row.pop('stage_by_rank',None)
    text=json.dumps(output,sort_keys=True)
    if result['status']!='PASS' and len(text.encode())>3200:
        output['phases']={phase:{'status':row.get('status'),'log_roots':[node.get('log_root') for node in row['nodes']],
            'failures':[{k:n[k] for k in ('host','profile_failure','clock_failure','reason') if k in n} for n in row['nodes']]}
            for phase,row in output['phases'].items()}
        text=json.dumps(output,sort_keys=True)
    assert len(text.encode())<(60000 if result['status']=='PASS' else 3800)
    print(text,file=sys.stdout if result['status']=='PASS' else sys.stderr)
    return 0 if result['status']=='PASS' else 1


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    prepared=json.loads(Path('combine-6162-00d682d-light-prepared.json').read_text(encoding='utf-8'))
    assert prepared['revision']==args['revision']==REVISION and prepared['status']=='PASS'
    assert prepared['hosts']==list(HOSTS) and prepared['archive_eol']=='LF' and prepared['wqe_batch']==32
    assert prepared['modes']==['baseline','light'] and prepared['light_record_bytes']==128
    assert prepared['light_point_names']==list(POINTS) and prepared['light_output_bytes_per_rank_epoch']==2048
    for mode in CONFIG:
        rows=prepared[mode+'_builds'];assert [row['host'] for row in rows]==list(HOSTS)
        assert all(row['status']=='PASS' and row['tilexr_library_sha256']==SDK_HASH for row in rows)
        assert all(len({row[name]['sha256'] for row in rows})==1 for name in ('combine.o','combine_distributed_host'))
    result={'status':'RUNNING','revision':REVISION,'hosts':list(HOSTS),'world':16,'tokens_per_rank':256,
            'hidden':5120,'topk':6,'dtype':'BF16','aivs':16,'shared':0,'rms':False,'wqe_batch':32,
            'clock_align':1,'clock_align_mode':'each','npu_launched':False,'phases':{},
            'metric':'msprof exact named Combine Task Duration(us), per-iteration maximum over 16 ranks',
            'run_name':'combine-6162-00d682d-bs256-light-'+uuid.uuid4().hex[:12]}
    for phase,config in CONFIG.items():
        result['current_phase']=phase;SUMMARY.write_text(json.dumps(result,indent=2),encoding='utf-8')
        with ThreadPoolExecutor(max_workers=2) as pool:states=list(pool.map(occupancy.wait_host,HOSTS))
        if not all(row.get('safe_to_use') is True for row in states):
            result.update(status='BLOCKED',reason='OCCUPANCY_NOT_IDLE',
                          occupancy=[{key:row.get(key) for key in ('host','status','safe_to_use','error','wait')} for row in states])
            return emit(result)
        def run(item):
            node,host=item
            return runner.remote_program(host,program(prepared,node,host,phase,result['run_name']),'CZD_EP16_PERF_NODE ',850)
        result['launch_state']='PENDING_REMOTE_RESULTS'
        SUMMARY.write_text(json.dumps(result,indent=2),encoding='utf-8')
        with ThreadPoolExecutor(max_workers=2) as pool:nodes=list(pool.map(run,enumerate(HOSTS)))
        if any(row.get('npu_launched') is True for row in nodes):result['npu_launched']=True
        elif not all(row.get('npu_launched') is False for row in nodes):result['npu_launched']=None
        result['launch_state']='REMOTE_RESULTS_RECEIVED'
        data={'status':'PASS' if all(row.get('status')=='PASS' for row in nodes) else 'FAIL','nodes':nodes,
              **{key:config[key] for key in ('iterations','warmup','measured','kernel')}}
        result['phases'][phase]=data
        if data['status']!='PASS':
            result.update(status='FAIL',reason=phase.upper()+'_FAILED');return emit(result)
        data['clock_alignment'],clock_rows=phase_clocks(nodes,config['warmup'],config['iterations'])
        data['host_timing_by_rank']={str(row['rank']):{k:v for k,v in row.items() if k.startswith('host_')} for row in clock_rows}
        profiles=sorted([p for node in nodes for p in node['profiles']],key=lambda p:p['rank'])
        assert [p['rank'] for p in profiles]==list(range(16))
        assert all(p['kernel']==config['kernel'] and len(p['samples_us'])==config['measured'] for p in profiles)
        data['critical_rank_statistics']=summarize([max(p['samples_us'][i] for p in profiles) for i in range(config['measured'])])
        data['rank_medians_us']={str(p['rank']):p['statistics']['median_us'] for p in profiles}
        slow=max(profiles,key=lambda p:p['statistics']['median_us']);data['critical_rank']=slow['rank']
        if phase=='light':
            assert sum(p['checked_trace_records'] for p in profiles)==3328
            data.update(merge_light_clocks(profiles,clock_rows))
            data.update(trace_kind='light',trace_record_bytes=128,clock_ticks_per_us=1000,
                        checked_trace_records=3328,retained_trace_records=sum(p['retained_trace_records'] for p in profiles),
                        stage_by_rank={str(p['rank']):p['stage_us'] for p in profiles},critical_rank_stage_us=slow['stage_us'],
                        span_to_msprof_ratios={str(p['rank']):p['span_to_msprof_ratio'] for p in profiles},
                        pipeline_means=slow['pipeline_means'],representative=slow['representative'],scope=slow['scope'])
        SUMMARY.write_text(json.dumps(result,indent=2),encoding='utf-8')
    result['status']='PASS';return emit(result)


if __name__=='__main__':
    try:sys.exit(main())
    except Exception as exc:
        print(json.dumps({'status':'BLOCKED','category':type(exc).__name__,'launch_state':'INSPECT_SAVED_RECEIPTS'}),file=sys.stderr)
        sys.exit(1)
