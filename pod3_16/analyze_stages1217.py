"""Compare saved ABBA stages and same-device traffic; no SSH or NPU launches."""
import collections
import csv
import json
from pathlib import Path
import statistics
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'pod2_32'))
import native_trace
from abba_pushonly_common import PIN,distribution,summarize

ROOT=Path('D:/1-code/261209_mega/profiling/1217_pod3_pushonly_abba_ep16')
STAGES=('before_first_issue','issue_intervals','between_issues','last_issue_to_drain',
        'push_only_drain','drain_to_exit_drain','exit_comm_drain','after_exit_drain')
CATEGORIES=('self','same_device_remote_node','different_device_same_node','different_device_remote_node')


def stats(values):
    result=distribution(list(values))
    return {key:(value if key=='n' else round(value,4)) for key,value in result.items()}


def triplet(a,b):return dict(A=round(a,4),B=round(b,4),B_minus_A=round(b-a,4))


def bucket_routes():
    buckets=[[[] for _ in range(24)] for _ in range(16)]
    for receiver in range(16):
        for token in range(256):
            for slot in range(6):
                route=receiver*1536+token*6+slot
                buckets[route%16][route//16%24].append((receiver,token,slot))
    assert all(len(rows)==64 for rank in buckets for rows in rank)
    return buckets


def category(sender,receiver):
    if sender==receiver:return 'self'
    if sender%8==receiver%8:return 'same_device_remote_node'
    if sender//8==receiver//8:return 'different_device_same_node'
    return 'different_device_remote_node'


def sender_stages(start,stop,events):
    issues=sorted(events['CombineIssue'])
    drains=events['PushOnlyDrain'];exits=events['CommDrain']
    assert len(issues)==48 and len(drains)==len(exits)==1
    assert all(left[1]<=right[0] for left,right in zip(issues,issues[1:]))
    drain,exit_drain=drains[0],exits[0]
    boundaries=[start,issues[0][0],issues[-1][1],drain[0],drain[1],exit_drain[0],exit_drain[1],stop]
    assert boundaries==sorted(boundaries),'SENDER_STAGE_BOUNDARY_ORDER'
    values=dict(before_first_issue=issues[0][0]-start,
        issue_intervals=sum(row[1]-row[0] for row in issues),
        between_issues=sum(right[0]-left[1] for left,right in zip(issues,issues[1:])),
        last_issue_to_drain=drain[0]-issues[-1][1],push_only_drain=drain[1]-drain[0],
        drain_to_exit_drain=exit_drain[0]-drain[1],exit_comm_drain=exit_drain[1]-exit_drain[0],
        after_exit_drain=stop-exit_drain[1])
    assert all(value>=0 for value in values.values()) and sum(values.values())==stop-start
    values['lane_total']=stop-start
    return {key:value/1000 for key,value in values.items()}


def write_csv(path,rows):
    assert rows
    with path.open('w',newline='',encoding='utf-8-sig') as stream:
        writer=csv.DictWriter(stream,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)


def means(frames,keys,fields):
    output={}
    for field in fields:
        values={mode:statistics.mean(frames[position]['lanes'][key][field]
            for position in positions for key in keys) for mode,positions in (('A',(0,3)),('B',(1,2)))}
        output[field]=triplet(values['A'],values['B'])
    return output


def main():
    performance=json.loads((ROOT/'perf-summary.json').read_text(encoding='utf-8'))
    profile=json.loads((ROOT/'profile-summary.json').read_text(encoding='utf-8'))
    assert performance['stage']=='ABBA_PERFORMANCE_COMPLETE' and profile['stage']=='ABBA_PROFILING_COMPLETE'
    assert performance['native_revision']==profile['native_revision']==PIN and profile['nodes']==performance['nodes']==[58,59]
    assert profile['bench_sha256']==performance['bench_sha256']=='a5efc765d518d3fabd74bf1219220f01e0453163e283404aaf76afdc144e1690'
    raw=Path(profile['raw'])
    names=json.loads((raw/'meta/phase-names-tokenmajor.json').read_text())
    folders=list((raw/'cases').iterdir());assert len(folders)==1
    ranks,_=native_trace.case_info(folders[0],world_size=16)
    records={rank:rows for rank,(_,rows) in ranks.items()}
    identities={rank:json.loads(path.with_name(f'rank{rank:02d}-abba-identity.json').read_text()) for rank,(path,_) in ranks.items()}
    checked=summarize(records,identities,'profile')
    assert checked['aligned_launches']==12 and checked['paired_blocks']==1
    assert {item['binary_before']['sha256'] for item in identities.values()}=={'b1a131937820ff6ef3cc587122200919dd3a85be3587fc877d39dd65287cfbd3'}
    buckets=bucket_routes();frames=[];lane_csv=[];issue_csv=[]
    for position in range(4):
        mode='ABBA'[position];frame=dict(position=position,mode=mode,lanes={},issues={},rank_bounds={},alignments={},event_counts=collections.Counter())
        refs=set();all_starts=[];latest_push=[];latest_drain=[];latest_aic_wait=[];latest_stop=[]
        for rank,(path,rows) in sorted(ranks.items()):
            record=next(row for row in rows if row['profiled'] and row['position']==position)
            assert record['mode']==mode and record['bank']==position%2
            npy=path.parent/record['trace_file'];binary=npy.with_suffix('.bin')
            info=json.loads(npy.with_suffix('.bin.json').read_text())
            assert info['complete'] and info['dropped']==0 and info['clock_alignment']==record['alignment']
            assert info['shape'][0]==96
            offset=record['alignment']['offset_cycles'];refs.add(record['alignment']['reference_cycle'])
            decoded=list(native_trace.lanes(binary,info))
            assert sum(len(events) for _,_,_,events in decoded)==info['records']
            origin=min(start for _,start,stop,_ in decoded if stop>start)
            frame['alignments'][rank]=offset
            frame['rank_bounds'][rank]=dict(start=origin,stop=max(stop for _,_,stop,_ in decoded),kernel_us=record['duration_us'])
            for lane,start,stop,events in decoded:
                assert stop>=start and start>0
                grouped=collections.defaultdict(list)
                for event in events:
                    grouped[names[str(event[2])]].append(event);frame['event_counts'][names[str(event[2])]]+=1
                all_starts.append(start+offset);latest_stop.append(stop+offset)
                key=(rank,lane)
                if lane%3==0:
                    wait=grouped['CombineExitWait'];assert len(wait)==1
                    begin,end=wait[0][:2]
                    assert start<=begin<=end<=stop
                    metrics=dict(aic_before_wait=(begin-start)/1000,aic_exit_wait=(end-begin)/1000,
                                 aic_cleanup_tail=(stop-end)/1000,lane_total=(stop-start)/1000)
                    latest_aic_wait.append(end+offset)
                elif lane%3==1:
                    assert not grouped['CombineIssue'] and not grouped['PushOnlyDrain']
                    assert len(grouped['CommDrain'])==1
                    begin,end=grouped['CommDrain'][0][:2]
                    metrics=dict(even_before_exit_drain=(begin-start)/1000,even_exit_drain=(end-begin)/1000,
                                 even_after_exit_drain=(stop-end)/1000,lane_total=(stop-start)/1000)
                else:
                    metrics=sender_stages(start,stop,grouped)
                    core=lane//3;seen=collections.Counter();targets=set()
                    for ordinal,event in enumerate(sorted(grouped['CombineIssue'])):
                        begin,end,_,block,expert,count,*_=event
                        assert block==expert and 0<=expert<24 and count==1
                        source_row=core+32*seen[expert];seen[expert]+=1
                        receiver,token,slot=buckets[rank][expert][source_row]
                        targets.add(receiver%8)
                        physical=slot*256+token if mode=='A' else token*6+slot
                        item=dict(position=position,mode=mode,bank=position%2,rank=rank,lane=lane,aiv=2*core+1,
                            ordinal=ordinal,expert=expert,source_row=source_row,receiver=receiver,
                            sender_node=profile['nodes'][rank//8],receiver_node=profile['nodes'][receiver//8],
                            sender_device=rank%8,receiver_device=receiver%8,token=token,slot=slot,
                            row=physical,row_byte_offset=physical*10240,category=category(rank,receiver),
                            issue_us=(end-begin)/1000,begin_cycle=begin,end_cycle=end)
                        frame['issues'][rank,lane,ordinal]=item;issue_csv.append(item)
                    assert targets=={core//4} and all(value==2 for value in seen.values()) and len(seen)==24
                    metrics['same_number_lane']=int(core//4==rank%8)
                    latest_push.append(max(row[1] for row in grouped['CombineIssue'])+offset)
                    latest_drain.append(grouped['PushOnlyDrain'][0][1]+offset)
                frame['lanes'][key]=metrics
                lane_csv.append(dict(position=position,mode=mode,bank=position%2,rank=rank,node=profile['nodes'][rank//8],
                    device=rank%8,lane=lane,kind='AIC' if lane%3==0 else 'AIV-even' if lane%3==1 else 'AIV-odd',
                    start_cycle=start,stop_cycle=stop,**metrics))
        assert len(refs)==1 and len(frame['issues'])==24576
        assert frame['event_counts']['CombineIssue']==24576 and frame['event_counts']['PushOnlyDrain']==512
        assert not any(frame['event_counts'][key] for key in ('SentinelProbe','ReduceTail','ReduceRouteLoad','ReduceRouteAccumulate'))
        frame['counts_by_category']=collections.Counter(item['category'] for item in frame['issues'].values())
        assert frame['counts_by_category']==dict(self=1536,same_device_remote_node=1536,
            different_device_same_node=10752,different_device_remote_node=10752)
        zero=min(all_starts)
        frame['timing']=dict(position=position,mode=mode,bank=position%2,
            kernel_max_us=round(max(row['kernel_us'] for row in frame['rank_bounds'].values()),4),
            global_push_end_us=round((max(latest_push)-zero)/1000,4),
            global_local_retirement_end_us=round((max(latest_drain)-zero)/1000,4),
            global_aic_wait_end_us=round((max(latest_aic_wait)-zero)/1000,4),
            global_last_lane_stop_us=round((max(latest_stop)-zero)/1000,4))
        frames.append(frame)
    fields=('receiver','expert','source_row','token','slot','category')
    keys=set(frames[0]['issues'])
    for frame in frames[1:]:
        assert set(frame['issues'])==keys
        assert all(tuple(frame['issues'][key][field] for field in fields)==tuple(frames[0]['issues'][key][field] for field in fields) for key in keys)
    odd=[key for key in frames[0]['lanes'] if key[1]%3==2]
    aic=[key for key in frames[0]['lanes'] if key[1]%3==0]
    even=[key for key in frames[0]['lanes'] if key[1]%3==1]
    same=[key for key in odd if frames[0]['lanes'][key]['same_number_lane']]
    assert len(odd)==512 and len(same)==64
    stage_fields=(*STAGES,'lane_total')
    global_stages=means(frames,odd,stage_fields)
    assert abs(sum(global_stages[key]['B_minus_A'] for key in STAGES)-global_stages['lane_total']['B_minus_A'])<.001
    rank_rows=[]
    for rank in range(16):
        subset=[key for key in odd if key[0]==rank]
        same_subset=[key for key in same if key[0]==rank];assert len(same_subset)==4
        rank_rows.append(dict(rank=rank,node=profile['nodes'][rank//8],device=rank%8,
            sender_mean_us=means(frames,subset,stage_fields),
            same_number_sender_mean_us=means(frames,same_subset,('issue_intervals','between_issues','push_only_drain','lane_total')),
            aic_mean_us=means(frames,[key for key in aic if key[0]==rank],('aic_exit_wait','aic_cleanup_tail','lane_total'))))
    destinations=[];category_rows=[]
    def issue_comparison(selected):
        a=[frames[position]['issues'][key]['issue_us'] for position in (0,3) for key in selected]
        b=[frames[position]['issues'][key]['issue_us'] for position in (1,2) for key in selected]
        paired=[frames[bpos]['issues'][key]['issue_us']-frames[apos]['issues'][key]['issue_us']
                for apos,bpos in ((0,2),(3,1)) for key in selected]
        equal=sum(frames[0]['issues'][key]['row']==frames[2]['issues'][key]['row'] for key in selected)
        return dict(rows_per_frame=len(selected),A=stats(a),B=stats(b),paired_B_minus_A=stats(paired),
                    identical_row_addresses_per_frame=equal)
    for name in CATEGORIES:
        selected=[key for key in sorted(keys) if frames[0]['issues'][key]['category']==name]
        category_rows.append(dict(category=name,**issue_comparison(selected)))
    for sender in range(16):
        for receiver in range(16):
            selected=[key for key in sorted(keys) if key[0]==sender and frames[0]['issues'][key]['receiver']==receiver]
            assert len(selected)==96
            row=dict(sender=sender,receiver=receiver,sender_node=profile['nodes'][sender//8],
                receiver_node=profile['nodes'][receiver//8],sender_device=sender%8,receiver_device=receiver%8,
                category=category(sender,receiver),**issue_comparison(selected))
            deltas={}
            for mode,position in (('A',0),('B',2)):
                counts=collections.Counter()
                for lane in sorted({key[1] for key in selected}):
                    items=[frames[position]['issues'][key] for key in selected if key[1]==lane]
                    counts.update(right['row']-left['row'] for left,right in zip(items,items[1:]))
                deltas[mode]=dict(counts)
            row['same_lane_next_row_deltas']=deltas
            destinations.append(row)
    def compact_link(row):
        return dict(sender=row['sender'],receiver=row['receiver'],device=row['sender_device'],rows_per_frame=row['rows_per_frame'],
            A_mean_us=row['A']['mean'],B_mean_us=row['B']['mean'],delta_mean_us=row['paired_B_minus_A']['mean'],
            delta_p50_us=row['paired_B_minus_A']['p50'],delta_p95_us=row['paired_B_minus_A']['p95'],
            identical_row_addresses_per_frame=row['identical_row_addresses_per_frame'],
            same_lane_next_row_deltas=row['same_lane_next_row_deltas'])
    result=dict(stage='POD3_ABBA_SAVED_STAGE_ANALYSIS_COMPLETE',new_npu_tests=0,nodes=profile['nodes'],
        native_revision=PIN,benchmark_sha256=profile['bench_sha256'],captures_per_position=1,
        frame_timing=[frame['timing'] for frame in frames],sender_stage_mean_us=global_stages,
        same_number_sender_stage_mean_us=means(frames,same,stage_fields),
        different_number_sender_stage_mean_us=means(frames,[key for key in odd if key not in same],stage_fields),
        aic_stage_mean_us=means(frames,aic,('aic_before_wait','aic_exit_wait','aic_cleanup_tail','lane_total')),
        even_aiv_stage_mean_us=means(frames,even,('even_before_exit_drain','even_exit_drain','even_after_exit_drain','lane_total')),
        ranks=rank_rows,issue_categories=category_rows,
        same_number_cross_node_links=[compact_link(row) for row in destinations if row['category']=='same_device_remote_node'],
        self_links=[compact_link(row) for row in destinations if row['category']=='self'],
        performance_per_rank=[dict(rank=row['rank'],node=profile['nodes'][row['rank']//8],device=row['rank']%8,
            A_p50_us=round(row['A']['p50'],4),B_p50_us=round(row['B']['p50'],4),
            delta_p50_us=round(row['B']['p50']-row['A']['p50'],4)) for row in performance['per_rank']],
        interpretation=dict(code='A/B use one identical binary in each phase; only metadata target row changes',
            same_number='Same local device across nodes: rank r to rank r xor 8; self is reported separately',
            stages='Means per sending AIV; mutually exclusive intervals sum to its lane lifetime, not global wall time',
            issue='CombineIssue includes source load, buffer synchronization and write submission; not isolated DMA/link service time',
            dependency='An issue can wait for prior queued writes; the destination-associated interval is not causally isolated',
            profiling='One ABBA block; 2 frames per mode; ranks and lanes are not independent repeated experiments',
            arrival='PushOnlyDrain ends local MTE3 retirement, not a receiver payload arrival probe'))
    output=ROOT/'analysis';output.mkdir(exist_ok=True)
    (output/'push-stages-summary.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    # Different lane roles have different columns; save all columns in a stable union.
    columns=list(dict.fromkeys(key for row in lane_csv for key in row))
    write_csv(output/'per-lane-stages.csv',[{key:row.get(key,'') for key in columns} for row in lane_csv])
    write_csv(output/'per-issue-destinations.csv',issue_csv)
    flat=[]
    for row in destinations:
        flat.append(dict(sender=row['sender'],receiver=row['receiver'],category=row['category'],rows_per_frame=row['rows_per_frame'],
            A_mean_us=row['A']['mean'],B_mean_us=row['B']['mean'],delta_mean_us=row['paired_B_minus_A']['mean'],
            delta_p50_us=row['paired_B_minus_A']['p50'],delta_p95_us=row['paired_B_minus_A']['p95'],
            identical_row_addresses_per_frame=row['identical_row_addresses_per_frame']))
    write_csv(output/'per-peer-issues.csv',flat)
    result['output']=str(output)
    encoded=json.dumps(result,separators=(',',':'),allow_nan=False)
    assert len(encoded.encode('utf-8'))<55000,'ANALYSIS_OUTPUT_TOO_LARGE'
    print(encoded,flush=True)
    return 0


if __name__=='__main__':
    try:raise SystemExit(main())
    except Exception as error:
        print('POD3_STAGE_ANALYSIS_ERROR '+json.dumps(dict(error=type(error).__name__,detail=str(error)[:300])),file=sys.stderr)
        raise SystemExit(1)
