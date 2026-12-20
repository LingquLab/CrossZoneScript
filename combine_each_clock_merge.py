"""Match every trace epoch to its own validated rank clock models."""
from combine_each_clock_analyze import clock_stats


def phase_clocks(nodes,warmup,iterations):
    rows=sorted((row for node in nodes for row in node['clock_checks']),key=lambda row:row['rank'])
    assert [row['rank'] for row in rows]==list(range(16))
    epochs=list(range(warmup+1,iterations+1))
    assert all(row['clock_align']==1 and row['clock_align_mode']=='each' and
               row['warmup_checked']==warmup and row['host_epochs_checked']==iterations and
               [m['epoch'] for m in row['calibrations']]==epochs for row in rows)
    releases=[];errors=[]
    for index,epoch in enumerate(epochs):
        models=[row['calibrations'][index] for row in rows]
        assert len({m['reference_tick'] for m in models})==len({m['release_skew_tick'] for m in models})==1
        releases.append({'epoch':epoch,'release_skew_us':models[0]['release_skew_tick']/1000.})
        errors.extend(m['error_tick']/1000. for m in models)
    return {'enabled':1,'mode':'each','warmup_explicit':warmup,
            'calibrations_per_rank':len(epochs),'calibration_epochs_checked':epochs,
            'model_count':16*len(epochs),
            'release_skew_us':clock_stats([r['release_skew_us'] for r in releases]),
            'release_skew_by_epoch':releases,'error_halfwidth_us':clock_stats(errors),
            'caveat':'Every measured epoch has its own calibration and deadline gate. Initial model error, post-call stamping and polling remain; no independent physical clock accuracy measurement.'},rows


def merge_trace_clocks(profiles,rows):
    by_rank={p['rank']:p for p in profiles}
    by_model={row['rank']:{m['epoch']:m for m in row['calibrations']} for row in rows}
    native=rows[0]['entry_skew_records']
    assert len(native)==50
    merged=[]
    for index in range(50):
        epoch=index+4
        models={rank:by_model[rank][epoch] for rank in range(16)}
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
        epoch=row['epoch'];index=epoch-4;target=row['critical_rank']
        models={rank:by_model[rank][epoch] for rank in range(16)}
        target_model=models[target]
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
            'aligned_clock_caveat':'Per-epoch corrected local submission/observation times include model error, post-call submission stamps and polling. These are not isolated network latencies.'}
