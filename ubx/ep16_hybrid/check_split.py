"""Compare saved EP16 source-MEM counts and active QPs with a scalar split oracle."""
import argparse
import json
from pathlib import Path
import re

from run import ssh

REMOTE = r'''
import hashlib,json,struct,sys
from pathlib import Path
cases=json.loads(sys.argv[1])
results=[]
for revision,bs,percent,attempt in cases:
    percent_x2=int(2*percent)
    root=Path('/root/ubx-ep16-hybrid-'+revision[:12])
    case=root/f'bs{bs}-full-rdma{percent}-{attempt}'
    trace=case/'dispatch.last.trace.json'
    if not trace.is_file():
        results.append(dict(revision=revision,bs=bs,available=False))
        continue
    raw=(root/f'fixtures/ep16/bs{bs}/expert_ids.bin').read_bytes()
    routes=struct.unpack('<'+'I'*(16*bs*8),raw)
    events=json.loads(trace.read_bytes())['traceEvents']
    actual_mem={}
    actual_active=set()
    decisions={}
    actual_counts={}
    for event in events:
        if event['ph']!='i' or event['tid']>=24:continue
        key=(event['pid'],event['tid'])
        marker=event['args']['event']
        if marker==1553:actual_mem[key]=event['args']['token']
        if marker==109:actual_active.add(key)
        if marker==1640:
            decisions[(*key,event['args']['token'])]=(event['args']['route'],event['args']['fragment'])
        if marker==1633:actual_counts[key]=(event['args']['token'],event['args']['route'])
    assert len(actual_mem)==384
    expected_mem={}
    expected_active=set()
    selected_total=0
    expected_decisions={}
    expected_rdma={}
    expected_payloads={}
    def segment(n,parts,index):
        size,extra=divmod(n,parts)
        return index*size+min(index,extra),size+(index<extra)
    for rank in range(16):
        for group in range(4):
            first,count=segment(bs,4,group)
            candidates=0
            slot=0
            for offset in range(count):
                token=first+offset
                experts=routes[(rank*bs+token)*8:(rank*bs+token+1)*8]
                valid=[expert for expert in experts if expert<384]
                two=[expert for expert in valid if ((expert//24)^rank)&2 and expert//24//4!=rank//4]
                before=candidates
                candidates+=bool(two)
                selected=candidates*percent_x2//200>before*percent_x2//200
                selected_total+=selected
                slot+=selected
                for lane in range(6):
                    key=(rank,group*6+lane)
                    expected_decisions[(*key,token)]=(int(bool(two)),slot if selected else 0)
                    expected_mem.setdefault(key,0)
                    expected_rdma.setdefault(key,0)
                    own,n=segment(count,6,lane)
                    if own<=offset<own+n:
                        expected_mem[key]+=len(valid)-len(two)+(bool(two) and not selected)
                    peer=rank^((lane//2+1)*4+2+lane%2)
                    tasks=sum(expert//24==peer for expert in two) if selected else 0
                    expected_rdma[key]+=tasks
                    if tasks:expected_active.add(key)
            for lane in range(6):expected_payloads[(rank,group*6+lane)]=slot
    mismatches=[dict(rank=key[0],aiv=key[1],expected=expected_mem[key],actual=actual_mem[key])
                for key in expected_mem if expected_mem[key]!=actual_mem[key]]
    active_diff=sorted(expected_active^actual_active)
    decision_diff=[dict(rank=key[0],aiv=key[1],token=key[2],expected=expected_decisions[key],actual=value)
                   for key,value in decisions.items() if value!=expected_decisions[key]]
    decision_summary=dict(samples=len(decisions),mismatches=len(decision_diff),examples=decision_diff[:12])
    if decisions:
        decision_summary['rank0_group0']=[dict(token=t,candidate=decisions[(0,0,t)][0],
            slot=decisions[(0,0,t)][1]) for t in range(bs//4)]
    counter_diff=[dict(rank=key[0],aiv=key[1],expected=[expected_rdma[key],expected_payloads[key]],actual=value)
                  for key,value in actual_counts.items() if value!=(expected_rdma[key],expected_payloads[key])]
    counters=dict(samples=len(actual_counts),mismatches=len(counter_diff),examples=counter_diff[:8],
                  rdma_tasks_expected=sum(expected_rdma.values()),
                  rdma_tasks_actual=sum(value[0] for value in actual_counts.values()),
                  selected_tokens_expected=selected_total,
                  selected_tokens_actual=sum(value[1] for key,value in actual_counts.items() if key[1]%6==0))
    results.append(dict(revision=revision,bs=bs,percent=percent,available=True,
        route_sha256=hashlib.sha256(raw).hexdigest(),selected_tokens_expected=selected_total,
        source_mem_expected=sum(expected_mem.values()),source_mem_actual=sum(actual_mem.values()),
        source_mem_mismatch_count=len(mismatches),source_mem_examples=mismatches[:8],
        active_expected=len(expected_active),active_actual=len(actual_active),
        active_mismatch_count=len(active_diff),active_examples=active_diff[:8],decisions=decision_summary,
        counters=counters))
print(json.dumps(dict(results=results),separators=(',',':')))
'''


def main():
    cli=argparse.ArgumentParser()
    cli.add_argument('--args-file',type=Path,required=True)
    args=json.loads(cli.parse_args().args_file.read_text(encoding='utf-8'))
    cases=args['cases']
    assert 1<=len(cases)<=6
    for revision,bs,percent,attempt in cases:
        assert re.fullmatch('[a-f0-9]{40}',revision)
        assert bs in (32,64,128,256,512)
        assert type(percent) in (int,float) and 0<=percent<=50 and (2*float(percent)).is_integer()
        assert bs>64 or percent==0
        assert type(attempt) is int and 1<=attempt<=99
    result=ssh(['python3','-',json.dumps(cases,separators=(',',':'))],
               'split-oracle-check.log',timeout=90,data=REMOTE.encode())
    assert result.returncode==0
    print(json.dumps(json.loads(result.stdout),separators=(',',':')))


if __name__=='__main__':
    main()
