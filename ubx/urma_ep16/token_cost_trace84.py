"""Measure last-round EP16 owner/relay probes from the saved aligned trace.

Read exact green-local trace/receipt pairs; reconstruct new intervals from raw
instant events so end-result fields and strict nesting remain available. Save
per-core evidence locally and export a bounded aggregate only.
"""
import argparse,collections,hashlib,json,os,re,shlex,shutil,statistics,subprocess
from pathlib import Path
from mem_tail_trace84 import BASE,load

LABELS=('owner_source','owner_progress','owner_publications','owner_kinds',
        'owner_move','owner_commit','owner_reclaim','relay_progress','relay_controls',
        'relay_expected','relay_flags','relay_forward','relay_targets','relay_publish',
        'worker_poll','abort_read','probe','owner_collect')
EXPECTED=((9633,5788),(9564,5823),(9592,5930),(9609,5852))
ROUTE='582f21bc0e6db1c1404cc838f865247484d1f7ab985f9c871add799000e5b13f'


def reconstruct(events):
    """Exclusive duration subtracts direct diagnostic children, never other probes."""
    stack=[];spans=[];retired=[]
    for sequence,event in enumerate(events):
        fields=event.get('args',{});code=fields['event'];now=event['ts']
        if code==1756:
            retired.append(dict(ts=now,wqes=fields['token']));continue
        if not 1720<=code<=1755:
            continue
        if code%2==0:
            stack.append(dict(label=LABELS[(code-1720)//2],begin=now,sequence=sequence,
                              code=code,args=fields,children=0.0))
        else:
            assert stack and stack[-1]['code']+1==code,('unbalanced cost probe',code)
            item=stack.pop();duration=now-item['begin']
            assert duration>=0 and duration+1e-6>=item['children']
            item.update(end=now,duration=duration,exclusive=max(0.0,duration-item.pop('children')),
                        end_args=fields,end_sequence=sequence)
            if stack:stack[-1]['children']+=duration
            spans.append(item)
    assert not stack,'unclosed cost probe'
    return spans,retired


def summarize(events,traffic):
    details,retired=reconstruct(events)
    by_label={label:[e for e in details if e['label']==label] for label in LABELS}
    assert len(by_label['probe'])==4
    owner=traffic['role']!='producer'
    assert bool(by_label['owner_progress'])==owner
    assert sum(e['wqes'] for e in retired)==traffic['urma_wqes']
    assert len(retired)==int(traffic['urma_wqes']!=0)
    raw_db=[(i,e) for i,e in enumerate(events) if e['args']['event']==1700]
    result=dict(traffic)
    result['stages']={label:dict(calls=len(selected),inclusive_us=sum(e['duration'] for e in selected),
                               exclusive_us=sum(e['exclusive'] for e in selected))
                      for label,selected in by_label.items()}
    kinds=by_label['owner_kinds'];moves=by_label['owner_move'];flags=by_label['relay_flags']
    result.update(probe_each_us=[e['duration'] for e in by_label['probe']],
        kinds_records=sum(e['args']['token'] for e in kinds),
        kinds_general_calls=sum(e['args']['route']==1 for e in kinds),
        moved_records=sum(e['args']['token']-1-e['args']['route'] for e in moves),
        flags_sampled=sum(e['args']['token'] for e in flags),
        flags_ready=sum(e['end_args']['token'] for e in flags),
        flags_empty_calls=sum(e['end_args']['token']==0 for e in flags),
        worker_no_db_calls=sum(not any(e['sequence']<i<e['end_sequence'] for i,_ in raw_db)
                               for e in by_label['worker_poll']),
        reclaim_empty_calls=len(by_label['owner_reclaim'])-len(retired),
        final_db_to_cq_observation_us=(retired[-1]['ts']-(next(e for e in reversed(events)
            if e['args']['event']==1701)['ts'])) if retired else None)
    result['intervals']=details
    return result


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    revision=args['revision'];digest=args['trace_sha256'];attempt=int(args.get('attempt',1))
    assert re.fullmatch('[a-f0-9]{40}',revision) and re.fullmatch('[a-f0-9]{64}',digest)
    folder=BASE/'server84'/revision[:7]
    path=folder/f'bs512-urma-nda32p5-attempt{attempt}.last.trace.json'
    receipt=json.loads((folder/f'bs512-urma-nda32p5-attempt{attempt}-receipt.json').read_text())
    assert receipt['passed'] and receipt['revision']==revision
    assert receipt['trace_sha256']==digest and receipt['route_sha256']==ROUTE
    data=path.read_bytes();assert hashlib.sha256(data).hexdigest()==digest
    traffic=load(path,digest,128);grouped=collections.defaultdict(list)
    for event in json.loads(data)['traceEvents']:
        if event.get('ph')=='i' and event.get('name','').startswith('event_'):
            assert event['name']=='event_'+str(event['args']['event'])
            grouped[event['pid'],event['tid']].append(event)
    assert len(grouped)==896
    rows=[]
    for item in traffic:
        rank,core=item['rank'],item['core'];events=grouped[rank,core]
        # The last sender round retains coarse planning, but omits chosen details.
        ids={e['args']['event'] for e in events}
        assert {60,61,1752,1753}<=ids
        assert not any(1230<=e<=1233 or 1560<=e<=1573 or 1622<=e<=1645 for e in ids)
        assert len(events)<=3584
        assert all(0<n<=32 for n in item['later'])
        result=summarize(events,item);result['event_count']=len(events);rows.append(result)
    for (rank,core),events in grouped.items():
        if core>=24:assert not any(1720<=e['args']['event']<=1756 for e in events)
    for group in range(4):
        for index,role in enumerate(('clos','fullmesh')):
            assert sum(r['urma_wqes']+r['mem_requests'] for r in rows
                       if r['core']//6==group and r['role']==role)==EXPECTED[group][index]
    (folder/'token-cost-per-core.json').write_text(json.dumps(rows,separators=(',',':')),encoding='utf-8')
    aggregates={}
    for role in ('clos','fullmesh','producer'):
        selected=[r for r in rows if r['role']==role]
        def mean(key):return round(statistics.mean(r[key] for r in selected),3)
        stages={label:[round(statistics.mean(r['stages'][label][k] for r in selected),3)
                       for k in ('calls','inclusive_us','exclusive_us')] for label in LABELS
                if any(r['stages'][label]['calls'] for r in selected)}
        result=dict(cores=len(selected),stage_means=stages,
                    counts={k:mean(k) for k in ('kinds_records','moved_records','flags_sampled',
                        'flags_ready','flags_empty_calls','worker_no_db_calls','reclaim_empty_calls')},
                    event_count_max=max(r['event_count'] for r in selected),
                    probe_median_us=round(statistics.median(v for r in selected for v in r['probe_each_us']),6))
        if role!='producer':
            result['final_db_to_cq_observation_mean_us']=round(statistics.mean(
                r['final_db_to_cq_observation_us'] for r in selected if r['final_db_to_cq_observation_us'] is not None),3)
        aggregates[role]=result
    output=dict(trace_verified=True,all_new_probes_balanced=True,sender_planning_detail_off_verified=True,
        all_request_totals_verified=True,cq_retirement_counts_verified=True,
        stage_columns=['calls_per_core','inclusive_us_per_core','exclusive_us_per_core'],
        timing='last round only; Scalar elapsed including existing synchronization; exclusive subtracts only new diagnostic children; probe cost not subtracted',
        roles=aggregates)
    # Round records stay on the server. Read compact timing/flag checks only.
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh=str(win) if win.exists() else shutil.which('ssh')
    command=shlex.join(['python3','-',json.dumps(dict(revision=revision,attempt=attempt))])
    remote=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o',
        'StrictHostKeyChecking=yes','root@90.90.93.84',command],
        input=Path(__file__).with_name('token_cost_rounds_remote.py').read_bytes(),
        capture_output=True,timeout=60)
    Path('token-cost-rounds.green.log').write_bytes(remote.stdout+remote.stderr)
    assert remote.returncode==0,'retained round check failed; evidence saved locally'
    output['round_timing']=json.loads(remote.stdout)
    text=json.dumps(output,separators=(',',':'));assert len(text.encode())<5700
    print(text)


if __name__=='__main__':main()
