"""Export selected numeric evidence for the seven accepted EP16 configurations."""
from pathlib import Path
import argparse
import json
import math
import statistics
import sys
from ep16_common import REVISION, HOSTS, DESTINATIONS, MATRIX, PREPARED, SDK_HASH

INTERVALS = ('send.init','send.config','send.peers','send.data','send.gather','send.notify',
    'send.entry_to_first_wqe','send.first_wqe_to_db','send.entry_to_last_db','send.last_db_to_cqe',
    'data0.sq_copy','data0.doorbell','data0.db_to_cqe','data1.db_to_cqe',
    'reduce.init','reduce.ready_spread','reduce.local_last_db_to_all_ready','reduce.ready_to_prefetch',
    'reduce.ready_to_done','reduce.active_per_token','reduce.prefetch_to_input_done','reduce.ready_to_first_output',
    'remote.ready_db_to_seen','remote.ready_db_to_all_ready','remote.clock_halfwidth')


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    assert args['revision']==REVISION,'REQUEST_BINDING'
    prepared=json.loads(PREPARED.read_text(encoding='utf-8'))
    assert prepared['status']=='PASS' and prepared['revision']==REVISION,'PREPARATION_BINDING'
    result={'status':'PASS','revision':REVISION,'hosts':list(HOSTS),'destinations':DESTINATIONS,
        'case':{'world':16,'tokens_per_rank':256,'global_tokens':4096,'hidden':5120,'topk':6,'dtype':'BF16','aivs':16,'wqe_batch':32,'clock_align_mode':'each'},
        'cann':'/usr/local/Ascend/cann-9.2.0','tilexr_library_sha256':SDK_HASH,
        'metric':'Exact named Combine msprof Task Duration; each measured epoch maximum over all 16 ranks',
        'phases':[],'rejected_attempts':[],'total_checked_rank_rounds':0,'total_device_observations':0}
    for send,mode in MATRIX:
        path=Path('ep16-e562653-s'+str(send)+'-'+mode+'.json')
        phase=json.loads(path.read_text(encoding='utf-8'))
        assert phase['revision']==REVISION and phase['send']==send and phase['mode']==mode,'PHASE_BINDING'
        assert phase['status']=='PASS' and phase['performance_valid'],'UNACCEPTED_PHASE'
        nodes=phase['nodes']
        assert [n['host'] for n in nodes]==list(HOSTS),'HOST_BINDING'
        for node in nodes:
            assert node['status']=='PASS' and node['correctness_status']=='PASS' and node['exit_code']==0,'NODE_NOT_ACCEPTED'
            assert not node['own_ranks_remaining'],'REMAINING_RANKS'
            monitor=node['monitor']
            assert monitor['performance_valid'] and not monitor['foreign_pids'] and not monitor['indeterminate_observations'] and not monitor['monitor_errors'],'MONITOR_NOT_ACCEPTED'
        summary=phase['summary'];count=summary['samples']
        native=[n['native_report'] for n in nodes]
        maxima=[max(r['samples_us'][str(rank)][i] for r in native for rank in map(int,r['samples_us'])) for i in range(count)]
        assert summary['epoch_maxima_us']==maxima,'SAMPLE_RECOMPUTE'
        for key,value in {'p50_us':statistics.median(maxima),'mean_us':statistics.mean(maxima),
            'p95_us':sorted(maxima)[math.ceil(.95*count)-1],'stddev_us':statistics.pstdev(maxima)}.items():
            assert math.isclose(summary[key],value,rel_tol=0,abs_tol=1e-10),'STATISTIC_RECOMPUTE'
        row={k:phase[k] for k in ('send','reduce','mode','run_name','accepted_attempt','summary_dir','checked_rank_rounds','clock_calibrations','max_clock_error_us','max_release_skew_us')}
        row['statistics']={k:summary[k] for k in ('samples','min_us','p50_us','mean_us','p95_us','max_us','stddev_us')}
        row['intervals_us']={k:{field:value[field] for field in ('count','mean','p50','p95')} for k,value in summary.get('intervals_us',{}).items() if k in INTERVALS}
        row['device_observations']=sum(n['monitor']['device_observations'] for n in nodes)
        row['foreign_pid_count']=sum(n['monitor']['foreign_pid_count'] for n in nodes)
        row['report_paths']=[n['report_path'] for n in nodes]
        result['phases'].append(row)
        result['total_checked_rank_rounds']+=phase['checked_rank_rounds']
        result['total_device_observations']+=row['device_observations']
        for attempt in phase['attempts']:
            if not attempt['accepted']:
                result['rejected_attempts'].append({'send':send,'mode':mode,'attempt':attempt['attempt'],'included':False})
    result['prelaunch_reports']=[p.name for p in sorted(Path('.').glob('ep16-e562653-*-prelaunch-*.json'))]
    plain={r['send']:r['statistics'] for r in result['phases'] if r['mode']=='plain'}
    result['plain_p50_change_vs_8_percent']={str(send):(stats['p50_us']/plain[8]['p50_us']-1)*100 for send,stats in plain.items()}
    result['fastest_plain_send']=min(plain,key=lambda send:plain[send]['p50_us'])
    text=json.dumps(result,separators=(',',':'))
    assert len(text.encode('utf-8'))<50000,'SUMMARY_EXPORT_SIZE'
    Path('ep16-e562653-final.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(text)


if __name__=='__main__':
    try:
        main()
    except Exception as error:
        print(json.dumps({'status':'BLOCKED','revision':REVISION,'category':type(error).__name__,'reason':str(error)[:100] if isinstance(error,AssertionError) else 'SUMMARY_NOT_READY'}))
        sys.exit(1)
