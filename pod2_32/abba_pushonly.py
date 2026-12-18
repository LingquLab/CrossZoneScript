"""Prepare and measure ABBA first; profile only after performance is exported."""
import argparse
import collections
import json
from pathlib import Path, PurePosixPath
import shlex
import sys

import collect
import native_trace
import rank_bins
import tilexr1216_ep16 as driver
from abba_pushonly_common import PIN, PRODUCT_HEAD, SNAPSHOT, SUBDIR, distribution, summarize

OUTPUT = Path('D:/1-code/261209_mega/profiling/1217_pushonly_abba_ep16')
REMOTE = PurePosixPath('/home/cyj/combine32-compare') / SUBDIR
PINS = {'tokenmajor': PIN}
TARGETS = {'tokenmajor': SNAPSHOT}
EXTRA = ('pushonly_patch1217.py','pushonly-expected1217.json','node_pushonly1217.py',
         'pushonly_perf1217_controller.py','abba_pushonly_common.py','abba_pushonly_bench.py',
         'abba_pushonly_run_case.sh','node_abba_pushonly.py','abba_pushonly_controller.py')


def progress(phase):
    report = str(REMOTE.parent / 'reports' / phase)
    program = 'import json,pathlib\np=pathlib.Path(' + repr(report) + ')\n'
    program += 'def read(name,default):\n f=p/name\n return json.loads(f.read_text()) if f.is_file() else default\n'
    program += "s=read('controller-state.json',{});pid=s.get('pid');proc=pathlib.Path('/proc')/str(pid)/'cmdline'\n"
    program += "running=isinstance(pid,int) and proc.is_file() and any(name in proc.read_bytes() for name in (b'abba_pushonly_controller.py',b'abba_pushonly_controller_retry02.py',b'abba_pushonly_controller_parallel03.py',b'abba_profile_idle_wait1217.py',b'abba_profile_recovered_controller.py'))\n"
    program += "idle=read('idle.json',{})\n"
    program += "counts=[dict(node=row['node'],exit_code=row['exit_code'],occupancy_counts={key:list(row.get('occupancy',{}).values()).count(key) for key in ('idle','busy','unknown')}) for row in idle.get('nodes',[])]\n"
    program += "print(json.dumps(dict(completed=read('progress.json',[]),nodes=read('nodes.json',None),controller_state=s,controller_running=running,last_idle_check={k:idle[k] for k in ('checked_at','ready','candidate_nodes') if k in idle},saved_occupancy=counts)))\n"
    code, rows = driver.relay('python3 -c ' + shlex.quote(program),timeout=60,label=phase+'-state')
    assert code == 0 and len(rows) == 1
    (OUTPUT/(phase+'-progress.json')).write_text(json.dumps(rows[0],indent=2),encoding='utf-8')
    return rows[0]


def profile_frame(ranks, raw, position, names):
    counts, senders, origins, offsets = collections.Counter(), [], {}, {}
    destination = OUTPUT/f'abba{position:02d}_{"ABBA"[position]}_bank{position%2}'
    destination.mkdir(exist_ok=True)
    for rank,(path,records) in sorted(ranks.items()):
        record = next(row for row in records if row['profiled'] and row['position']==position)
        source = path.parent/record['trace_file']
        meta = json.loads(source.with_suffix('.json').read_text())
        assert meta['complete'] and meta['dropped']==0 and meta['clock_alignment']==record['alignment']
        binary,info = native_trace.binary(source,meta)
        rank_bins.ROOT=raw
        rank_bins.convert_rank(binary,info,names,rank,destination/f'rank{rank:02d}.bin',destination/f'rank{rank:02d}.json')
        lanes = list(native_trace.lanes(binary,info))
        origins[rank] = min(begin for _,begin,end,_ in lanes if end>begin)
        offsets[rank] = record['alignment']['offset_cycles']
        for lane,_,_,events in lanes:
            grouped=collections.defaultdict(list)
            for event in events:
                name=names[str(event[2])]
                counts[name]+=1
                grouped[name].append(event)
            if lane%3 != 2:
                assert not grouped['CombineIssue'] and not grouped['PushOnlyDrain']
                continue
            issues=sorted(grouped['CombineIssue'])
            drains=grouped['PushOnlyDrain']
            assert len(issues)==48 and len(drains)==1 and drains[0][0]>=issues[-1][1]
            senders.append(dict(rank=rank,push_end=issues[-1][1],retire_end=drains[0][1],
                span_us=(issues[-1][1]-issues[0][0])/1000,
                active_us=sum(row[1]-row[0] for row in issues)/1000))
    assert len(senders)==512 and counts['CombineIssue']==24576 and counts['PushOnlyDrain']==512
    assert not any(counts[name] for name in ('SentinelProbe','ReduceTail','ReduceOverlap','ReduceRouteLoad','ReduceRouteAccumulate'))
    origin=min(origins[rank]+offsets[rank] for rank in origins)
    assert len(list(destination.glob('rank*.bin')))==len(list(destination.glob('rank*.json')))==16
    return dict(position=position,mode='ABBA'[position],bank=position%2,ranks=16,sender_lanes=512,
        routed_rows=24576,routed_bytes=251658240,event_counts=dict(counts),folder=str(destination),
        global_push_end_us=max((row['push_end']+offsets[row['rank']]-origin)/1000 for row in senders),
        global_retirement_end_us=max((row['retire_end']+offsets[row['rank']]-origin)/1000 for row in senders),
        sender_span_us=distribution(row['span_us'] for row in senders),
        sender_active_us=distribution(row['active_us'] for row in senders))


