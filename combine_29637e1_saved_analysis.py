"""Read this completed run's summary and selected Host timing lines; no NPU launch."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import argparse
import json
import math
import sys
from combine_ep16_perf_analyze import summarize
from combine_29637e1_clock_analyze import clock_stats
import combine_ep16_correctness as runner

REVISION='29637e1ede7603d8071837ef9b5969e3b26c03c1'
RUN='combine-pod3-29637e1-bs256-profile-82645692835e'
HOSTS=('7.248.102.61','7.248.102.62')


def analyze(saved):
    assert saved['status']=='PASS' and saved['revision']==REVISION and saved['run_name']==RUN
    assert tuple(saved['hosts'])==HOSTS
    phases=saved['phases']
    assert all(phases[p]['status']=='PASS' for p in ('correctness','baseline','trace'))
    baseline=phases['baseline']
    profiles=sorted((p for node in baseline['nodes'] for p in node['profiles']),key=lambda p:p['rank'])
    assert [p['rank'] for p in profiles]==list(range(16))
    assert baseline['warmup']==10 and baseline['measured']==50
    assert all(len(p['samples_us'])==50 for p in profiles)
    maxima=[max(p['samples_us'][i] for p in profiles) for i in range(50)]
    stats=summarize(maxima)
    for key,value in stats.items():assert math.isclose(value,baseline['critical_rank_statistics'][key],rel_tol=1e-10,abs_tol=1e-8)
    winners=Counter()
    tail=[]
    for i in sorted(range(50),key=lambda i:maxima[i],reverse=True):
        values=[p['samples_us'][i] for p in profiles]
        ranks=[r for r,v in enumerate(values) if v==maxima[i]]
        winners.update(ranks)
        if len(tail)<5:
            tail.append({'epoch':i+11,'max_us':maxima[i],'max_ranks':ranks,
                         'min_rank_duration_us':min(values),'ranks_above_500us':sum(v>500 for v in values),
                         'ranks_above_750us':sum(v>750 for v in values)})
    trace=phases['trace']
    assert trace['trace_record_bytes']==512 and trace['retained_trace_records']==12800
    entries=trace['entry_skew_records']
    assert [row['epoch'] for row in entries]==list(range(4,54))
    xs=[r['entry_skew_us'] for r in entries];ys=[r['critical_duration_us'] for r in entries]
    xmean=sum(xs)/50;ymean=sum(ys)/50
    xx=sum((v-xmean)**2 for v in xs);yy=sum((v-ymean)**2 for v in ys)
    corr=sum((x-xmean)*(y-ymean) for x,y in zip(xs,ys))/math.sqrt(xx*yy) if xx and yy else None
    rank_profiles={p['rank']:p for node in trace['nodes'] for p in node['profiles']}
    source_rows=[]
    for slow in trace['aligned_slow_epochs']:
        epoch=slow['epoch'];rank=slow['last_rank'];source=rank_profiles[rank]
        clocks=source['clock_epochs'][epoch-4];local=source['epoch_diagnostics'][epoch-4]
        summary={'epoch':epoch,'critical_rank':slow['critical_rank'],'late_source_rank':rank,
                 'entry_skew_us':slow['entry_skew_us'],'source_task_duration_us':source['samples_us'][epoch-4],
                 'source_ready_to_critical_us_after_source_entry':(clocks['ready_submit_ticks'][str(slow['critical_rank'])]-clocks['entry_tick'])/1000.}
        for key in ('last_data_wqe_us','last_data_cqe_us','last_ack_us','data_done_us','notify_done_us'):
            values=[row[key] for row in local['send_milestones'] if row[key] is not None]
            summary[key+'_range']=[min(values),max(values)]
        source_rows.append(summary)
    return {'status':'PASS','revision':REVISION,'run_name':RUN,'read_only':True,'npu_launched':False,
            'baseline_statistics_recomputed':stats,'baseline_maxima_above_us':{str(t):sum(v>t for v in maxima) for t in (400,500,750,1000)},
            'baseline_critical_rank_counts':dict(sorted(winners.items())),'baseline_top5':tail,
            'trace_entry_skew_us_all':clock_stats(xs),'trace_entry_skew_us_after_first':clock_stats(xs[1:]),
            'trace_entry_skew_duration_pearson_r':corr,'slow_trace_late_source_timings':source_rows,
            'caveat':'Corrected device times depend on one calibration and unmeasured drift. Host times are comparable only within the same host.'}


def host_program(host,node,path):
    root='/home/cyj/'+RUN+'/trace/ranks/'
    assert path.startswith(root+'node'+str(node)+'-') and '..' not in path
    return ('host='+repr(host)+'\nnode='+repr(node)+'\ndirectory='+repr(path)+'\n'+r'''
from pathlib import Path
import json,re
rows=[]
for rank in range(node*8,node*8+8):
    path=Path(directory)/('rank_'+str(rank)+'.log')
    assert path.is_file() and path.stat().st_size<8*1024**2
    text=path.read_text(encoding='utf-8')
    parsed=[tuple(map(int,r)) for r in re.findall(r'^COMBINE_HOST rank=(\d+) epoch=(\d+) warmup=(\d+) barrier_ns=(\d+) submit_ns=(\d+) return_ns=(\d+)\r?$',text,re.M)]
    assert len(parsed)==53 and [r[1] for r in parsed]==list(range(1,54))
    for owner,epoch,warmup,barrier,submit,returned in parsed:
        assert owner==rank and warmup==int(epoch<=3) and 0<barrier<=submit<=returned
        if epoch in (20,31,52):rows.append(dict(rank=rank,epoch=epoch,barrier_ns=barrier,submit_ns=submit,return_ns=returned))
output=[]
for epoch in (20,31,52):
    selected=sorted((r for r in rows if r['epoch']==epoch),key=lambda r:r['rank'])
    assert len(selected)==8
    origin=min(r['barrier_ns'] for r in selected)
    output.append({'epoch':epoch,'origin':'earliest barrier return on this host in this epoch',
                   'ranks':[{'rank':r['rank'],'barrier_us':(r['barrier_ns']-origin)/1000.,
                             'submit_us':(r['submit_ns']-origin)/1000.,'return_us':(r['return_ns']-origin)/1000.,
                             'barrier_to_submit_us':(r['submit_ns']-r['barrier_ns'])/1000.,
                             'submit_call_us':(r['return_ns']-r['submit_ns'])/1000.} for r in selected]})
print('CZD_29637_HOST_TIMING '+json.dumps({'host':host,'read_only':True,'npu_launched':False,'epochs':output},sort_keys=True))
''')


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    assert args['revision']==REVISION
    path=Path('combine-pod3-29637e1-performance-summary.json')
    assert path.is_file() and path.stat().st_size<64*1024**2
    saved=json.loads(path.read_text(encoding='utf-8'));output=analyze(saved)
    nodes=saved['phases']['trace']['nodes']
    assert [n['host'] for n in nodes]==list(HOSTS)
    def read(item):
        node,info=item
        return runner.remote_program(info['host'],host_program(info['host'],node,info['log_dir']),'CZD_29637_HOST_TIMING ',90)
    with ThreadPoolExecutor(max_workers=2) as pool:
        output['same_host_submission_timing']=list(pool.map(read,enumerate(nodes)))
    assert all(row.get('read_only') and not row['npu_launched'] for row in output['same_host_submission_timing'])
    text=json.dumps(output,sort_keys=True);assert len(text.encode())<20000
    Path('combine-29637e1-post-analysis.json').write_text(json.dumps(output,indent=2),encoding='utf-8')
    print(text)


if __name__=='__main__':
    try:main()
    except Exception as error:
        print(json.dumps({'status':'BLOCKED','category':type(error).__name__}),file=sys.stderr)
        sys.exit(1)
