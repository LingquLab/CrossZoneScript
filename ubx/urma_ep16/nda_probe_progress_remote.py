"""Classify delivered packets from saved probe data and pair them with sender CQ status."""
import collections
import json
from pathlib import Path
import struct
import sys


def pattern(rank,token,position):
    return (rank*17+token*29+position*7+(position>>8)*31)%251


def main():
    root=Path(sys.argv[1]);revision=sys.argv[2];attempt=int(sys.argv[3]);config=json.loads(sys.argv[4])
    assert (root/'build-revision').read_text().strip()==revision
    out=root/f'nda-length-probe-{attempt}'
    case_index=int(config.get('case_index',0));assert 0<=case_index<8
    matches=list(out.glob(f'case{case_index}-mode*-bytes*-count*-capture*'));assert len(matches)==1
    case=matches[0];rows=[json.loads((case/f'rank{r}/result.json').read_text()) for r in range(16)]
    mode,length,count=rows[0]['mode'],rows[0]['bytes'],rows[0]['count']
    assert mode==0 and count<=64
    prefix_hist=collections.Counter();delivered_hist=collections.Counter();status_hist=collections.Counter()
    counters=collections.Counter();examples=[]
    for rank in range(16):
        raw=(case/f'rank{rank}/device-evidence.bin').read_bytes();assert len(raw)==24*1024
        for q in rows[rank]['queues']:
            worker=q['worker'];peer=q['peer'];wait=q['wait']
            received=(case/f'rank{peer}/receiver-q{worker}.bin').read_bytes()
            assert len(received)==count*4096+128
            classes=[]
            for token in range(count):
                actual=received[64+token*4096:64+token*4096+length]
                expected=bytes(pattern(rank,token,i) for i in range(length))
                classes.append('good' if actual==expected else 'untouched' if actual==b'\xa5'*length else 'partial')
            delivered=classes.count('good');prefix=next((i for i,c in enumerate(classes) if c!='good'),count)
            holes=any(c=='good' for c in classes[prefix:]);partial=classes.count('partial')
            prefix_hist[str(prefix)]+=1;delivered_hist[str(delivered)]+=1
            status_hist[f'wait{wait}/'+('all_delivered' if delivered==count else 'incomplete')]+=1
            counters['delivered_packets']+=delivered;counters['untouched_packets']+=classes.count('untouched')
            counters['partial_packets']+=partial;counters['queues_with_holes']+=holes
            cq=struct.unpack_from('<II',raw,worker*1024+640)
            pending=(cq[0]>>31)!=0 or cq[1]>>27==31
            counters['cq_pending_in_later_snapshot']+=pending
            if (wait or delivered!=count) and len(examples)<8:
                examples.append(dict(sender=rank,worker=worker,receiver=peer,wait=wait,good=delivered,prefix=prefix,
                                     untouched=classes.count('untouched'),partial=partial,holes=holes,cq_words=list(cq)))
    result=dict(collection_complete=True,revision=revision,case=str(case),sender_wait_vs_delivery=dict(status_hist),
                delivered_count_histogram=dict(delivered_hist),delivered_prefix_histogram=dict(prefix_hist),
                totals=dict(counters),examples=examples,
                observation='receiver bytes retained after all senders ended their original wait; not a live NIC SQ consumer index')
    (out/f'case{case_index}-progress-analysis.json').write_text(json.dumps(result))
    output=json.dumps(result,separators=(',',':'));assert len(output.encode())<6000;print(output)


if __name__=='__main__':main()
