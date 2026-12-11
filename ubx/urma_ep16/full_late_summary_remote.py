"""Summarize saved first-round NDA observations; never launch or repair anything."""
import json
from pathlib import Path
import sys


def main():
    root=Path(sys.argv[1]);revision=sys.argv[2];attempt=int(sys.argv[3]);case=root/f'bs512-full-nda32p5-urma-{attempt}'
    assert (root/'build-revision').read_text().strip()==revision
    rows=[];failures=[];errors=[]
    for rank in range(16):
        directory=case/f'rank{rank}'
        file=directory/'nda-late-first.json'
        assert file.is_file(),f'rank{rank} late observations missing'
        row=json.loads(file.read_text());assert row['rank']==rank and row['round']==0 and row['original_result_preserved']
        rows.append(row)
        for file in sorted(directory.glob('failure-round*.json')):
            fail=json.loads(file.read_text())
            failures.append({'rank':rank,'round':fail['round'],'output_matches':fail['output_matches'],
                             'nda_cq_timeouts':len(fail.get('nda_cq_timeouts',[])),
                             'hidden_bad_rows':fail.get('output_fields',{}).get('hidden_bad_rows')})
        log=directory/'worker.log'
        if log.exists():
            matches=[line.strip()[:220] for line in log.read_text(errors='replace').splitlines()
                     if any(word in line.lower() for word in ('mismatch','invalid','timeout','error'))]
            if matches and len(errors)<4:errors.append({'rank':rank,'last_errors':matches[-2:]})
    keys=('outgoing_wqes','initial_completed_queues','initial_pending_queues','initial_error_queues',
          'incoming_packets','initial_unwritten_packets')
    totals={key:sum(row[key] for row in rows) for key in keys}
    assert totals['outgoing_wqes']==totals['incoming_packets']
    assert all(len(row['observations'])==7 for row in rows)
    samples=[]
    for index in range(7):
        values=[row['observations'][index] for row in rows]
        assert len({v['requested_after_ms'] for v in values})==1
        sample={'requested_after_ms':values[0]['requested_after_ms'],
                'elapsed_ms_range':[min(v['elapsed_ms'] for v in values),max(v['elapsed_ms'] for v in values)]}
        for key in ('pending_next_cqe_ready','pending_next_cqe_error','receiver_full_packet_matches',
                    'receiver_body_excluding_resets_matches','initial_unwritten_full_packet_matches'):
            sample[key]=sum(v[key] for v in values)
        samples.append(sample)
    result={'collection_complete':True,'revision':revision,'ranks':16,'clock_aligned':True,
            'kernel_provenance':json.loads((root/'retained-kernel-provenance.json').read_text()),
            'totals':totals,'observations':samples,'original_failures':failures,'worker_error_examples':errors,
            'evidence':str(case),'observation_scope':'first warmup stream complete, before next round; next pending CQ entry only; reset exclusions are not full-packet checks'}
    text=json.dumps(result,separators=(',',':'));assert len(text.encode())<11000
    (case/'nda-late-summary.json').write_text(text)
    print(text)


if __name__=='__main__':main()
