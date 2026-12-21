"""Check the ten light epochs against their own calibrated rank clock models."""
from combine_each_clock_analyze import clock_stats


def merge_light_clocks(profiles,rows):
    profiles={p['rank']:p for p in profiles}
    models={row['rank']:{model['epoch']:model for model in row['calibrations']} for row in rows}
    native=rows[0]['entry_skew_records'];assert len(native)==10
    merged=[]
    for index,epoch in enumerate(range(4,14)):
        records={rank:profiles[rank]['clock_epochs'][index] for rank in range(16)}
        assert all(record['epoch']==epoch for record in records.values())
        entries={rank:record['entry_tick']+models[rank][epoch]['offset_tick'] for rank,record in records.items()}
        assert all(tick>=models[rank][epoch]['reference_tick'] for rank,tick in entries.items())
        first=min(entries,key=entries.get);last=max(entries,key=entries.get);skew=entries[last]-entries[first]
        assert native[index]=={'epoch':epoch,'first_rank':first,'last_rank':last,'entry_skew_ticks':skew}
        critical=max(range(16),key=lambda rank:profiles[rank]['samples_us'][index])
        merged.append({'epoch':epoch,'first_rank':first,'last_rank':last,'entry_skew_us':skew/1000.,
                       'critical_rank':critical,'critical_duration_us':profiles[critical]['samples_us'][index],
                       'critical_entry_delay_us':(entries[critical]-entries[first])/1000.})
    return {'entry_skew_records':merged,'entry_skew_summary_us':clock_stats([r['entry_skew_us'] for r in merged]),
            'first_measured_entry_skew':merged[0],'largest_entry_skew':max(merged,key=lambda r:r['entry_skew_us']),
            'aligned_slow_epochs':sorted(merged,key=lambda r:r['critical_duration_us'],reverse=True)[:3],
            'aligned_clock_caveat':'Per-epoch corrected entry estimates include calibration error; no physical sub-microsecond synchronization guarantee.'}
