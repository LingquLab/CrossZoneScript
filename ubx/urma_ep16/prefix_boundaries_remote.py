"""Compare saved synthetic prefixes at input, relay, receiver and output boundaries; no NPU launch."""
import collections,hashlib,json,mmap,pathlib,struct,sys
root=pathlib.Path(sys.argv[1]);case=root/sys.argv[2];bs=512;tag=0x424e4431
route_bytes=(root/'fixtures/ep16/bs512/expert_ids.bin').read_bytes()
assert hashlib.sha256(route_bytes).hexdigest()=='582f21bc0e6db1c1404cc838f865247484d1f7ab985f9c871add799000e5b13f'
routes=struct.unpack('<65536I',route_bytes);metadata={};captures={};sources={};outputs={}
for rank in range(16):
    directory=case/f'rank{rank}';meta=json.loads((directory/'payload-boundaries-first2.json').read_bytes())
    assert (meta['rank'],meta['bs'],meta['epochs'],meta['exported_rounds'])==(rank,bs,2,2)
    assert (meta['prefix_bytes'],meta['record_bytes'],meta['prefix_record_bytes'])==(32,96,64)
    assert meta['receiver_records']==16*bs*8 and meta['records_per_epoch']==16*bs*8+4*bs
    assert meta['filename']=='payload-boundaries-first2.bin'
    file=(directory/meta['filename']).open('rb');data=mmap.mmap(file.fileno(),0,access=mmap.ACCESS_READ);file.close()
    assert len(data)==meta['bytes']==2*meta['records_per_epoch']*96
    metadata[rank]=meta;captures[rank]=data
    for round_id in range(2):
        sources[rank,round_id]=(directory/f'source-prefix-round{round_id}.bin').read_bytes()
        outputs[rank,round_id]=(directory/f'output-prefix-round{round_id}.bin').read_bytes()
        assert len(sources[rank,round_id])==bs*64
        assert len(outputs[rank,round_id])==meta['capacity_rows']*64

def record(rank,round_id,index,kind):
    offset=(round_id*metadata[rank]['records_per_epoch']+index)*96
    data=captures[rank][offset:offset+96];words=struct.unpack('<8I',data[64:96])
    if words[0]!=tag or words[1]!=round_id+1 or words[4]!=index:return None,None,None
    return data[:32],data[32:64],words[2]==kind

def source_prefix(rank,round_id,token,expected=True):
    offset=token*64+(32 if expected else 0)
    return sources[rank,round_id][offset:offset+32]

def first_diff(actual,expected):
    for index,(a,e) in enumerate(zip(actual,expected)):
        if a!=e:return [index,a,e]
    return None

