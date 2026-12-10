"""Verify source-only URMA and relay-only single-eight-slot MEM from retained traces.

Compare every Jetty's total requests with the prior instrumented mixed-hop run,
then check exact source/relay exit totals predicted with the unchanged fixture.
"""
import argparse,collections,hashlib,json,re,statistics
from pathlib import Path
from mem_tail_trace84 import BASE

ROUTE='582f21bc0e6db1c1404cc838f865247484d1f7ab985f9c871add799000e5b13f'
OLD=('af78e71',1,'2aa48c9f5d33952d0ff47a23aeed89e66d41ab28d7523e4c6395029fbb1451ca')
SOURCE=((7556,3699),(7473,3708),(7543,3808),(7624,3786))
RELAY=((2077,2089),(2091,2115),(2049,2122),(1985,2066))


def read(revision,attempt,digest,current):
    folder=BASE/'server84'/revision[:7]
    path=folder/f'bs512-urma-nda32p5-attempt{attempt}.last.trace.json'
    receipt=json.loads((folder/f'bs512-urma-nda32p5-attempt{attempt}-receipt.json').read_text())
    assert receipt['passed'] and receipt['revision'].startswith(revision)
    assert receipt['route_sha256']==ROUTE and receipt['trace_sha256']==digest
    data=path.read_bytes();assert hashlib.sha256(data).hexdigest()==digest
    groups=collections.defaultdict(list)
    for e in json.loads(data)['traceEvents']:
        if isinstance(e.get('pid'),int) and isinstance(e.get('tid'),int) and 0<=e['pid']<16 and 0<=e['tid']<24:
            groups[e['pid'],e['tid']].append(e)
    assert len(groups)==384
    rows=[]
    for (rank,core),events in sorted(groups.items()):
        def spans(name):return [e for e in events if e.get('ph')=='X' and e['name']==name]
        dispatch,=spans('Dispatch');origin=dispatch['ts']
        db=spans('urma_doorbell');mem=spans('urma_mem_issue' if current else 'urma_mem_tail_issue')
        ready=spans('urma_payload_ready');assert len(ready)==3
        urmas=sum(e['args']['token'] for e in db);mems=sum(e['args']['token'] for e in mem)
        assert urmas==sum(e['args']['token'] for e in spans('submit_window') if e['args']['token'])
        points=[e for e in events if e.get('ph')=='i' and e.get('args',{}).get('event')==1756]
        if current:
            assert all(0<e['args']['token']<=128 and e['args']['route']==0 for e in db)
            assert all(0<e['args']['token']<=8 and e['args']['route']==1 for e in mem)
            assert sum(e['args']['token'] for e in points)==urmas
            assert len(points)==int(bool(urmas))
            # Source/relay collection must no longer invoke type scans or stable tail moves.
            assert not any(e.get('ph')=='i' and 1726<=e.get('args',{}).get('event',0)<=1729 for e in events)
            assert all(e['ts']+e['dur']<=dispatch['ts']+dispatch['dur']+1e-6 for e in db+mem)
            # Hardware Host already rejects eventDropped and verifies all sixty outputs.
            assert len([e for e in events if e.get('ph')=='i' and e['name'].startswith('event_')])<=3584
        role='clos' if core%6<2 else 'fullmesh' if core%6<5 else 'producer'
        row=dict(rank=rank,core=core,role=role,urma=urmas,mem=mems,urma_batches=len(db),mem_chunks=len(mem),
            dispatch_us=dispatch['dur'],source_ready_end_us=max(e['ts']+e['dur'] for e in ready)-origin,
            first_db_us=db[0]['ts']+db[0]['dur']-origin if db else None,
            last_db_us=db[-1]['ts']+db[-1]['dur']-origin if db else None,
            mem_issue_us=sum(e['dur'] for e in mem),
            last_mem_issue_us=max((e['ts']+e['dur']-origin for e in mem),default=None),
            urma_batch_sizes=[e['args']['token'] for e in db],mem_chunk_sizes=[e['args']['token'] for e in mem])
        rows.append(row)
    return rows,receipt


def main():
    p=argparse.ArgumentParser();p.add_argument('--args-file',type=Path,required=True)
    args=json.loads(p.parse_args().args_file.read_text(encoding='utf-8'))
    revision=args['revision'];digest=args['trace_sha256'];attempt=int(args.get('attempt',1))
    assert re.fullmatch('[a-f0-9]{40}',revision) and re.fullmatch('[a-f0-9]{64}',digest)
    old,_=read(*OLD,False);rows,receipt=read(revision,attempt,digest,True)
    assert {(r['rank'],r['core']):r['urma']+r['mem'] for r in old}=={
        (r['rank'],r['core']):r['urma']+r['mem'] for r in rows}
    groups=[]
    for g in range(4):
        entry=dict(group=g)
        for i,role in enumerate(('clos','fullmesh')):
            selected=[r for r in rows if r['core']//6==g and r['role']==role]
            source=sum(r['urma'] for r in selected);relay=sum(r['mem'] for r in selected)
            assert source==SOURCE[g][i] and relay==RELAY[g][i]
            def mean(key):return round(statistics.mean(r[key] for r in selected if r[key] is not None),3)
            entry[role]=dict(source_urma=source,relay_mem=relay,urma_batches=sum(r['urma_batches'] for r in selected),
                mem_chunks=sum(r['mem_chunks'] for r in selected),last_db_us=mean('last_db_us'),
                last_mem_issue_us=mean('last_mem_issue_us'),mem_issue_active_us=mean('mem_issue_us'))
        groups.append(entry)
    folder=BASE/'server84'/revision[:7]
    (folder/'source-urma-relay-mem-verification.json').write_text(json.dumps(rows,separators=(',',':')),encoding='utf-8')
    selected=[r for r in rows if r['role']!='producer']
    result=dict(trace_verified=True,per_jetty_request_totals_unchanged=True,
        exact_source_urma_and_relay_mem_counts_verified=True,urma_max128_verified=True,mem_max8_verified=True,
        cq_retirement_counts_verified=True,no_tail_scan_or_move_verified=True,
        time_reference='each core Dispatch start; last saved round; DB/MEM issue do not mean transfer completion',
        source_urma=sum(r['urma'] for r in rows),relay_mem=sum(r['mem'] for r in rows),groups=groups,
        mem_chunk_hist=dict(sorted(collections.Counter(n for r in selected for n in r['mem_chunk_sizes']).items())),
        process1=[{k:r[k] for k in ('core','urma_batch_sizes','mem_chunk_sizes')} for r in rows
                  if r['rank']==1 and r['core'] in (6,7,12,13)])
    text=json.dumps(result,separators=(',',':'));assert len(text.encode())<4200
    print(text)


if __name__=='__main__':main()
