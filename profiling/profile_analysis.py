"""Analysis of schema1 scalar observations; never treats overlapping spans as busy time."""
import csv
import json
import statistics as stats
from pathlib import Path

W = dict(schema=0,gen=1,rank=2,core=3,bs=4,mode=5,entry=6,prepared=7,
         credit_begin=8,credit_poll=9,credit_end=10,send_begin=11,send_end=12,
         final_begin=13,final_end=14,tr_init=15,tr_begin=16,first=17,tr_end=18,
         barrier_begin=19,barrier_sync=20,barrier_end=21,state_end=22,export_begin=23,
         probe=24,empty=25,probes=26,empty_probes=27,pack=28,send=29,drain=30,
         raws=31,partials=32,tokens=33,rows=34)


def triple(xs):
    return [round(f(xs), 3) for f in (min, stats.median, max)]


def pipe_metrics(pdir):
    paths = sorted(Path(pdir).rglob('kernel_details.csv'))
    selected = []
    columns = []
    for path in paths:
        with path.open(newline='', encoding='utf-8-sig') as fh:
            reader = csv.DictReader(fh)
            rows = [r for r in reader if any('combine_ep16_jit' in str(v) for v in r.values())]
        if not rows:
            continue
        assert len(rows) == 50, (path, len(rows))
        columns = list(rows[0])
        for key in columns:
            if not any(t in key.lower() for t in ('vec', 'mte', 'scalar', 'stall', 'pipe')):
                continue
            vals = []
            for row in rows[40:50]:
                try:
                    vals.append(float(str(row[key]).strip().rstrip('%')))
                except (ValueError, TypeError):
                    pass
            if vals:
                selected.append((key, round(stats.mean(vals), 4)))
        break
    return dict(values=dict(selected), columns=columns, csv_files=len(paths))


def rank_record(cube, rank, bs, mode, durations, pdir, clock_model):
    """cube[64,56,128]. Last50 generations map exactly to profiled graph iter0..49."""
    rows = [r for generation in cube for r in generation if r[0] == 1]
    assert rows
    by_gen = {}
    for r in rows:
        assert r[W['rank']] == rank and r[W['bs']] == bs and r[W['mode']] == int(mode[1])
        by_gen.setdefault(r[W['gen']], {})[r[W['core']]] = r
    end = max(by_gen)
    for generation in range(end - 49, end + 1):
        assert set(by_gen[generation]) == set(range(56)), (generation, 'missing core records')
    generations = [by_gen[g] for g in range(end - 9, end + 1)]
    core_metrics = [{ } for _ in range(56)]
    raw_later = partial_later = tied = 0
    lags = []
    envelope = []
    for gen in generations:
        ep = [gen[c] for c in range(24)]
        send_med, send_last = stats.median(r[12] for r in ep), max(r[12] for r in ep)
        final_med, final_last = stats.median(r[14] for r in ep), max(r[14] for r in ep)
        envelope.append((max(r[22] for r in gen.values()) - min(r[6] for r in gen.values())) / 1000)
        for c, row in gen.items():
            def at(key):return row[W[key]]
            def dt(end, start):return (at(end) - at(start)) / 1000
            m = dict(init=dt('prepared', 'entry'), barrier=dt('state_end','barrier_begin'),
                     barrier_sync=dt('barrier_sync','barrier_begin'),
                     barrier_post_sync=dt('barrier_end','barrier_sync'),
                     state_write=dt('state_end','barrier_end'), credit=dt('credit_end','credit_begin'),
                     probe=at('probe')/1000, empty_probe=at('empty')/1000,
                     probe_calls=at('probes'), empty_calls=at('empty_probes'),
                     raw_packets=at('raws'), partial_packets=at('partials'))
            if at('credit_poll'):
                m['credit_poll']=dt('credit_poll','credit_begin')
                m['credit_sync']=dt('credit_end','credit_poll')
            if c < 24:
                m.update(send=dt('send_end','send_begin'), phase2=dt('final_end','final_begin'),
                         phase2_nonprobe=dt('final_end','final_begin')-m['probe'], rows=at('rows'))
                for i in range(at('tokens')):
                    token=row[64+i*8:72+i*8]
                    if token[0] and token[6] and token[2] and token[3]:
                        lag=(token[3]-token[2])/1000
                        lags.append(lag)
                        if lag>0:partial_later+=1
                        elif lag<0:raw_later+=1
                        else:tied+=1
            else:
                total=dt('tr_end','tr_begin')
                m.update(init=dt('tr_init','entry'), total=total, nonprobe=total-m['probe'],
                         pack=at('pack')/1000, partial_send_issue=at('send')/1000,
                         send_drain=at('drain')/1000,
                         finish_vs_ep_send_med=(at('tr_end')-send_med)/1000,
                         finish_vs_ep_send_last=(at('tr_end')-send_last)/1000,
                         finish_vs_ep_final_med=(at('tr_end')-final_med)/1000,
                         finish_vs_ep_final_last=(at('tr_end')-final_last)/1000)
                if at('first'):m['first_ready']=dt('first','tr_begin')
            assert m['barrier'] >= 0 and m['probe'] >= 0
            for key, value in m.items():core_metrics[c].setdefault(key,[]).append(value)
    roles={}
    for role, indices in [('endpoint',range(24)),('transit',range(24,56))]:
        keys=set.union(*(set(core_metrics[c]) for c in indices))
        roles[role]={k:triple([stats.mean(core_metrics[c][k]) for c in indices if k in core_metrics[c]]) for k in sorted(keys)}
    kernel_tail=durations[40:50]
    assert len(durations)==50
    # Official clock model uses 1GHz; report both envelopes without fitting scale to force agreement.
    return dict(rank=rank, generations=[end-9,end], iterations=[40,49], tick_hz=1_000_000_000,
                clock_model=clock_model, kernel50_us=stats.mean(durations), kernel10_us=stats.mean(kernel_tail),
                envelope_us=stats.mean(envelope), roles=roles,
                readiness=dict(partial_later=partial_later,raw_later=raw_later,same_probe=tied,
                               partial_minus_raw_us=triple(lags) if lags else None),
                pipes=pipe_metrics(pdir))


def case_summary(ranks, plain_ranks):
    assert len(ranks)==len(plain_ranks)==16
    slow=max(ranks,key=lambda r:r['kernel10_us'])
    roles={}
    for role in ('endpoint','transit'):
        common=set.intersection(*(set(r['roles'][role]) for r in ranks))
        roles[role]={
            'slow_rank':slow['rank'],
            'slow_card':slow['roles'][role],
            'median_card':{k:[round(stats.median(r['roles'][role][k][i] for r in ranks),3) for i in range(3)] for k in common},
        }
    return dict(roles=roles, per_rank=ranks, plain_per_rank=plain_ranks,
                slow_rank=slow['rank'],
                kernel=dict(plain_slow50=max(r['kernel50_us'] for r in plain_ranks),
                            plain_slow10=max(r['kernel10_us'] for r in plain_ranks),
                            diag_slow50=max(r['kernel50_us'] for r in ranks),
                            diag_slow10=slow['kernel10_us'],
                            plain_median10=stats.median(r['kernel10_us'] for r in plain_ranks),
                            diag_median10=stats.median(r['kernel10_us'] for r in ranks),
                            diag_envelope_slow=max(r['envelope_us'] for r in ranks)),
                readiness=slow['readiness'])
