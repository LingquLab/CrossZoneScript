"""Read retained operator round receipts only; do not launch or clean processes."""
import json,re,statistics,sys
from pathlib import Path


def read(revision,attempt,diagnostic):
    assert re.fullmatch('[a-f0-9]{40}',revision) and 1<=attempt<=99
    root=Path('/root/ubx-ep16-urma-'+revision[:12])
    assert (root/'build-revision').read_text().strip()==revision
    case=root/f'bs512-full-nda32p5-urma-{attempt}'
    summary=json.loads((case/'summary.json').read_bytes());assert summary['passed']
    rounds=[[] for _ in range(50)];event_counts=[]
    for rank in range(16):
        rows=[json.loads(v) for v in (case/f'rank{rank}/rounds.jsonl').read_text().splitlines()]
        assert len(rows)==60 and all(r['verified'] and r['rank']==rank for r in rows)
        frequency=json.loads((case/f'rank{rank}/clock.json').read_bytes())['frequency'];scale=1e6/frequency
        for i,row in enumerate(rows):
            assert row['round']==i and len(row['cores'])==56
            if diagnostic:
                assert row['urma_cost_detail_enabled']==(i==59)
                assert row['urma_sender_planning_detail_enabled']==(i!=59)
            if i>=10:
                begins,ends=zip(*row['cores']);rounds[i-10].append((max(ends)-min(begins))*scale)
        event_counts.extend(n for _,n in rows[-1]['event_ranges'][:24])
    assert all(len(r)==16 for r in rounds)
    flattened=[v for values in rounds for v in values]
    assert abs(statistics.mean(flattened)-summary['rank_mean_us'])<1e-6
    return dict(first49_rank_mean_us=round(statistics.mean(v for values in rounds[:-1] for v in values),6),
        first49_round_max_mean_us=round(statistics.mean(max(v) for v in rounds[:-1]),6),
        diagnostic_or_last_rank_mean_us=round(statistics.mean(rounds[-1]),6),
        diagnostic_or_last_round_max_us=round(max(rounds[-1]),6),
        sender_events_max=max(event_counts),sender_events_mean=round(statistics.mean(event_counts),3))


if __name__=='__main__':
    args=json.loads(sys.argv[1])
    result=dict(candidate=read(args['revision'],int(args.get('attempt',1)),True),
        baseline=read('dec10f05c6dc5738fc95db5738ca57054a227eac',2,False))
    print(json.dumps(result,separators=(',',':')))
