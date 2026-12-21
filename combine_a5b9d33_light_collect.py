"""Validate the selected variant's D6 light records and exact native samples."""
from pathlib import Path
import json
import re
from combine_00d682d_light_analyze import validate_light, interval_stats, official_samples
from combine_each_clock_analyze import read_clock_rank


def light_profile(directory,rank,log_path):
    official=official_samples(directory,rank,3,10,'pooled_combine_snapshot_light')
    assert official['status']=='PASS','OFFICIAL_LIGHT_SAMPLES'
    records={}
    for line in log_path.read_text(encoding='utf-8').splitlines():
        assert not line.startswith(('COMBINE_TRACE ','COMBINE_TRACE_LIGHT_INVALID')),'WRONG_OR_INVALID_TRACE_MODE'
        if not line.startswith('COMBINE_TRACE_LIGHT '):continue
        record=json.loads(line[len('COMBINE_TRACE_LIGHT '):])
        assert validate_light(record,rank) is None,'LIGHT_RECORD_CONTRACT'
        key=(record['epoch'],record['worker'])
        assert key not in records,'DUPLICATE_LIGHT_RECORD'
        records[key]=record
    assert set(records)=={(epoch,worker) for epoch in range(1,14) for worker in range(16)},'LIGHT_RECORD_COUNT'
    values={name:[] for name in ('initialize','send_data','send_notify','send_tail','reduce_ready_gate','reduce_active','reduce_tail')}
    ratios=[];clock_epochs=[]
    for epoch in range(4,14):
        selected=[records[epoch,worker] for worker in range(16)]
        entry=min(r['ticks'][0] for r in selected);exit=max(r['ticks'][8] for r in selected)
        ratio=(exit-entry)/1000./official['samples_us'][epoch-4]
        assert .8<=ratio<=1.1,'SYSTEM_CLOCK_SCALE_MISMATCH'
        ratios.append(ratio);clock_epochs.append({'epoch':epoch,'entry_tick':entry,'exit_tick':exit})
        for worker,record in enumerate(selected):
            t=record['ticks'];values['initialize'].append((t[1]-t[0])/1000.)
            intervals=(('send_data',1,3),('send_notify',3,4),('send_tail',4,8)) if worker<8 else (
                       ('reduce_ready_gate',1,5),('reduce_active',5,6),('reduce_tail',6,8))
            for name,left,right in intervals:values[name].append((t[right]-t[left])/1000.)
    chosen=min(range(4,14),key=lambda epoch:abs(official['samples_us'][epoch-4]-official['statistics']['median_us']))
    selected=[records[chosen,w] for w in range(16)];origin=min(r['ticks'][0] for r in selected)
    representative={'rank':rank,'epoch':chosen,'task_duration_us':official['samples_us'][chosen-4],
        'lanes':[{'worker':r['worker'],'send_rows':r['send_rows'],'reduce_tokens':r['reduce_tokens'],
                  'points_us':[(tick-origin)/1000. if tick else None for tick in r['ticks']]} for r in selected]}
    return {**official,'checked_trace_records':208,'retained_trace_records':160,'clock_epochs':clock_epochs,
            'stage_us':{name:interval_stats(v) for name,v in values.items()},
            'span_to_msprof_ratio':interval_stats(ratios)['median'],'representative':representative}


