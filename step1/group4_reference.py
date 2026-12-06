"""Independent route-based group semantics and model-error metrics; no RowMeta reference."""
def golden(routes,weights,x,rank,bs,expert_fn):
 import torch
 acc=torch.zeros((bs,x.shape[-1]),dtype=torch.float32)
 for t in range(bs):
  groups=[[] for _ in range(4)]
  for k,e in enumerate(routes[rank][t]):
   if 0<=e<384:groups[e//96].append(k)
  partials={};raw=[]
  for g,ks in enumerate(groups):
   if g!=rank//4 and len(ks)>=2:
    a=torch.zeros(x.shape[-1],dtype=torch.float32)
    for k in ks:
     weight=float(weights[rank,t,k] if weights.ndim==3 else weights[t,k])
     a+=expert_fn(x[t].float(),routes[rank][t][k]).float()*weight
    partials[g]=a.bfloat16().float()
   else:raw.extend(ks)
  for k in sorted(raw):
   weight=float(weights[rank,t,k] if weights.ndim==3 else weights[t,k])
   acc[t]+=expert_fn(x[t].float(),routes[rank][t][k]).float()*weight
  for g in sorted(partials):acc[t]+=partials[g]
 return acc.bfloat16()

def model_metrics(actual,reference):
 import torch
 a=actual.double();g=reference.double();d=(a-g).abs()
 assert bool(torch.isfinite(a).all()) and bool(torch.isfinite(g).all())
 def quantiles(v):
  if v.numel()==0:return None
  return [round(float(x),9) for x in torch.quantile(v.flatten(),torch.tensor([.5,.9,.99,1.],dtype=torch.float64)).tolist()]
 nonzero=g!=0;relative=d[nonzero]/g[nonzero].abs()
 an=a.norm(dim=-1);gn=g.norm(dim=-1);both=(an==0)&(gn==0);regular=(an*gn)>0
 cosine=torch.zeros_like(an);cosine[both]=1;cosine[regular]=(a[regular]*g[regular]).sum(-1)/(an[regular]*gn[regular])
 norm=float(g.norm());error=float((a-g).norm())
 return dict(model_accuracy_status='UNASSESSED',quantile_order=['p50','p90','p99','max'],abs_error=quantiles(d),relative_error_nonzero_reference=quantiles(relative),zero_reference_nonzero_output=int(((g==0)&(a!=0)).sum()),normalized_l2=(error/norm if norm else (0.0 if error==0 else None)),minimum_token_cosine=float(cosine.min()),mean_token_cosine=float(cosine.mean()),nan_inf=0)

def route_plan(routes,rank,bs):
 raw=partial=fm=0;hist=[0]*9
 for t in range(bs):
  groups=[[] for _ in range(4)]
  for k,e in enumerate(routes[rank][t]):
   if 0<=e<384:groups[e//96].append(k)
  for g,ks in enumerate(groups):
   if g==rank//4:continue
   hist[len(ks)]+=1;raw+=len(ks)
   if len(ks)>=2:
    partial+=1;reducer=routes[rank][t][ks[0]]//24
    fm+=sum(routes[rank][t][k]//24!=reducer for k in ks)
   else:partial+=len(ks)
 return dict(byte_counts_are='route_prediction_not_transport_counters',raw_cross_group_packets=raw,group4_cross_group_packets=partial,group4_fm_packets=fm,wire_bytes=7680,remote_group_m_histogram=hist)
