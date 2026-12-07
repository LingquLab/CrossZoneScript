"""Original ST payload/scale oracle plus independent Group4 producer contract."""
import json,pathlib,struct
import qualification_st as st
original=st.verify_dispatch
checks=0
def verify(recv,handle,entries,args,world,m):
    global checks
    import torch
    original(recv,handle,entries,args,world,m)
    assert handle.ubx_dispatch_protocol=='group4_v1'
    assert handle.ubx_combine_meta_version==1 and handle.ubx_group4_sameplane==0
    assert getattr(handle,'_put_route_tag',None) is None
    rank=handle.rank
    candidates=[st.make_routes(world,args.num_tokens,8,384,args.seed+i,args.route) for i in range(args.correctness_repeats)]
    candidates=[r for r in candidates if st.expert_entries(r,384,world,rank)==entries]
    assert len(candidates)==1,'Cannot bind handle to a unique declared route'
    routes=candidates[0];total=sum(map(len,entries))
    meta=handle.ubx_row_meta[:total].cpu().tolist()
    actual=set();owners=[]
    for row,words in enumerate(meta):
        source,token,k,weight,expert,packed,zero0,zero1=words
        assert 0<=source<16 and 0<=token<32 and 0<=k<8
        assert routes[source][token][k]==expert and expert//24==rank
        assert weight==struct.unpack('<i',struct.pack('<f',(k+1)/32))[0]
        assert zero0==zero1==0
        slots=[s for s,e in enumerate(routes[source][token]) if e>=0 and e//96==rank//4]
        mask=sum(1<<s for s in slots)
        expected=mask
        if source//4!=rank//4 and len(slots)>1:
            first=min(slots);reducer=routes[source][token][first]//24
            expected|=(first<<8)|(reducer<<11)|(int(k==first)<<15)
            if k==first:owners.append(row)
        assert packed==expected,'Group4 row word mismatch'
        actual.add((source,token,k,expert))
    expected={(s,t,k,e) for s,rows in enumerate(routes) for t,route in enumerate(rows) for k,e in enumerate(route) if e>=0 and e//24==rank}
    assert actual==expected and len(meta)==len(expected)
    plan=handle.ubx_group4_source_plan.cpu().tolist()
    for token,route in enumerate(routes[rank]):
        valid=sum(1<<k for k,e in enumerate(route) if e>=0);expected=valid;partial=0
        for group in range(4):
            slots=[k for k,e in enumerate(route) if e>=0 and e//96==group]
            if group!=rank//4 and len(slots)>1:
                mask=sum(1<<k for k in slots);owner=1<<min(slots)
                expected=(expected&~mask)|owner;partial|=owner
        assert plan[token]==expected|(partial<<8),'Group4 source plan mismatch'
    weights=torch.arange(1,9,dtype=torch.float32)/32
    assert torch.equal(handle.ubx_direct_weights.cpu(),weights.repeat(32,1))
    if owners:assert torch.equal(handle.ubx_group4_owner_weights[owners].cpu(),weights.repeat(len(owners),1))
    checks+=1
    out=pathlib.Path(args.run_directory)/('group4-contract-rank-%03d.json'%rank)
    out.write_text(json.dumps({'rank':rank,'checks':checks,'rows':total,'owned_rows':len(owners),'protocol':'group4_v1','row_identity':True,'row_word5':True,'source_plan':True,'direct_weights':True,'owner_weights':True,'banks_reused':checks>=3}))
st.verify_dispatch=verify
if __name__=='__main__': st.main()
