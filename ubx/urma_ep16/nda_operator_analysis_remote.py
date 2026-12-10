"""Summarize retained operator SQ/CQ/source records; never launch or change a kernel."""
import collections
import json
from pathlib import Path
import struct
import sys


def pattern(rank,round_index,token,byte):
    value=((0x9e3779b9*(rank+1))^(0x85ebca6b*(round_index+1))^(0xc2b2ae35*(token+1))^(byte*0x27d4eb2d))&0xffffffff
    value^=value>>15;value=(value*0x85ebca6b)&0xffffffff;value^=value>>13
    return value&255


def main():
    root=Path(sys.argv[1]);revision=sys.argv[2];attempt=int(sys.argv[3])
    assert (root/'build-revision').read_text().strip()==revision
    assert (root/'build-sq-diagnostics').read_text().strip()=='ON'
    case=root/f'bs512-full-nda32p5-urma-{attempt}'
    rows=[];examples=[];missing=[]
    for rank in range(16):
        path=case/f'rank{rank}'
        if not (path/'nda-sq-first2.bin').is_file():missing.append(rank);continue
        meta=json.loads((path/'nda-sq-first2.json').read_text());blob=(path/'nda-sq-first2.bin').read_bytes()
        assert len(blob)==2*24*131072 and meta['rank']==rank
        for epoch in (1,2):
            for worker in range(24):
                begin=((epoch-1)*24+worker)*131072;record=memoryview(blob)[begin:begin+131072]
                h=struct.unpack_from('<16I',record)
                if h[0]!=0x53514331:continue
                assert h[1:3]==(epoch,worker) and h[3]<=512
                n=h[3];first=h[5]|h[6]<<32;producer=h[7]|h[8]<<32
                local_base,local_bytes,lkey,remote_base,remote_bytes,rkey=meta['views'][worker]
                counters=collections.Counter();tokens=[]
                for index in range(n):
                    sq=record[256+index*64:320+index*64];word=struct.unpack('>16I',sq)
                    source=word[12]<<32|word[13];destination=word[8]<<32|word[9]
                    expected_owner=0x40|(0x80 if (first+index)&h[11] else 0)
                    expected_control=expected_owner<<24|((0xa4 if index==n-1 else 0x24)<<16)|(((first+index)&3)<<12)|2
                    counters['bad_control']+=(word[0]!=expected_control or word[1]!=0x10000000 or word[4]!=(0x24000000 if index==n-1 else 0x04000000) or any(word[j] for j in (2,3,6,7)))
                    counters['bad_length']+=word[5]!=4064 or word[14]!=4064
                    counters['bad_key']+=word[10]!=rkey or word[11]!=(lkey&0xffffff00) or word[15]!=(lkey|0x80000000)
                    counters['bad_source_span']+=not (local_base<=source and source+4096<=local_base+local_bytes)
                    counters['bad_destination_span']+=not (remote_base<=destination and destination+4064<=remote_base+remote_bytes)
                    counters['bad_alignment']+=source%4096!=0 or destination%4096!=0
                    stage=local_base+meta['nda_stage_offset']+(worker//6)*meta['stage_tokens']*4096
                    counters['bad_stage_span']+=not (stage<=source and source+4096<=stage+meta['stage_tokens']*4096)
                    expected_prefix=remote_base+meta['recv_offset']+rank*512*8*4096
                    counters['bad_receiver_region']+=not (expected_prefix<=destination and destination+4064<=expected_prefix+512*8*4096)
                    sample=record[65536+index*128:65664+index*128];source_words=struct.unpack('<32I',sample)
                    valid,flags,observed_bytes=source_words[24:27];token=source_words[8];tokens.append(token)
                    counters['source_unreadable']+=valid!=1
                    counters['source_flags_bad']+=flags!=255
                    counters['source_token_bad']+=token>=512 or any(t!=token for t in source_words[8:16])
                    if valid and token<512:
                        counters['source_prefix_bad']+=bytes(sample[:32])!=bytes(pattern(rank,epoch-1,token,b) for b in range(32))
                cq0,cq1=struct.unpack_from('<II',record,64)
                pending=(cq0>>31)!=int((h[10] if h[10]==0 else h[10]-1)&h[12]!=0) or cq1>>27==31
                row=dict(rank=rank,epoch=epoch,worker=worker,count=n,status=h[4],first_sq=first,producer=producer,
                         completed=h[9],cq_consumer=h[10],state_error=h[13],syndrome=h[14],
                         cq_words=[cq0,cq1],cq_pending=pending,**dict(counters))
                rows.append(row)
                if (h[4] or any(counters.values())) and len(examples)<5:examples.append(row)
    counts=collections.Counter()
    for row in rows:
        for key,value in row.items():
            if key.startswith(('bad_','source_')) and isinstance(value,int):counts[key]+=value
    result=dict(collection_complete=not missing,revision=revision,records=len(rows),missing_ranks=missing,
                records_per_epoch=dict(collections.Counter(r['epoch'] for r in rows)),
                status_counts=dict(collections.Counter(r['status'] for r in rows)),
                wqe_count_range=[min((r['count'] for r in rows),default=0),max((r['count'] for r in rows),default=0)],
                counter_totals=dict(counts),cq_pending=sum(r['cq_pending'] for r in rows),examples=examples,
                observation='after original URMA/MEM phase and CQ wait; source observation is later than doorbell')
    (root/f'nda-operator-analysis-{attempt}.json').write_text(json.dumps(dict(result,records_detail=rows)))
    text=json.dumps(result,separators=(',',':'));assert len(text.encode())<6500;print(text)


if __name__=='__main__':main()
