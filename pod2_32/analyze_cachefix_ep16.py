"""只读取绿区已有trace和性能记录，比较发送尾部、drain及规约区间。"""
import collections
import csv
import json
from pathlib import Path
import statistics
import struct
import sys

import native_trace

CURRENT = Path('D:/1-code/261209_mega/profiling/1216_cachefix_ep16')
PREVIOUS = Path('D:/1-code/261209_mega/profiling/1216_tilexr_reduce_ep16')
MATRIX = Path('D:/1-code/261209_mega/sentinel32-compare/reports/matrix01-export05')
OUTPUT = CURRENT / 'analysis'
ORG = '2e382568da63fe28f45f4397949465a0d20980e1'
FIXED = '5eea22992428c920b7a62dde1afab853c5a47486'
TILEXR = 'c6b9053535e338f7173e74f3f0a4aa84900bfc06'
OLD = '6d2993886ed248f7c0425550a989406ffdb8d777'


def stats(values):
    values = list(values)
    if not values:
        return None
    return dict(n=len(values), p50=round(statistics.median(values), 4),
        p95=round(native_trace.percentile(values, .95), 4),
        min=round(min(values), 4), max=round(max(values), 4))


def read_lanes(path, metadata):
    shape, data = native_trace.npy_payload(path)
    assert shape[0] == 96 and shape[2] == 8 and metadata['complete'] and metadata['dropped'] == 0
    result, records = [], 0
    for lane in range(shape[0]):
        offset = lane * shape[1] * 64
        count, dropped, start, stop, low_latency, magic = struct.unpack_from('<6q', data, offset)
        assert magic == native_trace.MAGIC and dropped == 0 and low_latency == 1 and 0 <= count <= shape[1]-2
        rows = list(struct.iter_unpack('<8q', data[offset+64:offset+64*(count+1)]))
        assert all(row[1] >= row[0] for row in rows) and stop >= start
        records += count
        result.append((lane, start, stop, rows))
    assert records == metadata['records']
    return result


