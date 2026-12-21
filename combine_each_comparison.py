"""Recompute the ordered 57665ca/c9ff990 comparison from saved evidence only."""
from pathlib import Path
import json
import math
import sys
from combine_ep16_perf_analyze import summarize

BASE='57665cac19a30792517a14469317aa35250eff8a'
OPT='c9ff990497a45de5e06e658488e5e6767f80e101'
HOSTS=['7.248.102.61','7.248.102.62']


def load_case(path,revision):
    assert path.stat().st_size<64*1024**2
    data=json.loads(path.read_text(encoding='utf-8'))
    assert data['status']=='PASS' and data['revision']==revision and data['hosts']==HOSTS
    assert data['clock_align_mode']=='each'
    assert (data['world'],data['tokens_per_rank'],data['hidden'],data['topk'],data['aivs'],data['dtype'],data['shared'],data['rms'])==(16,256,5120,6,16,'BF16',0,False)
    result={'revision':revision,'run_name':data['run_name'],'phases':{}}
    profiles_by_phase={}
    for phase,iterations,warmup in (('correctness',2,0),('baseline',60,10),('trace',53,3)):
        item=data['phases'][phase]
        assert item['status']=='PASS' and len(item['nodes'])==2
        for node_index,node in enumerate(item['nodes']):
            assert node['host']==HOSTS[node_index] and node['source_commit']==revision
            assert node['status']=='PASS' and node['launcher_exit_code']==0 and node['launcher_status']=='PASS'
            assert node['passed_ranks']==list(range(node_index*8,node_index*8+8))
            assert node['round_passes']==8*iterations and not node['cleanup_errors'] and not node['own_ranks_remaining']
        clock=item['clock_alignment']
        assert clock['mode']=='each' and clock['warmup_explicit']==warmup
        assert clock['calibrations_per_rank']==iterations-warmup
        assert clock['model_count']==16*(iterations-warmup)
        assert clock['calibration_epochs_checked']==list(range(warmup+1,iterations+1))
        phase_result={'status':'PASS','checked_rank_rounds':iterations*16,
                      'clock_error_halfwidth_us':clock['error_halfwidth_us'],
                      'release_skew_us':clock['release_skew_us']}
        if phase!='correctness':
            profiles=sorted([p for n in item['nodes'] for p in n['profiles']],key=lambda p:p['rank'])
            assert [p['rank'] for p in profiles]==list(range(16))
            assert all(p['status']=='PASS' and len(p['samples_us'])==50 for p in profiles)
            maxima=[max(p['samples_us'][index] for p in profiles) for index in range(50)]
            actual=summarize(maxima)
            for key,value in actual.items():
                assert math.isclose(value,item['critical_rank_statistics'][key],rel_tol=1e-12,abs_tol=1e-9)
            phase_result['statistics_recomputed']=actual
            phase_result['rank_medians_us']={str(p['rank']):p['statistics']['median_us'] for p in profiles}
            phase_result['slowest_epochs']=[{'epoch':index+warmup+1,'max_us':maxima[index],
                'ranks_at_max':[p['rank'] for p in profiles if p['samples_us'][index]==maxima[index]]}
                for index in sorted(range(50),key=lambda i:maxima[i],reverse=True)[:3]]
            profiles_by_phase[phase]=profiles
            if phase=='trace':
                assert sum(p['trace_records'] for p in profiles)==13568
                assert sum(p['retained_trace_records'] for p in profiles)==12800
                assert sum(p['ready_stamps_checked'] for p in profiles)==13568
                assert len(item['entry_skew_records'])==50 and item['ready_observations_checked']==108544
                phase_result['entry_skew_us']=item['entry_skew_summary_us']
                phase_result['rank3_stage_us']=profiles[3]['stage_us']
                phase_result['rank3_pipeline_means']=profiles[3]['pipeline_means']
                phase_result['rank3_detail_us']=profiles[3]['detail_us']
                phase_result['rank3_progress_counts_by_role']=profiles[3]['progress_counts_by_role']
                phase_result['rank3_milestone_interval_us']=profiles[3]['milestone_interval_us']
                if revision==OPT:
                    phase_result['rank3_send_path_us_by_role']=profiles[3]['send_path_us_by_role']
                    phase_result['rank3_d5_counts_by_role']=profiles[3]['d5_counts_by_role']
                    phase_result['rank3_first_to_last_data_wqe_us']=profiles[3]['first_to_last_data_wqe_us']
        result['phases'][phase]=phase_result
    return result


def compare(before,after):
    delta={}
    for phase in ('baseline','trace'):
        old=before['phases'][phase]['statistics_recomputed'];new=after['phases'][phase]['statistics_recomputed']
        delta[phase]={key:{'before_us':old[key],'after_us':new[key],
                        'reduction_pct':100*(1-new[key]/old[key]),'speedup':old[key]/new[key]}
                      for key in ('median_us','mean_us','p95_us','max_us')}
    return delta


def main():
    before=load_case(Path('combine-pod3-57665ca-each-performance-summary.json'),BASE)
    assert before['run_name']=='combine-pod3-57665ca-each-bs256-profile-72ecee3403a6'
    after=load_case(Path('combine-pod3-c9ff990-each-performance-summary.json'),OPT)
    result={'status':'PASS','read_only':True,'npu_launched':False,'hosts':HOSTS,
            'before':before,'after':after,'comparison':compare(before,after),
            'caveats':['Both candidates use the same pair, Shape and each-mode parameters in ordered separate windows; no interleaved A/B or isolated optimization attribution.',
                       'Task durations exclude clock sampler/release tasks and calibration waits; per-epoch maximum is not synchronized collective wall time.',
                       'Clock entry/release skews are model-corrected estimates with calibration error, not independent physical synchronization accuracy.',
                       'Path call durations can include child work; stage and hardware pipeline intervals overlap.']}
    text=json.dumps(result,sort_keys=True)
    Path('combine-each-57665ca-c9ff990-comparison.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    if len(text.encode())>56000:
        for candidate in (result['before'],result['after']):
            candidate['phases']['trace'].pop('rank3_progress_counts_by_role',None)
    text=json.dumps(result,sort_keys=True);assert len(text.encode())<60000
    print(text)
    return 0


if __name__=='__main__':
    try:sys.exit(main())
    except Exception as exc:
        print(json.dumps({'status':'BLOCKED','read_only':True,'npu_launched':False,'category':type(exc).__name__}),file=sys.stderr)
        sys.exit(1)
