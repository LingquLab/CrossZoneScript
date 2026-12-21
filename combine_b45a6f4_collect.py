"""Check consolidated plain-mode CLI receipts, native correctness and monitoring."""
from pathlib import Path
import json,re

def collect_plain_node(root,run_root,node,expected):
    import run_combine_profile as profile
    import combine_occupancy as occupancy
    assert run_root.is_dir() and run_root.is_relative_to(profile.ROOT)
    folder=profile.directory('plain')
    assert json.loads((folder/'build.json').read_text())==expected
    assert expected=={'implementation':'pooled-combine-v8','mode':'plain',
        'settings':{'send_workers':0,'slice_channels':0},'hashes':profile.hashes(folder)}
    observation_path=run_root/'plain/occupancy.json'
    observed=json.loads(observation_path.read_text())
    monitor=occupancy.watch_summary(observed['samples'])
    assert observed['summary']==monitor,'MONITOR_RECOMPUTE'
    preflight=observed['preflight'];assert preflight,'EMPTY_NATIVE_PREFLIGHT'
    for row in preflight:
        assert [d['device'] for d in row['devices']]==list(range(8))
        assert all(d['state'] in ('idle','busy') for d in row['devices'])
    assert all(d['state']=='idle' for d in preflight[-1]['devices']),'NATIVE_IDLE_GATE'
    paths=list((run_root/'plain').glob('node*/result.json'));assert len(paths)==1,'LOCAL_RESULT_COUNT'
    logdir=paths[0].parent;native=json.loads(paths[0].read_text())
    assert native['status']=='PASS' and native['scope']=='local_node' and native['node_rank']==node
    assert native['world_size']==16 and native['iterations']==30 and native['ranks']==list(range(node*8,node*8+8))
    assert not native.get('cleanup_errors')
    plan=json.loads((logdir/'launch.json').read_text())
    for key,val in {'nnodes':2,'node_rank':node,'world_size':16,'master_addr':'7.248.102.61','master_port':29930,
                    'domain':0,'iterations':30,'warmup':10,'clock_align':1,'clock_align_mode':'each'}.items():assert plan[key]==val,'LAUNCH_'+key
    assert [p['rank'] for p in plan['processes']]==list(range(node*8,node*8+8))
    clocks=[]
    for item in plan['processes']:
        rank=item['rank'];argv=item['argv']
        assert argv[0]=='msprof' and all(flag in argv for flag in ('--task-time=on','--aicpu=off','--ai-core=off'))
        assert str(folder/'combine_distributed_host') in argv and argv[argv.index('--binary')+1]==str(folder/'combine.o')
        for key,val in {'tokens':'256','topk':'6','hidden':'5120','aivs':'16','shared':'0','nnodes':'2','node-rank':str(node),'local-rank':str(rank%8),
                        'iterations':'30','warmup':'10','clock-align':'1','clock-align-mode':'each'}.items():assert argv[argv.index('--'+key)+1]==val,'ARG_'+key
        assert '--rms' not in argv and '--fp32' not in argv
        path=logdir/('rank_'+str(rank)+'.log');text=path.read_text(encoding='utf-8')
        marker='POOLED_COMBINE_PASS rank='+str(rank)+' world=16 iterations=30'
        assert sum(line.strip()==marker for line in text.splitlines())==1,'FINAL_PASS'
        assert not re.search(r'^POOLED_COMBINE_FAIL|^COMBINE_TRACE',text,re.M),'NATIVE_FAIL_OR_TRACE'
        builds=re.findall(r'^COMBINE_BUILD rank=(\d+) wqe=(\d+) send=(\d+) reduce=(\d+) slice=(\d+) trace_bytes=(\d+)\r?$',text,re.M)
        assert builds==[(str(rank),'32','8','8','5120','0')],'CONSOLIDATED_NATIVE_BUILD'
        epochs=re.findall(r'^ROUND_PASS rank='+str(rank)+r' world=16 epoch=(\d+) blocks=\d+\r?$',text,re.M)
        assert list(map(int,epochs))==list(range(1,31)),'ROUND_COVERAGE'
        clocks.append(read_clock_rank(path,rank,10,30,False))
    output={'node_rank':node,'correctness_status':'PASS','passed_ranks':list(range(node*8,node*8+8)),
            'round_passes':240,'cleanup_errors':[],'log_dir':str(logdir),'run_root':str(run_root),
            'clock_checks':clocks,'monitor':monitor,'monitor_origin':'candidate combine_occupancy',
            'occupancy_path':str(observation_path),'native_preflight_polls':len(preflight),'native_preflight_last_all_idle':True}
    if not monitor['performance_valid']:
        return {**output,'status':'CONTAMINATED'}
    path=run_root/('node'+str(node)+'.json');report=json.loads(path.read_text())
    assert report=={**expected,'node':node,'master':'7.248.102.61','port':29930,'kernel':'pooled_combine_snapshot',
                   'iterations':30,'warmup':10,'samples_us':report['samples_us'],'monitor':monitor},'NATIVE_REPORT_CONTRACT'
    assert set(report['samples_us'])=={str(r) for r in range(node*8,node*8+8)}
    for rank in range(node*8,node*8+8):
        values=profile.durations(run_root/'plain'/('prof_'+str(rank)),'pooled_combine_snapshot',30,10)
        assert values==report['samples_us'][str(rank)],'SAVED_SAMPLE_MISMATCH'
    return {**output,'status':'PASS','native_report':report,'report_path':str(path)}