def capture(folder, raw, pin, world, label, source_variant=None):
    ranks, config = native_trace.case_info(folder, world_size=world)
    assert config['bs'] == 256 and config['backend'] == 'mte'
    variant = source_variant or config['variant']
    assert (variant == 'original') == (config['variant'] == 'original')
    config['variant'] = variant
    saved = json.loads((raw/'meta'/(variant+'-build-source.json')).read_text())
    assert saved['original_revision'] == pin
    names = json.loads((raw/'meta'/('phase-names-'+variant+'.json')).read_text())
    lanes, origins, alignment, counts, references = {}, {}, {}, collections.Counter(), set()
    durations = []
    for rank, (path, rows) in sorted(ranks.items()):
        assert len(rows) == 3 and rows[-1]['profiled']
        assert rows[-1]['mismatch'] == rows[-1]['nan'] == rows[-1]['tail_mismatch'] == 0
        meta = json.loads(path.with_name(f'rank{rank:02d}-phase.json').read_text())
        assert meta['clock_alignment'] == rows[-1]['alignment']
        alignment[rank] = rows[-1]['alignment']
        references.add(alignment[rank]['reference_cycle'])
        durations.append(rows[-1]['duration_us'])
        decoded = read_lanes(path.with_name(f'rank{rank:02d}-phase.npy'), meta)
        origins[rank] = min(start for _, start, stop, _ in decoded if stop > start)
        for lane, start, stop, events in decoded:
            counts.update(names[str(row[2])] for row in events)
            if lane % 3 == 0:
                continue
            aiv = (lane//3)*2 + lane%3 - 1
            grouped = collections.defaultdict(list)
            for row in events:
                grouped[names[str(row[2])]].append(row)
            lanes[rank, aiv] = dict(start=start, stop=stop, events=grouped)
    assert len(references) == 1 and len(lanes) == world*64
    origin = min(origins[rank]+alignment[rank]['offset_cycles'] for rank in ranks)
    return dict(config, label=label, revision=pin, lanes=lanes, origins=origins, alignment=alignment,
        origin=origin, event_counts=dict(counts), profile_event_max_us=max(durations))


def analyze(case):
    world, bs = case['ranks'], case['bs']
    experts, topk = 384//world, 6
    buckets = [[[] for _ in range(experts)] for _ in range(world)]
    for source in range(world):
        for token in range(bs):
            for slot in range(topk):
                route = source*bs*topk+token*topk+slot
                buckets[route%world][(route//world)%experts].append((source, token, slot))
    posts, senders, rank_tails = {}, {}, {}
    lane_rows = []
    for (rank, aiv), lane in sorted(case['lanes'].items()):
        issues = sorted(lane['events']['CombineIssue'])
        if not issues:
            continue
        assert aiv%2 == 1
        index = collections.Counter()
        for row in issues:
            _, end, _, block, expert, count, *_ = row
            assert block == expert and 0 <= expert < experts and count == 1
            source_row = aiv//2+32*index[expert]
            index[expert] += 1
            key = buckets[rank][expert][source_row]
            assert key not in posts
            posts[key] = end+case['alignment'][rank]['offset_cycles']
        first, last = min(row[0] for row in issues), max(row[1] for row in issues)
        senders[rank, aiv] = dict(begin=first, end=last, count=len(issues),
            end_us=(last-case['origins'][rank])/1000,
            span_us=(last-first)/1000, active_us=sum(row[1]-row[0] for row in issues)/1000)
    assert len(posts) == world*bs*topk
    for rank in range(world):
        rank_tails[rank] = max(row['end'] for (r, _), row in senders.items() if r == rank)
    for (rank, aiv), lane in sorted(case['lanes'].items()):
        grouped = lane['events']
        reduce = sorted(grouped['ReduceTail'])
        assert len(reduce) == 4 and {row[3] for row in reduce} == set(range(aiv, bs, 64))
        first, last = reduce[0][0], max(row[1] for row in reduce)
        aligned_first = first+case['alignment'][rank]['offset_cycles']
        required_issue = max(posts[rank, reduce[0][3], slot] for slot in range(topk))
        drains = sorted(grouped['CommDrain'])
        row = dict(label=case['label'], variant=case['variant'], rank=rank, aiv=aiv,
            reduce_first_token=reduce[0][3], reduce_first_us=(first-case['origins'][rank])/1000,
            reduce_last_end_us=(last-case['origins'][rank])/1000,
            reduce_sum_us=sum(event[1]-event[0] for event in reduce)/1000,
            reduce_start_interval_us=statistics.median((b[0]-a[0])/1000 for a,b in zip(reduce,reduce[1:])),
            probe_count=len(grouped['SentinelProbe']),
            probe_sum_us=sum(event[1]-event[0] for event in grouped['SentinelProbe'])/1000,
            route_load_sum_us=sum(event[1]-event[0] for event in grouped['ReduceRouteLoad'])/1000,
            route_accumulate_sum_us=sum(event[1]-event[0] for event in grouped['ReduceRouteAccumulate'])/1000,
            drain_count=len(drains), drain_sum_us=sum(event[1]-event[0] for event in drains)/1000,
            required_issue_to_first_reduce_us=(aligned_first-required_issue)/1000,
            lane_stop_us=(lane['stop']-case['origins'][rank])/1000)
        if (rank,aiv) in senders:
            sender = senders[rank,aiv]
            row.update(push_end_us=sender['end_us'], push_span_us=sender['span_us'],
                push_active_us=sender['active_us'], push_to_first_reduce_us=(first-sender['end'])/1000,
                after_own_and_required_issue_us=(aligned_first-max(required_issue,sender['end']+case['alignment'][rank]['offset_cycles']))/1000)
        if case['variant'] != 'original':
            expected_drains = 1 if case['revision'] == OLD else 2
            assert len(drains) == expected_drains and drains[-1][0] >= last
            row.update(exit_drain_us=(drains[-1][1]-drains[-1][0])/1000,
                last_reduce_to_exit_drain_us=(drains[-1][0]-last)/1000)
            if expected_drains == 2:
                assert drains[0][1] <= first
                assert not grouped['SentinelProbe'] or drains[0][1] <= min(event[0] for event in grouped['SentinelProbe'])
                row.update(entry_drain_us=(drains[0][1]-drains[0][0])/1000,
                    entry_drain_to_first_reduce_us=(first-drains[0][1])/1000,
                    between_drains_us=(drains[-1][0]-drains[0][1])/1000)
        lane_rows.append(row)
    keys = ['reduce_first_us','reduce_last_end_us','reduce_sum_us','reduce_start_interval_us',
        'probe_count','probe_sum_us','route_load_sum_us','route_accumulate_sum_us',
        'drain_count','drain_sum_us','entry_drain_us','exit_drain_us',
        'entry_drain_to_first_reduce_us','last_reduce_to_exit_drain_us','between_drains_us',
        'push_end_us','push_span_us','push_active_us','push_to_first_reduce_us',
        'after_own_and_required_issue_us','required_issue_to_first_reduce_us','lane_stop_us']
    summary = dict(label=case['label'], case=case['case'], revision=case['revision'], ranks=world, bs=bs,
        variant=case['variant'], captures=1, profile_event_max_us=round(case['profile_event_max_us'],4),
        event_counts=case['event_counts'],
        rank_push_end_us=stats((rank_tails[rank]-case['origins'][rank])/1000 for rank in rank_tails),
        global_push_end_us=round((max(rank_tails[rank]+case['alignment'][rank]['offset_cycles'] for rank in rank_tails)-case['origin'])/1000,4),
        calibration_error_bound_us=stats(row['error_bound_cycles']/1000 for row in case['alignment'].values()),
        even={key:stats(row[key] for row in lane_rows if row['aiv']%2 == 0 and key in row) for key in keys},
        odd={key:stats(row[key] for row in lane_rows if row['aiv']%2 == 1 and key in row) for key in keys},
        rank0_samples=[{key:round(value,4) if isinstance(value,float) else value for key,value in row.items()}
            for row in lane_rows if row['rank']==0 and row['aiv'] in (0,1,2,3,62,63)])
    return summary, senders, lane_rows


def clock_evidence(root, saved):
    raw = Path(saved['raw'])
    result = []
    for variant in ('original','sentinel'):
        cases = [path for path in (raw/'cases').iterdir() if '-perf-' in path.name and path.name.startswith('pr3-' if variant=='original' else 'sentinel-')]
        assert len(cases) == 3
        models, references, skews = [], set(), []
        rank_records = warmups = measured = 0
        for case in cases:
            ranks, config = native_trace.case_info(case, world_size=16)
            assert config['bs'] == 256 and config['backend'] == 'mte'
            for rank, (_, rows) in ranks.items():
                assert len(rows) == 40 and sum(row['measured'] for row in rows) == 30
                for row in rows:
                    model = row['alignment']
                    assert set(('reference_cycle','offset_cycles','error_bound_cycles','release_cycle','release_skew_cycles')) <= set(model)
                    assert model['release_cycle'] >= model['reference_cycle']
                    assert not row['profiled']
                    rank_records += 1
                    measured += int(row['measured']);warmups += int(not row['measured'])
                    models.append(model['error_bound_cycles']/1000)
                    if rank == 0:
                        assert model['reference_cycle'] not in references
                        references.add(model['reference_cycle']);skews.append(model['release_skew_cycles']/1000)
        result.append(dict(variant=variant,runs=3,rank_launch_records=rank_records,warmup_rank_launches=warmups,
            measured_rank_launches=measured,clock_models_present=rank_records,aligned_launch_rounds=len(references),
            release_skew_us=stats(skews),calibration_error_us=stats(models)))
    return dict(root=str(root),records=result)


def write_csv(path, rows):
    fields = list(dict.fromkeys(key for row in rows for key in row))
    with path.open('w',newline='',encoding='utf-8-sig') as stream:
        writer=csv.DictWriter(stream,fieldnames=fields);writer.writeheader();writer.writerows(rows)


def main():
    OUTPUT.mkdir(exist_ok=True)
    summaries, senders, all_rows, clocks, performances = {}, {}, [], [], []
    for label, root, sentinel_pin in (('fixed16',CURRENT,FIXED),('before_cachefix16',PREVIOUS,TILEXR)):
        saved=json.loads((root/'summary.json').read_text(encoding='utf-8'))
        assert saved['revisions']==dict(original=ORG,sentinel=sentinel_pin) and saved['ep']==16 and saved['bs']==256
        raw=Path(saved['raw'])
        folders=[path for path in (raw/'cases').iterdir() if '-profile-' in path.name]
        assert len(folders)==2
        for folder in sorted(folders):
            variant='original' if folder.name.startswith('pr3-') else 'sentinel'
            case=capture(folder,raw,ORG if variant=='original' else sentinel_pin,16,label)
            summary,sender,rows=analyze(case)
            summaries[label,variant]=summary;senders[label,variant]=sender;all_rows.extend(rows)
        clocks.append(clock_evidence(root,saved))
        performances.append(dict(label=label,nodes=saved['nodes'],performance=saved['performance']))
    old32=[]
    if MATRIX.exists():
        folders=[path for path in (MATRIX/'cases').iterdir() if '-bs256-' in path.name and '-profile-mte' in path.name]
        assert len(folders)==2
        for folder in sorted(folders):
            variant='original' if folder.name.startswith('pr3-') else 'sentinel'
            case=capture(folder,MATRIX,ORG if variant=='original' else OLD,32,'before_tilexr32')
            summary,sender,rows=analyze(case)
            old32.append(summary);all_rows.extend(rows)
    pairs=[]
    for label in ('fixed16','before_cachefix16'):
        org,fixed=summaries[label,'original'],summaries[label,'sentinel']
        left,right=senders[label,'original'],senders[label,'sentinel']
        assert set(left)==set(right) and all(left[key]['count']==right[key]['count'] for key in left)
        pairs.append(dict(label=label,original_rank_tail_us=org['rank_push_end_us'],sentinel_rank_tail_us=fixed['rank_push_end_us'],
            original_global_tail_us=org['global_push_end_us'],sentinel_global_tail_us=fixed['global_push_end_us'],
            paired_sender_end_delta_us=stats(right[key]['end_us']-left[key]['end_us'] for key in left),
            original_clock_error_us=org['calibration_error_bound_us'],sentinel_clock_error_us=fixed['calibration_error_bound_us'],
            significance='one capture per variant; lanes/ranks are not independent repeated launches'))
    result=dict(cases=list(summaries.values()),historical_old32=old32,push_pairs=pairs,clocks=clocks,performance=performances,
        semantics=dict(push='Last CombineIssue end is an issue boundary, not proof of remote DMA arrival',
            reduce_tail='Original/old Sentinel starts after payload wait; c6/fixed starts before payload loads and includes restore issue',
            route_accumulate='Includes input wait, cast, Vector barriers and accumulation; not pure arithmetic duration',
            origin='Rank minimum active lane start; global uses recorded offset calibration',new_npu_tests=0))
    (OUTPUT/'summary.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    write_csv(OUTPUT/'per-aiv.csv',all_rows)
    # 完整逐lane数据留在绿区，HAPI仅返回统计摘要。
    for row in result['cases']+old32:
        row.pop('rank0_samples',None)
        for parity in ('even','odd'):
            row[parity]={key:None if value is None else {name:value[name] for name in ('p50','p95')}
                for key,value in row[parity].items()}
    output=dict(stage='CACHEFIX_PROFILE_ANALYSIS_COMPLETE',root=str(OUTPUT),**result)
    encoded=json.dumps(output,separators=(',',':'),allow_nan=False)
    assert len(encoded.encode('utf-8'))<55000,'ANALYSIS_SUMMARY_TOO_LARGE'
    print(encoded,flush=True)
    return 0


if __name__=='__main__':
    try:raise SystemExit(main())
    except Exception as error:
        frames=[]
        frame=error.__traceback__
        while frame is not None:
            frames.append(dict(file=Path(frame.tb_frame.f_code.co_filename).name,
                function=frame.tb_frame.f_code.co_name,line=frame.tb_lineno))
            last_frame=frame.tb_frame
            frame=frame.tb_next
        facts={key:last_frame.f_locals[key] for key in ('label','rank','aiv','variant','pin','world','bs',
            'count','records','block','expert','source_row','rank_records','warmups','measured')
            if key in last_frame.f_locals and isinstance(last_frame.f_locals[key],(str,int,float,bool))}
        for key in ('reduce','drains','rows','issues','folders','references','posts'):
            value=last_frame.f_locals.get(key)
            if isinstance(value,(list,tuple,set,dict)):facts[key+'_count']=len(value)
        meta=last_frame.f_locals.get('meta')
        if isinstance(meta,dict):facts['meta']={key:meta.get(key) for key in ('complete','dropped','records','shape')}
        print('CACHEFIX_PROFILE_ANALYSIS_ERROR '+json.dumps(dict(error=type(error).__name__,
            detail=str(error)[:450],frames=frames[-5:],facts=facts),separators=(',',':')),file=sys.stderr)
        raise SystemExit(1)
