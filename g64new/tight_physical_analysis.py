"""Physical W1 attribution on calibrated cycles; never combines different ranks."""
def correct(model,cycle):
    # Same signed floor as TileXRClockCorrectDeviceCycle; checked against the
    # pinned C++ tool for all 768 first-send bounds in each capture.
    delta=int(cycle)-model['localAnchor']
    return model['referenceAnchor']+delta+(delta*model['rateCorrectionQ32']//(1<<32))

def group_of(rank,peer):
    distance=min((peer-rank)%64,(rank-peer)%64)
    assert 1<=distance<=32
    return (distance-1)//8

def send_lane(rank,peer,route):
    forward=(peer-rank)%64;distance=min(forward,64-forward)
    return route*16+(8 if forward>32 else 0)+(distance-1)%8

def analyze(files,q32,schedules,iteration,stats):
    kinds={'clock_wait':1000,'send':2000,'quiet':3000,'ready':4000,'submit':6000,'sdma_wait':11000}
    spans={kind:{} for kind in kinds};kernels={};raw_sends={};stages={kind:[] for kind in kinds}
    for file in files:
        for stream in file.streams:
            rank=stream.id>>16;lane=stream.id&65535
            assert 0<=rank<64 and 0<=lane<48
            values={}
            for event in stream.records:
                assert event.event_id not in values,'duplicate marker'
                values[event.event_id]=event.timestamp
            assert 1 in values and 2 in values and values[2]>=values[1]
            assert (rank,lane) not in kernels
            kernels[rank,lane]=(correct(q32[rank],values[1]),correct(q32[rank],values[2]))
            for event in values:
                for base in range(1000,11001,1000):
                    if base<=event<base+256:assert (event-base)//2<64,'invalid peer marker'
            for kind,base in kinds.items():
                for peer in range(64):
                    lo=values.get(base+2*peer);hi=values.get(base+2*peer+1)
                    if lo is None and hi is None:continue
                    assert lo is not None and hi is not None and hi>=lo and peer!=rank,'missing/invalid interval endpoint'
                    if kind in ('clock_wait','send','quiet'):
                        route=lane//16
                        assert lane<32 and lane==send_lane(rank,peer,route),'wrong physical send lane'
                        key=(rank,peer,route)
                    else:
                        assert lane==32+peer%16,'wrong physical receive lane (SPLIT0)'
                        key=(rank,peer)
                    assert key not in spans[kind],'duplicate route'
                    begin,end=correct(q32[rank],lo),correct(q32[rank],hi)
                    assert begin<=end
                    spans[kind][key]=(lane,begin,end)
                    stages[kind].append((end-begin)/1000)
                    if kind=='send':raw_sends[key]=(lane,lo,hi)
    all_routes={(r,p,route) for r in range(64) for p in range(64) if p!=r for route in (0,1)}
    cq_routes={(r,p,route) for r,p,route in all_routes if route==0 or r//8!=p//8}
    rx_routes={(r,p) for r in range(64) for p in range(64) if r!=p}
    assert set(kernels)=={(r,lane) for r in range(64) for lane in range(48)}
    assert set(spans['send'])==set(spans['clock_wait'])==all_routes
    assert set(spans['quiet'])==cq_routes and len(cq_routes)==7616
    assert set(spans['ready'])==set(spans['submit'])==set(spans['sdma_wait'])==rx_routes
    core_pairs=[];missing_prior=[];rank_rows=[];first_rows=[];g3_pairs=[]
    for rank in range(64):
        hz=q32[rank]['cyclesPerSecond'];assert hz==10**9
        s=schedules[rank];start=s['reference_target']+iteration*5150000
        targets=[start,start+800000,start+2250000,start+3700000]
        for group in range(4):
            selected=[(key,span) for key,span in spans['send'].items() if key in cq_routes and key[0]==rank and group_of(rank,key[1])==group]
            for scope in ('all','remote_primary','remote_secondary'):
                subset=[span for (r,p,route),span in selected if scope=='all' or (r//8!=p//8 and route==(0 if scope=='remote_primary' else 1))]
                assert subset
                first_rows.append(dict(rank=rank,group=group,scope=scope,count=len(subset),target=targets[group],first_begin_delta=min(x[1] for x in subset)-targets[group],first_end_delta=min(x[2] for x in subset)-targets[group],last_end_delta=max(x[2] for x in subset)-targets[group]))
        by_core={core:{} for core in range(32)}
        for (r,p,route),span in spans['quiet'].items():
            if r==rank:by_core[span[0]][group_of(rank,p)]=(p,span)
        for core,groups in by_core.items():
            for group in (1,2,3):
                if group not in groups:continue
                peer,current=groups[group]
                if group-1 not in groups:
                    missing_prior.append(dict(rank=rank,core=core,group=group,route=core//16,reason='previous group has no physical CQ, e.g. intranode secondary'))
                    continue
                previous_peer,previous=groups[group-1];put=spans['send'][rank,peer,core//16]
                assert previous[2]<=put[1],'W1 same core next put before previous quiet-end'
                core_pairs.append(dict(rank=rank,iteration=iteration,core=core,route=core//16,group=group,peer=peer,previous_peer=previous_peer,
                    previous_quiet_minus_group_target_us=(previous[2]-targets[group])/1000,
                    previous_quiet_to_put_begin_us=(put[1]-previous[2])/1000,
                    put_begin_minus_group_target_us=(put[1]-targets[group])/1000))
        g3={route:[span[2] for (r,p,t),span in spans['quiet'].items() if r==rank and t==route and group_of(rank,p)==3] for route in (0,1)}
        for peer in range(64):
            if peer!=rank and group_of(rank,peer)==3:
                g3_pairs.append((spans['quiet'][rank,peer,0][2]-spans['quiet'][rank,peer,1][2])/1000)
        rx_exit=max(kernels[rank,lane][1] for lane in range(32,48))
        last_ready=max(span[2] for (r,p),span in spans['ready'].items() if r==rank)
        assert last_ready<=rx_exit, 'receive exit before last Ready'
        g3_ready=max(span[2] for (r,p),span in spans['ready'].items() if r==rank and group_of(rank,p)==3)
        g0=[x for x in first_rows if x['rank']==rank and x['group']==0 and x['scope']=='all'][0]
        entry=[kernels[rank,lane][0] for lane in range(48)]
        tail=dict(rank=rank,iteration=iteration,next_G0_ref=start+5150000,
            g0_first_begin_ref=start+g0['first_begin_delta'],g0_first_end_ref=start+g0['first_end_delta'],
            g3_max_quiet_ref=max(g3[0]+g3[1]),g3_primary_max_quiet_ref=max(g3[0]),g3_secondary_max_quiet_ref=max(g3[1]),
            last_ready_ref=last_ready,g3_last_ready_ref=g3_ready,receive_exit_ref=rx_exit,
            g0_first_begin_offset_us=g0['first_begin_delta']/1000,g0_first_end_offset_us=g0['first_end_delta']/1000,
            g3_max_quiet_minus_next_G0_us=(max(g3[0]+g3[1])-start-5150000)/1000,
            last_ready_minus_next_G0_us=(last_ready-start-5150000)/1000,
            receive_exit_minus_next_G0_us=(rx_exit-start-5150000)/1000,
            last_ready_to_receive_exit_us=(rx_exit-last_ready)/1000,
            kernel_entry_min_minus_B_us=(min(entry)-s['reference_target'])/1000,
            kernel_entry_max_minus_B_us=(max(entry)-s['reference_target'])/1000,
            kernel_total_max_us=max((end-begin)/1000 for (r,lane),(begin,end) in kernels.items() if r==rank))
        rank_rows.append(tail)
    core_summary={}
    for group in (1,2,3):
        for route in (0,1):
            subset=[r for r in core_pairs if r['group']==group and r['route']==route]
            core_summary[f'g{group}-'+('primary' if route==0 else 'secondary')]={name:stats([r[name] for r in subset]) for name in ('previous_quiet_minus_group_target_us','previous_quiet_to_put_begin_us','put_begin_minus_group_target_us')}
    rank_summary={key:stats([row[key] for row in rank_rows]) for key in rank_rows[0] if key.endswith('_us')}
    entry_before=sum(row['kernel_entry_min_minus_B_us']<0 for row in rank_rows)
    summary=dict(iteration=iteration,physical_cq_routes=7616,all_send_routes=len(all_routes),receive_peers=len(rx_routes),
        core_pairs=core_summary,rank_tail=rank_summary,g3_primary_minus_secondary_quiet_end_us=stats(g3_pairs),
        no_previous_physical_cq_count=len(missing_prior),stage_us={kind:stats(values) for kind,values in stages.items()},
        i0_preparation_window=dict(ranks_with_any_kernel_entry_before_B=entry_before if iteration==0 else None,
            ranks_not_proven_prepared_before_B=[r['rank'] for r in rank_rows if r['kernel_entry_min_minus_B_us']>=0] if iteration==0 else [],
            note='Kernel entry before B proves capture preparation completed before B on that rank. Entry after B cannot isolate Prepare from launch/admission delay; mark uncertain. i0 kernel_total includes planned waiting.'),
        limitations='ON observation only. W1 quiet-end is a CQ observation and execution dependency, not exact wire completion. Fit/age/Q32 uncertainty retained. No cross-rank extrema are subtracted. No wire-counter utilization inferred.')
    return dict(summary=summary,core_pairs=core_pairs,rank_rows=rank_rows,first_rows=first_rows,missing_prior=missing_prior,
        raw_selected={key:raw_sends[key] for key in cq_routes})

def transitions(rank_rows,stats):
    lookup={(row['iteration'],row['rank']):row for row in rank_rows}
    assert set(lookup)=={(i,r) for i in range(4) for r in range(64)}
    paired=[];summaries=[]
    for iteration in range(3):
        subset=[]
        for rank in range(64):
            prior=lookup[iteration,rank];nxt=lookup[iteration+1,rank]
            row=dict(rank=rank,from_iteration=iteration,to_iteration=iteration+1,
                prior_g3_quiet_minus_next_target_us=prior['g3_max_quiet_minus_next_G0_us'],
                prior_last_ready_minus_next_target_us=prior['last_ready_minus_next_G0_us'],
                prior_receive_exit_minus_next_target_us=prior['receive_exit_minus_next_G0_us'],
                next_G0_first_begin_offset_us=nxt['g0_first_begin_offset_us'],next_G0_first_end_offset_us=nxt['g0_first_end_offset_us'],
                prior_g3_quiet_to_next_put_begin_us=(nxt['g0_first_begin_ref']-prior['g3_max_quiet_ref'])/1000,
                prior_receive_exit_to_next_put_begin_us=(nxt['g0_first_begin_ref']-prior['receive_exit_ref'])/1000)
            subset.append(row);paired.append(row)
        summary=dict(from_iteration=iteration,to_iteration=iteration+1,ranks=64,
            metrics={key:stats([row[key] for row in subset]) for key in subset[0] if key.endswith('_us')},
            largest_next_G0_late_ranks=sorted(subset,key=lambda r:-r['next_G0_first_begin_offset_us'])[:3])
        summaries.append(summary)
    return paired,summaries
