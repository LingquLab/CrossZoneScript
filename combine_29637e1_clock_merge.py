"""Merge validated per-rank models without assuming zero calibration error or drift."""
from combine_29637e1_clock_analyze import clock_stats


def phase_clocks(nodes,warmup,iterations):
    rows=sorted((row for node in nodes for row in node['clock_checks']),key=lambda row:row['rank'])
    assert [row['rank'] for row in rows]==list(range(16))
    assert all(row['clock_align']==1 and row['calibration_epoch']==warmup+1 and
               row['warmup_checked']==warmup and row['host_epochs_checked']==iterations for row in rows)
    assert len({row['reference_tick'] for row in rows})==len({row['release_skew_tick'] for row in rows})==1
    return {'enabled':1,'warmup_explicit':warmup,'calibration_epoch':warmup+1,
            'reference_tick':rows[0]['reference_tick'],'release_skew_us':rows[0]['release_skew_tick']/1000.,
            'error_halfwidth_us':clock_stats([row['error_tick']/1000. for row in rows]),
            'models':{str(row['rank']):{'offset_tick':row['offset_tick'],'error_tick':row['error_tick']} for row in rows},
            'caveat':'One calibration before the first measured epoch; drift afterward is unmeasured.'},rows


def merge_trace_clocks(profiles,rows):
    by_rank={p['rank']:p for p in profiles}; models={r['rank']:r for r in rows}
    native=rows[0]['entry_skew_records']
    assert len(native)==50
    merged=[]
    for index in range(50):
        epoch=index+4
        local={rank:by_rank[rank]['clock_epochs'][index] for rank in range(16)}
        assert all(record['epoch']==epoch for record in local.values())
        entries={rank:record['entry_tick']+models[rank]['offset_tick'] for rank,record in local.items()}
        assert all(tick>=models[rank]['reference_tick'] for rank,tick in entries.items())
        first=min(entries,key=entries.get);last=max(entries,key=entries.get)
        skew=entries[last]-entries[first]
        assert native[index]=={'epoch':epoch,'first_rank':first,'last_rank':last,'entry_skew_ticks':skew}
        critical=max(range(16),key=lambda rank:by_rank[rank]['samples_us'][index])
        merged.append({'epoch':epoch,'first_rank':first,'last_rank':last,'entry_skew_us':skew/1000.,
                       'critical_rank':critical,'critical_duration_us':by_rank[critical]['samples_us'][index],
                       'critical_entry_delay_us':(entries[critical]-entries[first])/1000.})
    worst=sorted(merged,key=lambda row:row['critical_duration_us'],reverse=True)[:3]
    for row in worst:
        index=row['epoch']-4;target=row['critical_rank'];target_model=models[target]
        local={rank:by_rank[rank]['clock_epochs'][index] for rank in range(16)}
        origin=min(record['entry_tick']+models[rank]['offset_tick'] for rank,record in local.items())
        observed=local[target]['ready_observed_ticks']
        peer_rows=[]
        for peer in range(16):
            submit=local[peer]['ready_submit_ticks'][str(target)]+models[peer]['offset_tick']
            first=min(worker[peer] for worker in observed)+target_model['offset_tick']
            last=max(worker[peer] for worker in observed)+target_model['offset_tick']
            peer_rows.append({'peer':peer,'submit_us':(submit-origin)/1000.,'first_observed_us':(first-origin)/1000.,
                              'last_observed_us':(last-origin)/1000.,'observation_minus_submit_us':(first-submit)/1000.,
                              'calibration_error_sum_us':(models[peer]['error_tick']+target_model['error_tick'])/1000.})
        row['ready_by_source']=peer_rows
    return {'entry_skew_records':merged,'entry_skew_summary_us':clock_stats([r['entry_skew_us'] for r in merged]),
            'first_measured_entry_skew':merged[0],
            'largest_entry_skew':max(merged,key=lambda r:r['entry_skew_us']),
            'aligned_slow_epochs':worst,
            'aligned_clock_caveat':'Corrected local submission/observation times include polling and calibration error. Drift is unmeasured; Ready submission is stamped after the call, not at remote arrival.'}
