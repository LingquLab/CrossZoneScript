"""Read saved EP16 traces and count named planning spans per rank and AIV."""
import argparse
import json
from pathlib import Path
import re

from run import ssh

REMOTE = r'''
from collections import Counter
import hashlib,json,sys
from pathlib import Path
revision=sys.argv[1]
results=[]
for bs,percent,attempt in json.loads(sys.argv[2]):
    path=Path('/root/ubx-ep16-hybrid-'+revision[:12])/f'bs{bs}-full-rdma{percent}-{attempt}'/'dispatch.last.trace.json'
    raw=path.read_bytes()
    events=json.loads(raw)['traceEvents']
    selected=[event for event in events if event['ph']=='X' and event['name'] in
              ('source_tasks_finish','source_tasks_mem_finish','source_tasks_batch_issue')]
    phases={}
    for name in sorted({event['name'] for event in selected}):
        rows=[event for event in selected if event['name']==name]
        counts=Counter((event['pid'],event['tid']) for event in rows)
        phases[name]=dict(spans=len(rows),cores=len(counts),min_per_core=min(counts.values()),
                         max_per_core=max(counts.values()),
                         duplicate_examples=[dict(rank=key[0],aiv=key[1],count=count)
                             for key,count in sorted(counts.items()) if count>1][:8])
    sample=[dict(name=event['name'],ts_us=round(event['ts'],3),dur_us=round(event['dur'],3),
                 event=event.get('args',{}).get('event'))
            for event in selected if event['pid']==0 and event['tid']==0]
    markers=Counter(event['args']['event'] for event in events if event['ph']=='i' and
                    event.get('args',{}).get('event') in (1626,1627))
    results.append(dict(bs=bs,percent=percent,attempt=attempt,trace_sha=hashlib.sha256(raw).hexdigest(),
                        phases=phases,raw_mem_markers=dict(markers),rank0_aiv0=sample))
print(json.dumps(dict(revision=revision,results=results),separators=(',',':')))
'''


def main():
    cli=argparse.ArgumentParser()
    cli.add_argument('--args-file',type=Path,required=True)
    args=json.loads(cli.parse_args().args_file.read_text(encoding='utf-8'))
    revision=args['revision']
    assert re.fullmatch('[a-f0-9]{40}',revision)
    cases=args['cases']
    assert 1<=len(cases)<=3
    for bs,percent,attempt in cases:
        assert bs in (128,256,512) and type(percent) is int and 0<=percent<=50
        assert type(attempt) is int and 1<=attempt<=99
    result=ssh(['python3','-',revision,json.dumps(cases,separators=(',',':'))],
               'trace-stage-counts.log',timeout=90,data=REMOTE.encode())
    assert result.returncode==0
    print(json.dumps(json.loads(result.stdout),separators=(',',':')))


if __name__=='__main__':
    main()
