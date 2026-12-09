"""Check fixed-fixture mixed-hop traffic and compare saved .84 traces only.

Count URMA plus MEM requests per group/exit, retain per-core evidence locally,
and report doorbell times relative to each core's Dispatch start.
"""
import argparse,collections,hashlib,json,re,statistics
from pathlib import Path
from mem_tail_trace84 import BASE,load

ROUTE='582f21bc0e6db1c1404cc838f865247484d1f7ab985f9c871add799000e5b13f'
OLD=('7ed30e6',2,'69556f8f6c70b51d71ae6efd1acf273bfad81fc5390ba08bc83f25d7b6ff6913')
EXPECTED_OLD=((10346,4387),(10289,4396),(10292,4502),(10292,4474))
EXPECTED_NEW=((8926,7196),(8860,7240),(10292,4502),(10292,4474))


def analyze(revision,attempt,digest,expected,allow_source_drain=False,detail=False):
    folder=BASE/'server84'/revision[:7]
    path=folder/f'bs512-urma-nda32p5-attempt{attempt}.last.trace.json'
    receipt=json.loads((folder/f'bs512-urma-nda32p5-attempt{attempt}-receipt.json').read_text())
    assert receipt['passed'] and receipt['revision'].startswith(revision)
    assert receipt['trace_sha256']==digest and receipt['route_sha256']==ROUTE
    rows=load(path,digest,128)
    events=json.loads(path.read_bytes())['traceEvents']
    by_core=collections.defaultdict(list)
    for event in events:
        if event.get('ph')=='X' and isinstance(event.get('pid'),int) and isinstance(event.get('tid'),int):
            by_core[event['pid'],event['tid']].append(event)
    for row in rows:
        spans=by_core[row['rank'],row['core']]
        dispatch=[e for e in spans if e['name']=='Dispatch'];assert len(dispatch)==1
        origin=dispatch[0]['ts']
        row['dispatch_us']=dispatch[0]['dur']
        for name,key in [('send_completion_wait','nda_wait_begin_us'),('local_sync','sync_begin_us')]:
            selected=[e for e in spans if e['name']==name];assert len(selected)==1
            row[key]=selected[0]['ts']-origin
        later=row['later'];body=later[1:] if len(later)>1 and later[0]==1 else later
        if allow_source_drain:
            assert all(0<n<=32 for n in later)
        else:
            assert all(n==32 for n in body[:-1]) and (not body or body[-1] in (1,32))
        if detail:
            def named(name):return [e for e in spans if e['name']==name]
            ready=named('urma_payload_ready');assert len(ready)==3
            row['planning_us']=sum(e['dur'] for e in named('planning'))
            row['source_tasks_us']=sum(e['dur'] for e in named('source_tasks_finish'))
            row['source_ready_end_us']=max(e['ts']+e['dur'] for e in ready)-origin
            row['submit_active_us']=sum(e['dur'] for e in named('submit_window') if e.get('args',{}).get('token',0)>0)
    output=[]
    for group in range(4):
        selected=[r for r in rows if r['core']//6==group]
        entry={'group':group}
        for index,role in enumerate(('clos','fullmesh')):
            own=[r for r in selected if r['role']==role]
            total=sum(r['urma_wqes']+r['mem_requests'] for r in own)
            assert total==expected[group][index],(revision,group,role,total)
            def mean(key):return round(statistics.mean(r[key] for r in own if r[key] is not None),3)
            entry[role]=dict(requests=total,batches=sum(r['batches'] for r in own),
                source_wqes=sum(sum(r['source']) for r in own),first_db_us=mean('first_db_us'),
                last_db_us=mean('last_db_us'),nda_wait_begin_us=mean('nda_wait_begin_us'))
        if detail:
            entry['phase_means_us']={k:round(statistics.mean(r[k] for r in selected),3) for k in ('planning_us','source_tasks_us','source_ready_end_us','submit_active_us')}
            entry['later_partial_hist']=dict(sorted(collections.Counter(n for r in selected for n in r['later'] if n<32).items()))
        slow=max(selected,key=lambda r:r['sync_begin_us'])
        entry['latest_sync_begin']=[slow['rank'],slow['core'],slow['role'],round(slow['sync_begin_us'],3)]
        output.append(entry)
    return rows,dict(revision=revision,groups=output)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    revision=args['revision'];digest=args['trace_sha256'];attempt=int(args.get('attempt',2))
    assert re.fullmatch('[a-f0-9]{40}',revision) and re.fullmatch('[a-f0-9]{64}',digest)
    old_rows,old=analyze(*OLD,EXPECTED_OLD)
    new_rows,new=analyze(revision,attempt,digest,EXPECTED_NEW)
    saved=BASE/'server84'/revision[:7]/'clos-first-verification.json'
    saved.write_text(json.dumps(dict(previous=old_rows,current=new_rows),separators=(',',':')),encoding='utf-8')
    result=dict(trace_verified=True,group_exit_requests_verified=True,source_max128_verified=True,
        delegated32_verified=True,urma_before_mem_verified=True,
        time_reference='each core Dispatch start; last saved round only; doorbells and MEM spans are issue, not transfer completion',
        previous=old,current=new)
    text=json.dumps(result,separators=(',',':'));assert len(text.encode())<4200
    print(text)


if __name__=='__main__':
    main()
