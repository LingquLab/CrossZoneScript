"""Host-only timing analysis. Parent/child and concurrent times are not additive."""
import statistics
from instrument_wave_profile import FIELDS

TIMES=('acquire','send0','send1','quiet','partial_poll','incoming_poll','partial_compute','final_compute',
       'task_read','payload_read','math','store','credit_join','credit_publish','send_descriptor','send_enqueue','send_publish')
COUNTS=('send_rows','partial_tasks','final_tasks','input_rows','incoming_checks','partial_checks')

def median(values):return round(statistics.median(values),4)

def summarize(profiles):
    cases={};all_rows=[];senders=None
    for profile in profiles:
        assert tuple(profile['fields'])==FIELDS and profile['cycles_per_second']==1000000000
        assert len(profile['records'])==16*56
        assert senders in (None,profile['send_cores']);senders=profile['send_cores']
        for values in profile['records']:
            row=dict(zip(FIELDS,values));row['duration']=(row['end']-row['begin'])/1000
            row['role']=(row['role_end']-row['role_begin'])/1000
            assert row['rank']==profile['rank'] and row['begin']<=row['role_begin']<=row['role_end']<=row['end']
            for key in TIMES:row[key]/=1000
            cases.setdefault((row['rank'],row['epoch']),[]).append(row);all_rows.append(row)
    assert len(profiles)==16 and len(cases)==16*16
    critical_send=[];critical_reduce=[];critical_kernel=[];coordinators=[]
    for key,rows in cases.items():
        assert len(rows)==56 and sorted(r['core'] for r in rows)==list(range(56))
        critical_send.append(max((r for r in rows if r['core']<senders),key=lambda r:r['role']))
        critical_reduce.append(max((r for r in rows if r['core']>=senders),key=lambda r:r['role']))
        critical_kernel.append(max(rows,key=lambda r:r['duration']))
        coordinators.append(next(r for r in rows if r['core']==0))
    def aggregate(rows):
        return dict(role_us=median([r['role'] for r in rows]),duration_us=median([r['duration'] for r in rows]),
                    stage_us={key:median([r[key] for r in rows]) for key in TIMES},
                    counts={key:median([r[key] for r in rows]) for key in COUNTS},
                    most_common_cores=statistics.multimode([r['core'] for r in rows])[:8])
    sender_accounted=('acquire','send0','send1','quiet','partial_poll')
    reducer_accounted=('acquire','incoming_poll','partial_poll','partial_compute','final_compute')
    for row in all_rows:
        items=sender_accounted if row['core']<senders else reducer_accounted
        row['unattributed_role']=row['role']-sum(row[k] for k in items)
        # Measurement clock reads and loop/scalar/marker work remain unattributed.
        assert row['unattributed_role']>=-0.01
    result=dict(ranks=16,retained_epochs_per_rank=16,cores=56,send_cores=senders,
                slowest_sender_per_rank_epoch=aggregate(critical_send),
                slowest_reducer_per_rank_epoch=aggregate(critical_reduce),
                core0_coordinator=aggregate(coordinators),
                critical_core_duration_us=median([r['duration'] for r in critical_kernel]),
                unaccounted_role_us=dict(sender=median([r['unattributed_role'] for r in critical_send]),reducer=median([r['unattributed_role'] for r in critical_reduce])))
    return result