def export(saved,phase):
    assert len(saved['completed'])==1 and len(saved['nodes'])==2
    case=saved['completed'][0]
    assert case['phase']==phase and case['revision']==PIN and case['ranks']==16
    raw=next(OUTPUT/'raw'/f'{phase}-export{index:02d}' for index in range(1,100)
             if not (OUTPUT/'raw'/f'{phase}-export{index:02d}').exists())
    request=OUTPUT/(phase+'-collect-args.json')
    request.write_text(json.dumps(dict(export_id='abba1217-'+raw.name,cases=[case['case']],nodes=saved['nodes'],
        world_size=16,output_dir=str(raw),recipe_subdir=SUBDIR,source_variants=TARGETS,convert=False)))
    previous=sys.argv
    try:
        sys.argv=['collect.py','--args-file',str(request)]
        assert collect.main()==0
    finally:
        sys.argv=previous
    plan=json.loads((raw/'meta/benchmark-plan.json').read_text())
    assert plan['revisions']==PINS and plan['product_head']==PRODUCT_HEAD
    assert (plan['world_size'],plan['bs'],plan['hidden'],plan['topk'])==(16,256,5120,6)
    directory=raw/'cases'/case['case']
    ranks,_=native_trace.case_info(directory,world_size=16)
    records={rank:rows for rank,(_,rows) in ranks.items()}
    identities={rank:json.loads(path.with_name(f'rank{rank:02d}-abba-identity.json').read_text())
                for rank,(path,_) in ranks.items()}
    result=summarize(records,identities,phase)
    pattern=result['pattern']
    baseline,candidate=pattern[0],pattern[1]
    modes=list(result['modes'])
    result.update(stage=pattern+('_PERFORMANCE_COMPLETE' if phase=='perf' else '_PROFILING_COMPLETE'),
        native_revision=PIN,product_head=PRODUCT_HEAD,nodes=saved['nodes'],raw=str(raw),
        shape=dict(ep=16,bs=256,hidden=5120,intermediate=2304,experts=384,topk=6,shared=1,dtype='BF16',backend='mte'),
        bench_sha256=plan['generated']['abba_pushonly_bench.py'],
        warmup_payload_rank_checks=sum(row['payload_checked'] for rows in records.values() for row in rows if row['block']==0),
        binary_hashes_by_node={str(node): sorted({identities[rank]['binary_before']['sha256']
            for rank in range(8*index,8*index+8)}) for index,node in enumerate(saved['nodes'])})
    assert all(len(hashes)==1 for hashes in result['binary_hashes_by_node'].values()), 'NODE_BINARY_MISMATCH'
    result['per_rank']=[dict(rank=rank,**{mode:distribution(row['duration_us'] for row in records[rank]
        if row['measured'] and row['mode']==mode) for mode in modes}) for rank in range(16)]
    if phase=='profile':
        names=json.loads((raw/'meta/phase-names-tokenmajor.json').read_text())
        result['profiling']=[profile_frame(ranks,raw,position,names) for position in range(4)]
        result.update(bin_files=64,json_files=64,captures_per_position=1,profiling_payload_rank_checks=64)
    (OUTPUT/(phase+'-summary.json')).write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    combined={name:json.loads((OUTPUT/(name+'-summary.json')).read_text(encoding='utf-8'))
              for name in ('perf','profile') if (OUTPUT/(name+'-summary.json')).is_file()}
    (OUTPUT/'summary.json').write_text(json.dumps(combined,indent=2)+'\n',encoding='utf-8')
    lines=[f'Token-major push-only {pattern}; same process/workspace/native binary within each phase.','',
           f'Performance: 10 warmup blocks + 30 measured blocks; {len(pattern)} launches {"/".join(pattern)} and banks {"/".join(str(i%2) for i in range(len(pattern)))} per block.',
           f'A = slot-major target rows; {"/".join(modes[1:])} = token-major target rows. Payload is fixed. Every launch calibrates/aligned clocks.','']
    if 'perf' in combined:
        for mode,row in combined['perf']['modes'].items():
            lines.append(f"{mode}: P50 {row['p50']:.3f} us; P95 {row['p95']:.3f} us; {row['n']} samples")
        if 'pairwise' in combined['perf']:
            for name,pair in combined['perf']['pairwise'].items():
                delta=pair['delta_us']
                lines.append(f"Paired block {name}: P50 {delta['p50']:.3f} us; mean {delta['mean']:.3f} us")
        else:
            delta=combined['perf']['paired_delta_us']
            lines.append(f"Paired block {candidate}-{baseline}: P50 {delta['p50']:.3f} us; mean {delta['mean']:.3f} us")
    (OUTPUT/'REPORT.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    brief={key:value for key,value in result.items() if key not in ('round_max_us','blocks')}
    encoded=json.dumps(brief,separators=(',',':'))
    assert len(encoded.encode('utf-8'))<55000
    print(encoded,flush=True)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--args-file',type=Path)
    args=parser.parse_args()
    params=json.loads(args.args_file.read_text(encoding='utf-8')) if args.args_file else {}
    assert set(params)<={'phase','subject'}
    phase=params.get('phase','perf')
    assert phase in ('perf','profile','status')
    OUTPUT.mkdir(parents=True,exist_ok=True)
    driver.OUTPUT,driver.REMOTE,driver.PINS=OUTPUT,REMOTE,PINS
    if phase=='status':
        subject=params.get('subject','perf')
        assert subject in ('perf','profile')
        progress(subject)
        saved=OUTPUT/(subject+'-summary.json')
        if saved.is_file():
            result=json.loads(saved.read_text(encoding='utf-8'))
            print(json.dumps({key:value for key,value in result.items() if key not in ('round_max_us','blocks')}),flush=True)
        return 0
    setup=OUTPUT/'setup-receipt.json'
    if not setup.is_file():
        assert phase=='perf', 'PERFORMANCE_MUST_RUN_FIRST'
        driver.FILES=tuple(dict.fromkeys(driver.FILES+EXTRA))
        driver.NODE_SCRIPT='node_abba_pushonly.py'
        driver.setup()
    receipt=json.loads(setup.read_text(encoding='utf-8'))
    assert len(receipt['nodes'])==4 and all(row['exit_code']==0 for row in receipt['nodes'])
    if phase=='profile':
        performance=json.loads((OUTPUT/'perf-summary.json').read_text(encoding='utf-8'))
        assert performance['stage']=='ABBA_PERFORMANCE_COMPLETE' and performance['native_revision']==PIN
    code,_=driver.relay('python3 '+str(REMOTE/'abba_pushonly_controller.py')+' --phase '+phase,
                        timeout=3400,label=phase+'-run')
    saved=progress(phase)
    if code:
        print(json.dumps(dict(stage='ABBA_PHASE_INCOMPLETE',phase=phase,exit_code=code,
                              completed_cases=len(saved['completed']),nodes=saved['nodes'])),flush=True)
        return code
    export(saved,phase)
    return 0


if __name__=='__main__':
    try:
        raise SystemExit(main())
    except Exception as error:
        print('ABBA_DRIVER_ERROR '+type(error).__name__+': '+str(error)[:280],file=sys.stderr)
        raise SystemExit(1)