def collect_light_node(root,run_root,node,winner,expected_flags):
    import run_combine_variants as variants
    assert run_root.is_dir() and run_root.is_relative_to(variants.ROOT)
    path=run_root/('node'+str(node)+'.json');native=json.loads(path.read_text())
    assert native['node']==node and native['master']=='7.248.102.61' and list(native['phases'])==[winner]
    phase=native['phases'][winner];folder=variants.directory(winner,True)
    port=29930+list(variants.VARIANTS).index(winner)+len(variants.VARIANTS)
    manifest={'variant':winner,'flags':expected_flags,'optimizations':list(variants.OPTIMIZATIONS[winner]),'light':True,'hashes':variants.hashes(folder)}
    assert json.loads((folder/'variant.json').read_text())==manifest
    assert phase=={**manifest,'kernel':'pooled_combine_snapshot_light','port':port,
                    'iterations':13,'warmup':3,'samples_us':phase['samples_us']}
    assert set(phase['samples_us'])=={str(rank) for rank in range(node*8,node*8+8)}
    paths=list((run_root/winner).glob('node*/result.json'));assert len(paths)==1,'LOCAL_RESULT_COUNT'
    logdir=paths[0].parent;result=json.loads(paths[0].read_text())
    assert result['status']=='PASS' and result['node_rank']==node and result['world_size']==16
    assert result['iterations']==13 and result['ranks']==list(range(node*8,node*8+8)) and not result.get('cleanup_errors')
    plan=json.loads((logdir/'launch.json').read_text())
    for key,value in {'nnodes':2,'node_rank':node,'world_size':16,'master_addr':'7.248.102.61','master_port':port,
                      'domain':0,'iterations':13,'warmup':3,'clock_align':1,'clock_align_mode':'each'}.items():
        assert plan[key]==value,'LAUNCH_PLAN_'+key
    assert [row['rank'] for row in plan['processes']]==list(range(node*8,node*8+8))
    clocks=[];profiles=[];passed=[]
    for item in plan['processes']:
        rank=item['rank'];argv=item['argv']
        assert argv[0]=='msprof' and '--task-time=on' in argv and '--aicpu=off' in argv
        assert '--ai-core=on' in argv and '--aic-metrics=PipeUtilization' in argv
        assert str(folder/'combine_distributed_host') in argv and argv[argv.index('--binary')+1]==str(folder/'combine.o')
        for key,value in {'tokens':'256','topk':'6','hidden':'5120','aivs':'16','shared':'0','nnodes':'2',
            'node-rank':str(node),'local-rank':str(rank%8),'iterations':'13','warmup':'3','clock-align':'1','clock-align-mode':'each'}.items():
            assert argv[argv.index('--'+key)+1]==value,'NATIVE_ARG_'+key
        assert '--rms' not in argv and '--fp32' not in argv
        path=logdir/('rank_'+str(rank)+'.log');text=path.read_text(encoding='utf-8')
        marker='POOLED_COMBINE_PASS rank='+str(rank)+' world=16 iterations=13'
        assert sum(line.strip()==marker for line in text.splitlines())==1,'FINAL_PASS_MARKER'
        assert not re.search(r'^POOLED_COMBINE_FAIL',text,re.M),'NATIVE_FAILURE'
        build=re.findall(r'^COMBINE_BUILD rank=(\d+) r3=(\d+) m2=(\d+) wqe=(\d+) f1=(\d+) s6=(\d+) b4=(\d+) trace_bytes=(\d+)\r?$',text,re.M)
        assert build==[(str(rank),*[str(v) for v in expected_flags],*[str(v) for v in variants.OPTIMIZATIONS[winner]],'128')],'NATIVE_LIGHT_BUILD_FLAGS'
        epochs=re.findall(r'^ROUND_PASS rank='+str(rank)+r' world=16 epoch=(\d+) blocks=\d+\r?$',text,re.M)
        assert list(map(int,epochs))==list(range(1,14)),'ROUND_COVERAGE'
        profile=light_profile(run_root/winner/('prof_'+str(rank)),rank,path)
        assert profile['samples_us']==phase['samples_us'][str(rank)],'SAVED_SAMPLE_MISMATCH'
        clocks.append(read_clock_rank(path,rank,3,13,True));profiles.append(profile);passed.append(rank)
    return {'status':'PASS','node_rank':node,'native_report':native,'report_path':str(run_root/('node'+str(node)+'.json')),
            'run_root':str(run_root),'log_dir':str(logdir),'manifest':manifest,
            'binary_bytes':{f:(folder/f).stat().st_size for f in manifest['hashes']},
            'clock_checks':clocks,'profiles':profiles,'passed_ranks':passed,'round_passes':104,'cleanup_errors':[]}
