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

def output_probe(torch, actual, expected, args, rank):
    report=dict(rank=rank,output=metrics(torch,actual,expected))
    (Path(args.output)/('rank-'+str(rank))/'wave-output-diagnostic.json').write_text(json.dumps(report,allow_nan=False))
