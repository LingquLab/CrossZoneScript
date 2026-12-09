"""Summarize P2 scalar-clock stages; report async issue cost explicitly."""
import statistics
from instrument_wave_p3_gate0 import FIELDS,TIMES,COUNTS

def summarize_profiles(profiles):
    groups={};senders=None
    for profile in profiles:
        assert profile['schema']==3 and tuple(profile['fields'])==FIELDS and profile['cycles_per_second']==1000000000
        assert len(profile['records'])==16*56
        assert senders in (None,profile['send_cores']);senders=profile['send_cores']
        for values in profile['records']:
            r=dict(zip(FIELDS,values))
            assert r['rank']==profile['rank'] and r['begin']<=r['role_begin']<=r['role_end']<=r['end']
            r['duration']=(r['end']-r['begin'])/1000
            r['role']=(r['role_end']-r['role_begin'])/1000
            for key in TIMES:r[key]/=1000
            groups.setdefault((r['rank'],r['epoch']),[]).append(r)
    assert len(profiles)==16 and len(groups)==16*16
    selected={role:[] for role in ('sender','aggregator','follower','coordinator')}
    critical=[];entry_spans=[];envelopes=[]
    for records in groups.values():
        assert len(records)==56 and sorted(r['core'] for r in records)==list(range(56))
        selected['sender'].append(max((r for r in records if r['core']<senders),key=lambda r:r['role']))
        selected['aggregator'].append(next(r for r in records if r['core']==senders))
        selected['follower'].append(max((r for r in records if r['core']>senders),key=lambda r:r['role']))
        selected['coordinator'].append(next(r for r in records if r['core']==0))
        critical.append(max(r['duration'] for r in records))
        entry_spans.append((max(r['begin'] for r in records)-min(r['begin'] for r in records))/1000)
        envelopes.append((max(r['end'] for r in records)-min(r['begin'] for r in records))/1000)
    columns=('duration','role')+TIMES+COUNTS
    def med(rows,key):return round(statistics.median(r[key] for r in rows),3)
    roles={role:[med(rows,key) for key in columns] for role,rows in selected.items()}
    return dict(ranks=16,epochs_per_rank=16,cores=56,send_cores=senders,columns=list(columns),roles=roles,median_max_core_duration_us=round(statistics.median(critical),3),median_core_entry_span_us=round(statistics.median(entry_spans),3),median_core_clock_envelope_us=round(statistics.median(envelopes),3))