# The retained route fixture and the operator use per-group deterministic NDA selection.
nda=set()
for source in range(16):
    for first in range(0,bs,128):
        count=0
        for token in range(first,first+128):
            peers=[routes[(source*bs+token)*8+k]//24 for k in range(8)]
            previous=count;count+=any(source//4!=peer//4 and ((source^peer)&2) for peer in peers)
            if count*65//200>previous*65//200:nda.add((source,token))

def path(dest,source,token):
    if dest==source:return 'source_local_mem',None,1
    if source//4==dest//4 or not((source^dest)&2):return 'source_urma_direct',None,1
    if (source,token) in nda:return 'nda',None,0
    if not token&1:return 'relay_mem_fullmesh_second',dest//4*4+source%4,1
    return 'relay_mem_clos_second',source^2,1

rows=collections.defaultdict(list)
for source in range(16):
    own=routes[source*bs*8:(source+1)*bs*8];hist=collections.Counter(own);prefix={}
    for dest in range(16):
        cursor=0
        for expert in range(dest*24,(dest+1)*24):prefix[expert]=cursor;cursor+=hist[expert]
    ordinal=collections.Counter()
    for position,expert in enumerate(own):
        token=position//8;dest=expert//24;slot=source*bs*8+prefix[expert]+ordinal[expert];ordinal[expert]+=1
        rows[dest].append((expert,source,token,slot))
for dest in range(16):
    rows[dest].sort();assert len(rows[dest])==metadata[dest]['expected_rows']

epochs=[];examples=[]
for round_id in range(2):
    counts=collections.Counter();bad_paths=collections.Counter();boundaries=collections.Counter();mirror_seen=set();matched_prefix={}
    for source in range(16):
        for token in range(bs):
            expected=source_prefix(source,round_id,token)
            counts['source_tokens_checked']+=1
            counts['source_registered_gm_bad']+=source_prefix(source,round_id,token,False)!=expected
            matched_prefix[expected]=(source,round_id,token)
    for dest in range(16):
        for row,(expert,source,token,slot) in enumerate(rows[dest]):
            expected=source_prefix(source,round_id,token);name,relay,kind=path(dest,source,token)
            receiver_ub,receiver_gm,format_ok=record(dest,round_id,slot,kind)
            output=outputs[dest,round_id][row*64:row*64+32]
            identity=struct.unpack('<3I',outputs[dest,round_id][row*64+32:row*64+44])
            counts['output_rows_checked']+=1
            counts['output_identity_bad']+=identity!=(expert,source,token)
            bad=output!=expected;counts['output_prefix_bad']+=bad
            relay_ub=relay_gm=None
            if relay is not None:
                index=metadata[relay]['receiver_records']+source//4*bs+token
                relay_ub,relay_gm,relay_kind=record(relay,round_id,index,2)
                key=(relay,source,token)
                if key not in mirror_seen:
                    mirror_seen.add(key);counts['mirror_tokens_checked']+=1
                    if relay_ub is None:counts['mirror_snapshot_missing']+=1
                    else:
                        counts['mirror_business_ub_bad']+=relay_ub!=expected
                        counts['mirror_later_fresh_gm_bad']+=relay_gm!=expected
                        counts['mirror_kind_bad']+=not relay_kind
            if receiver_ub is None:counts['receiver_snapshot_missing']+=1
            else:
                counts['receiver_business_ub_bad']+=receiver_ub!=expected
                counts['receiver_later_fresh_gm_bad']+=receiver_gm!=expected
                counts['receiver_format_bad']+=not format_ok
            if not bad:continue
            bad_paths[name]+=1
            if source_prefix(source,round_id,token,False)!=expected:boundary='registered_source_gm_bad'
            elif relay is not None and relay_ub is None:boundary='missing_relay_snapshot'
            elif relay_ub is not None and relay_ub!=expected:
                boundary='relay_business_ub_bad_later_gm_good' if relay_gm==expected else 'relay_prefix_bad_in_both_reads'
            elif receiver_ub is None:boundary='missing_receiver_snapshot'
            elif not format_ok:boundary='receiver_format_mismatch'
            elif receiver_ub!=expected:
                boundary='receiver_business_ub_bad_later_gm_good' if receiver_gm==expected else 'receiver_prefix_bad_after_good_upstream'
            else:boundary='output_bad_after_good_receiver_ub'
            boundaries[boundary]+=1
            if len(examples)<8 and (not boundary.startswith('missing_') or sum(e['boundary'].startswith('missing_') for e in examples)<2):
                example=dict(round=round_id,dest=dest,source=source,token=token,expert=expert,path=name,relay=relay,boundary=boundary,
                    output_first_diff=first_diff(output,expected),receiver_format_ok=format_ok,
                    relay_ub_ok=None if relay_ub is None else relay_ub==expected,
                    relay_later_gm_ok=None if relay_gm is None else relay_gm==expected,
                    receiver_ub_ok=None if receiver_ub is None else receiver_ub==expected,
                    receiver_later_gm_ok=None if receiver_gm is None else receiver_gm==expected)
                if output in matched_prefix:example['output_matches_other_token']=matched_prefix[output]
                examples.append(example)
    epochs.append(dict(round=round_id,counts=dict(counts),output_bad_paths=dict(bad_paths),first_observed_boundaries=dict(boundaries)))
summary=dict(epochs=epochs,examples=examples,timing_note='Only first two rounds and first 32 payload bytes; fresh GM rereads follow business loads; probes perturb timing. Later good GM does not establish arrival at the earlier load.')
(root/(sys.argv[2]+'-prefix-boundaries-analysis.json')).write_text(json.dumps(summary))
text=json.dumps(summary,separators=(',',':'));assert len(text.encode())<6500
print(text)
