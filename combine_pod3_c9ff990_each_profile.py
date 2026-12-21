"""Run the exact 512-byte Trace candidate on the selected POD3 pair."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import argparse
import json
import sys
import uuid
import combine_ep16_correctness as runner
import combine_ep16_perf as baseline
import combine_ep16_wait as occupancy
from combine_ep16_perf_analyze import summarize
from combine_each_clock_merge import phase_clocks, merge_trace_clocks

HOSTS = ()
SUMMARY = Path('combine-pod3-c9ff990-each-performance-summary.json')
PORTS = {'correctness':29912, 'baseline':29913, 'trace':29914}


def program(prepared, node, host, phase, run_name):
    traced = phase == 'trace'
    build = prepared['builds' if traced else 'baseline_builds'][0]
    target = baseline.TARGET
    changes = [
        ('/home/cyj/DeepGEMM-Ascend-combine-30734fba0783', prepared['destination']),
        ('30734fba0783ca100ed870a3d8d99407ce8a6bc3', prepared['revision']),
        ('440106ccff57711592faa0db9c2fc829673a89fae6f112fbf271194bae80c313', build['combine.o']['sha256']),
        ('c5e7a7aeb452dc52a3c8384ac5973e4da6479398bae3a069945b5df1ca578dd0', build['combine_distributed_host']['sha256']),
        ('7.248.102.61', HOSTS[0]),
        ('[-262144:]', '[-8388608:]'),
        ("profile = phase=='profile'", "profile = phase in ('baseline','trace')"),
        ('port = 29823 if profile else 29822', 'port = '+str(PORTS[phase])),
        ('count = 60 if profile else 2', "count = 53 if phase=='trace' else (60 if profile else 2)\nwarmup = 3 if phase=='trace' else (10 if profile else 0)"),
        ("'--iterations',str(count),", "'--iterations',str(count),'--warmup',str(warmup),'--clock-align','1','--clock-align-mode','each',"),

        ('assert shutil.disk_usage(logs).free > 2*1024**3',
         'assert shutil.disk_usage(logs).free > 512*1024**2'),
    ]
    if traced:
        changes += [('.build/pooled_combine', '.build/pooled_combine_trace'),
                    
                    ('"--ai-core=off"', '"--ai-core=on","--aic-metrics=PipeUtilization"')]
    for old, new in changes:
        assert old in target, old
        target = target.replace(old, new)
    clock_code = Path(__file__).with_name('combine_each_clock_analyze.py').read_text(encoding='utf-8')
    target = target.replace('if profile and ok:', '''if ok:
    try:
        report['clock_checks']=[read_clock_rank(results[0].parent/('rank_'+str(rank)+'.log'),rank,warmup,count,phase=='trace')
                                for rank in range(node*8,node*8+8)]
    except (ValueError,OSError,AssertionError) as error:
        report['clock_failure']=str(error)[:160]
        ok=False
if profile and ok:''')
    analysis = Path(__file__).with_name('combine_ep16_perf_analyze.py').read_text(encoding='utf-8')
    if traced:
        analysis = analysis.replace('def read_rank(', 'def official_samples(')
        coarse = Path(__file__).with_name('combine_6364_trace_analyze.py').read_text(encoding='utf-8')
        for old,new in [('measured=10','measured=50'),("'expected':208","'expected':848"),('range(1,14)','range(1,54)'),('range(4,14)','range(4,54)'),("'retained_trace_records':160", "'retained_trace_records':800")]:
            assert old in coarse, old
            coarse=coarse.replace(old,new)
        analysis += '\n'+coarse.replace('def read_rank(', 'def coarse_read_rank(')
        analysis += '\n'+Path(__file__).with_name('combine_c9ff990_trace_analyze.py').read_text(encoding='utf-8')
    return ('host='+repr(host)+'\nnode='+repr(node)+'\nphase='+repr(phase)+
            '\nrun_name='+repr(run_name)+'\nimport socket\n'+
            'with socket.socket() as task_socket:\n'+
            '    task_socket.bind(("0.0.0.0",'+str(PORTS[phase])+'))\n'+analysis+'\n'+clock_code+'\n'+target)


def compact_node(node):
    return {key:node[key] for key in ('host','status','node_rank','source_commit',
            'launcher_exit_code','launcher_status','round_passes','passed_ranks',
            'log_root','log_dir','cleanup_errors','own_ranks_remaining','profile_failure',
            'errors','reason','npu_launched','clock_failure') if key in node}


def emit(result):
    SUMMARY.write_text(json.dumps(result, indent=2), encoding='utf-8')
    output = {key:value for key,value in result.items() if key != 'phases'}
    output['phases'] = {}
    for phase, data in result.get('phases', {}).items():
        output['phases'][phase] = {key:value for key,value in data.items() if key != 'nodes'}
        output['phases'][phase]['nodes'] = [compact_node(node) for node in data.get('nodes', [])]
        output['phases'][phase].pop('host_timing_by_rank',None)
        output['phases'][phase].pop('entry_skew_records',None)
        output['phases'][phase].get('clock_alignment',{}).pop('release_skew_by_epoch',None)
    text = json.dumps(output, sort_keys=True)
    if len(text.encode('utf-8')) > 52000:
        for phase in output['phases'].values():
            phase.pop('stage_by_rank', None)
    text = json.dumps(output, sort_keys=True)
    if len(text.encode('utf-8')) > 52000:
        for phase in output['phases'].values():
            phase.pop('detail_median_us_by_rank', None)
            phase.pop('last_ready_rank_counts_by_rank', None)
    text = json.dumps(output, sort_keys=True)
    if len(text.encode('utf-8')) > 52000:
        for phase in output['phases'].values():
            for lane in phase.get('representative', {}).get('lanes', []):
                lane.pop('detail_us', None)
                lane.pop('detail_counts', None)
    text = json.dumps(output, sort_keys=True)
    if result['status'] != 'PASS':
        # Keep failed direct-result stderr below the Bridge diagnostic envelope.
        for phase in output['phases'].values():
            for key in ('stage_by_rank','representative','pipeline_means'):
                phase.pop(key, None)
        text = json.dumps(output, sort_keys=True)
        if len(text.encode('utf-8')) > 3000:
            output['phases'] = {phase:{'status':data.get('status'),
                              'log_roots':[node.get('log_root') for node in data.get('nodes', [])],
                              'profile_failures':[node.get('profile_failure') for node in data.get('nodes', [])]}
                               for phase,data in output['phases'].items()}
            text = json.dumps(output, sort_keys=True)
    if len(text.encode('utf-8')) > 52000:
        for phase in output['phases'].values():
            for lane in phase.get('representative', {}).get('lanes', []):
                for key in ('progress_counts','inner_cq_counts','ready_observed_us'):
                    lane.pop(key,None)
    text=json.dumps(output,sort_keys=True)
    if len(text.encode('utf-8')) > 52000:
        for phase in output['phases'].values():
            phase['critical_epoch_diagnostics']=phase.get('critical_epoch_diagnostics',[])[:1]
            phase['aligned_slow_epochs']=phase.get('aligned_slow_epochs',[])[:1]
    text=json.dumps(output,sort_keys=True)
    assert len(text.encode('utf-8')) < 60000
    print(text, file=sys.stdout if result['status'] == 'PASS' else sys.stderr)
    return 0 if result['status'] == 'PASS' else 1


def main():
    global HOSTS
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    prepared = json.loads(Path('combine-pod3-c9ff990-each-prepared.json').read_text(encoding='utf-8'))
    assert prepared['status'] == 'PASS' and prepared['archive_eol'] == 'LF'
    assert prepared['revision'] == args['revision'] == 'c9ff990497a45de5e06e658488e5e6767f80e101'
    first=json.loads(Path('combine-pod3-57665ca-each-performance-summary.json').read_text(encoding='utf-8'))
    assert first['status']=='PASS' and first['revision']=='57665cac19a30792517a14469317aa35250eff8a'
    assert first['clock_align_mode']=='each' and first['hosts']==prepared['hosts']
    HOSTS = tuple(prepared['hosts'])
    assert len(HOSTS) == len(set(HOSTS)) == 2
    assert all(host in tuple('7.248.102.'+str(i) for i in range(57,65)) for host in HOSTS)
    from combine_pod3_c9ff990_each_prepare import DETAIL_NAMES, METRIC_NAMES, DIAGNOSTIC_NAMES
    assert prepared['trace_record_bytes'] == 512 and prepared['trace_detail_names'] == list(DETAIL_NAMES)
    assert prepared['trace_ready_stamp_bytes'] == 128 and prepared['trace_metric_names'] == list(METRIC_NAMES)
    assert prepared['trace_diagnostic_names'] == list(DIAGNOSTIC_NAMES) and prepared['ready_observation_stride_bytes'] == 128
    for key in ('builds','baseline_builds'):
        assert [item['host'] for item in prepared[key]] == list(HOSTS)
        for name in ('combine.o','combine_distributed_host'):
            assert len({item[name]['sha256'] for item in prepared[key]}) == 1
    assert len({item['tilexr_library_sha256'] for key in ('builds','baseline_builds')
                for item in prepared[key]}) == 1
    result = {'status':'RUNNING','revision':prepared['revision'],'hosts':list(HOSTS),
              'world':16,'tokens_per_rank':256,'hidden':5120,'topk':6,'aivs':16,
              'dtype':'BF16','shared':0,'rms':False,'clock_align_mode':'each','npu_launched':False,'phases':{},
              'metric':'msprof Task Duration(us), per-iteration maximum over 16 ranks'}
    run_name = 'combine-pod3-c9ff990-each-bs256-profile-'+uuid.uuid4().hex[:12]
    result['run_name'] = run_name
    for phase in ('correctness','baseline','trace'):
        result['current_phase'] = phase
        SUMMARY.write_text(json.dumps(result, indent=2), encoding='utf-8')
        with ThreadPoolExecutor(max_workers=2) as pool:
            states = list(pool.map(occupancy.wait_host, HOSTS))
        if not all(item.get('safe_to_use') is True for item in states):
            result.update(status='BLOCKED',reason='DEVICES_OCCUPIED',
                          occupancy=[{'host':item['host'],'status':item.get('status'),
                                      'safe_to_use':item.get('safe_to_use',False)} for item in states])
            return emit(result)
        def run(item):
            node, host = item
            return runner.remote_program(host, program(prepared,node,host,phase,run_name),
                                         'CZD_EP16_PERF_NODE ', 850)
        with ThreadPoolExecutor(max_workers=2) as pool:
            nodes = list(pool.map(run, enumerate(HOSTS)))
        result['npu_launched'] |= any(item.get('npu_launched') for item in nodes)
        data = {'status':'PASS' if all(item.get('status') == 'PASS' for item in nodes) else 'FAIL',
                'nodes':nodes}
        result['phases'][phase] = data
        if data['status'] != 'PASS':
            result.update(status='FAIL',reason=phase.upper()+'_FAILED')
            return emit(result)
        warmup = {'correctness':0,'baseline':10,'trace':3}[phase]
        iterations = {'correctness':2,'baseline':60,'trace':53}[phase]
        data['clock_alignment'],clock_rows = phase_clocks(nodes,warmup,iterations)
        data['host_timing_by_rank'] = {str(row['rank']):{k:v for k,v in row.items() if k.startswith('host_')} for row in clock_rows}
        if phase != 'correctness':
            profiles = [item for node in nodes for item in node['profiles']]
            assert sorted(item['rank'] for item in profiles) == list(range(16))
            count = 50
            data['warmup'] = 3 if phase == 'trace' else 10
            data['measured'] = count
            data['critical_rank_statistics'] = summarize([
                max(item['samples_us'][index] for item in profiles) for index in range(count)])
            data['rank_medians_us'] = {str(item['rank']):item['statistics']['median_us'] for item in profiles}
            slow = max(profiles, key=lambda item:item['statistics']['median_us'])
            data['critical_rank'] = slow['rank']
            if phase == 'trace':
                data['stage_by_rank'] = {str(item['rank']):item['stage_us'] for item in profiles}
                data['clock_ticks_per_us'] = 1000
                data['span_to_msprof_ratios'] = {str(item['rank']):item['span_to_msprof_ratio'] for item in profiles}
                data['retained_trace_records'] = sum(item['retained_trace_records'] for item in profiles)
                data['representative'] = slow['representative']
                data['pipeline_means'] = slow['pipeline_means']
                data['trace_record_bytes'] = 512
                data['detail_us'] = slow['detail_us']
                for key in ('send_path_us_by_role','d5_counts_by_role','first_to_last_data_wqe_us'):
                    data[key]=slow[key]
                data['detail_counts'] = slow['detail_counts']
                data['last_ready_rank_counts'] = slow['last_ready_rank_counts']
                data['last_ready_rank_counts_by_rank'] = {str(item['rank']):item['last_ready_rank_counts'] for item in profiles}
                data['ready_to_first_reduce_us'] = slow['ready_to_first_reduce_us']
                data['detail_scope'] = slow['detail_scope']
                data['ready_stamp_bytes'] = 128
                data['ready_stamps_checked'] = sum(item['ready_stamps_checked'] for item in profiles)
                data['progress_counts_by_role'] = slow['progress_counts_by_role']
                data['reduce_stop_us'] = slow['reduce_stop_us']
                data['milestone_interval_us'] = slow['milestone_interval_us']
                critical = []
                for index in range(count):
                    winner = max(sorted(profiles,key=lambda item:item['rank']),key=lambda item:item['samples_us'][index])
                    critical.append(winner['epoch_diagnostics'][index])
                data['critical_epoch_diagnostics'] = sorted(critical,key=lambda item:item['task_duration_us'],reverse=True)[:3]

                data['init_breakdown_us_by_role'] = slow['init_breakdown_us_by_role']
                data['inner_cq_counts'] = slow['inner_cq_counts']
                data['ready_observations_checked'] = 53*16*8*16
                data.update(merge_trace_clocks(profiles,clock_rows))
                data['critical_rank_stage_us'] = slow['stage_us']
                data['detail_median_us_by_rank'] = {
                    str(item['rank']):{name:metric['median'] for name,metric in item['detail_us'].items()}
                    for item in profiles}
        SUMMARY.write_text(json.dumps(result, indent=2), encoding='utf-8')
    result['status'] = 'PASS'
    return emit(result)


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as error:
        print(json.dumps({'status':'BLOCKED','category':type(error).__name__}),file=sys.stderr)
        sys.exit(1)
