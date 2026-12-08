"""Untimed real-tensor diagnostics for the isolated green correctness harness."""
import json
import math
from pathlib import Path

def metrics(torch, actual, expected):
    actual=actual.detach().cpu().float();expected=expected.detach().cpu().float()
    finite=torch.isfinite(actual)&torch.isfinite(expected)
    delta=(actual-expected).abs()
    return dict(shape=list(actual.shape),mismatched=int((actual!=expected).sum().item()),
                elements=actual.numel(),nonfinite=int((~finite).sum().item()),
                max_abs=float(delta[finite].max().item()) if finite.any() else None,
                actual_min=float(actual[finite].min().item()) if finite.any() else None,
                actual_max=float(actual[finite].max().item()) if finite.any() else None,
                first_actual=[v if math.isfinite(v) else None for v in actual.reshape(-1)[:8].tolist()],
                first_expected=[v if math.isfinite(v) else None for v in expected.reshape(-1)[:8].tolist()])

def dispatch_expert_probe(torch, recv, handle, expert, routes, reference, args, rank):
    rows=int(handle.expert_recv_counts.detach().cpu().sum().item())
    triples=handle.destination_index[:rows].detach().cpu().long()
    values=recv[0] if isinstance(recv,tuple) else recv
    source=triples[:,0];tokens=triples[:,1];slots=triples[:,2]
    expected=reference.payload(source,tokens,args.hidden,torch.bfloat16).to(torch.float8_e4m3fn).float()
    route=torch.tensor(routes,dtype=torch.int64)
    ids=route[source,tokens,slots]
    expected_expert=(expected*((ids%4+1).float()/4)[:,None]+((ids%3-1).float()/8)[:,None]).to(torch.bfloat16)
    report=dict(rank=rank,rows=rows,payload_dtype=str(values.dtype),
                payload=metrics(torch,values[:rows],expected),expert=metrics(torch,expert[:rows],expected_expert))
    (Path(args.output)/('rank-'+str(rank))/'dispatch-expert-diagnostic.json').write_text(json.dumps(report,allow_nan=False))
    if report['payload']['mismatched'] or report['expert']['mismatched']:
        raise AssertionError('Diagnostic payload/expert check failed before Wave Combine')

def registered_probe(torch, registered, expert, args, rank):
    report=dict(rank=rank,registered=metrics(torch,registered,expert))
    (Path(args.output)/('rank-'+str(rank))/'registered-expert-diagnostic.json').write_text(json.dumps(report,allow_nan=False))
    if report['registered']['mismatched']:
        raise AssertionError('Registered expert workspace copy differs from expert output')

def inbox_probe(torch, adapter, reference, handle, args, rank):
    """Read only this rank's own prepared Direct workspace after synchronization."""
    import ctypes
    import os
    import struct
    torch.npu.synchronize()
    plan=adapter.wave.plan
    config=struct.unpack('<24I',plan.config)
    assert config[1]==0 and config[2]==rank and config[5]==7168
    capacity=config[3];base=adapter.expert.data_ptr()-plan.required_bytes
    control=plan.required_bytes-2*(1<<20)
    lib=ctypes.CDLL(str(Path(os.environ['ASCEND_HOME_PATH'])/'lib64/libascendcl.so'))
    copy=lib.aclrtMemcpy
    copy.argtypes=[ctypes.c_void_p,ctypes.c_size_t,ctypes.c_void_p,ctypes.c_size_t,ctypes.c_int]
    copy.restype=ctypes.c_int
    def read(address,size):
        assert base<=address and address+size<=base+(8<<30)
        buf=ctypes.create_string_buffer(size)
        assert copy(buf,size,ctypes.c_void_p(address),size,2)==0
        return bytearray(buf.raw)
    epoch_bytes=read(base+control+(1<<20)+40*1024,56*128)
    epochs=[struct.unpack_from('<Q',epoch_bytes,core*128)[0] for core in range(56)]
    assert len(set(epochs))==1 and epochs[0]>0
    bank=(epochs[0]-1)&1
    indices=handle.original_topk_indices.detach().cpu().tolist()
    rows=[]
    for offset in range(0,len(plan.tasks),160):
        destination,count=struct.unpack_from('<QI',plan.tasks,offset+128)
        if destination not in [0,1]:continue
        payload=reference.payload([rank],[destination],3584,torch.bfloat16).to(torch.float8_e4m3fn).float()
        valid=[k for k,e in enumerate(indices[destination]) if e>=0]
        assert len(valid)==count
        for item,k in enumerate(valid):
            address,weight,local=struct.unpack_from('<QfI',plan.tasks,offset+16*item)
            source=adapter.expert.data_ptr()+address*7168 if local else base+address+bank*capacity*8*7168
            if not local:assert (1<<30)<=address and address+7168<=(1<<30)+capacity*8*7168
            actual=torch.frombuffer(read(source,7168),dtype=torch.bfloat16).reshape(1,3584)
            expert=indices[destination][k]
            expected=(payload*((expert%4+1)/4)+(expert%3-1)/8).to(torch.bfloat16)
            m=metrics(torch,actual,expected)
            rows.append(dict(token=destination,k=k,local=bool(local),weight=weight,**m))
    report=dict(rank=rank,epoch=epochs[0],bank=bank,allocated_jettys=adapter.wave._prepared.allocated_jettys,
                active_jettys=adapter.wave._prepared.active_jettys,inputs=rows)
    (Path(args.output)/('rank-'+str(rank))/'wave-inbox-diagnostic.json').write_text(json.dumps(report,allow_nan=False))
    if 'compute-trace' in str(args.output):
        raw=read(base+control+1536*1024,4736)
        destination,count=struct.unpack_from('<QI',raw,128)
        stages=[]
        def safe(values):return [v if math.isfinite(v) else None for v in values]
        for k in range(min(count,8)):
            at=256+k*512
            stages.append(dict(k=k,weight=struct.unpack_from('<f',raw,at+192)[0],
                input_bf16=safe(torch.frombuffer(raw[at:at+32],dtype=torch.bfloat16).float().tolist()[:8]),
                cast_fp32=safe(struct.unpack_from('<8f',raw,at+64)),
                sum_fp32=safe(struct.unpack_from('<8f',raw,at+128))))
        trace=dict(rank=rank,destination=destination,count=count,compute_stages=stages,
            final_bf16=safe(torch.frombuffer(raw[4608:4640],dtype=torch.bfloat16).float().tolist()[:8]))
        (Path(args.output)/('rank-'+str(rank))/'compute-trace-diagnostic.json').write_text(json.dumps(trace,allow_nan=False))

def output_probe(torch, actual, expected, args, rank, adapter=None, reference=None, handle=None):
    report=dict(rank=rank,output=metrics(torch,actual,expected))
    (Path(args.output)/('rank-'+str(rank))/'wave-output-diagnostic.json').write_text(json.dumps(report,allow_nan=False))
    if adapter is not None:inbox_probe(torch,adapter,reference,handle,args,rank)
