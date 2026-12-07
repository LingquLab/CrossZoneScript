"""Independent pair2_strict metadata and ordered BF16 partial Combine, seed1."""
import argparse,json,os,sys
from pathlib import Path
from reference import *

def pair_plans(source,experts):
 pairs={}
 valid=[k for k,e in enumerate(experts) if 0<=e<384]
 for reducer in range(16):
  if reducer//4==source//4 or ((reducer^source)&2):continue
  local=[k for k in valid if experts[k]//24==reducer]
  fm=[k for k in valid if experts[k]//24==(reducer^2)]
  members=sorted(local+fm)
  pairs[reducer]=(members,fm,bool(fm and len(members)>=2))
 return pairs

def plan(source,token,experts):
 expected=sum(1<<k for k,e in enumerate(experts) if 0<=e<384);partial=0
 for members,fm,merge in pair_plans(source,experts).values():
  if merge:
   for k in members:expected&=~(1<<k)
   expected|=1<<members[0];partial|=1<<members[0]
 return expected|(partial<<8)

def pair_masks(source,experts):
 pairs=pair_plans(source,experts)
 return [sum(1<<k for k in members)|(sum(1<<k for k in fm)<<8) for members,fm,merge in pairs.values()]

def rowword(source,local_rank,experts,k):
 if source//4==local_rank//4:return 0
 reducer=local_rank if ((source^local_rank)&2)==0 else local_rank^2
 members,fm,merge=pair_plans(source,experts)[reducer]
 return sum(1<<j for j in members)|(sum(1<<j for j in fm)<<8)

def ordered_golden(routes,weights,x,rank,bs):
 import torch
 out=torch.zeros((bs,HIDDEN),dtype=torch.bfloat16);inputs=x.to(torch.float32)
 for t in range(bs):
  experts=routes[rank][t];word=plan(rank,t,experts)
  expected=word&255;partial_mask=(word>>8)&255
  contributions={k:expert_surrogate_row(inputs[t],e).to(torch.float32)*weights[rank,t,k] for k,e in enumerate(experts) if 0<=e<384}
  partials={}
  for members,fm,merge in pair_plans(rank,experts).values():
   if not merge:continue
   acc=None
   for k in members:acc=contributions[k].clone() if acc is None else acc+contributions[k]
   partials[members[0]]=acc.to(torch.bfloat16).to(torch.float32)
  acc=None
  for k in range(8):
   if not expected&(1<<k):continue
   value=partials[k] if partial_mask&(1<<k) else contributions[k]
   acc=value.clone() if acc is None else acc+value
  if acc is not None:out[t]=acc.to(torch.bfloat16)
 return out

def fp32_golden(routes,weights,x,rank,bs):
 """Full source-side FP32 accumulation, without final BF16 rounding."""
 import torch
 out=torch.zeros((bs,HIDDEN),dtype=torch.float32);inputs=x.to(torch.float32)
 for t in range(bs):
  acc=None
  for k,e in enumerate(routes[rank][t]):
   if not 0<=e<384:continue
   value=expert_surrogate_row(inputs[t],e).to(torch.float32)*weights[rank,t,k]
   acc=value.clone() if acc is None else acc+value
  if acc is not None:out[t]=acc
 return out

def model_error(actual,golden):
 import torch
 a=actual.to(torch.float64);g=golden.to(torch.float64);diff=(a-g).abs()
 nonzero=g!=0
 an=torch.linalg.vector_norm(a,dim=1);gn=torch.linalg.vector_norm(g,dim=1)
 both=(an>0)&(gn>0);cos=torch.ones_like(an)
 cos[(an==0)^(gn==0)]=0
 cos[both]=(a[both]*g[both]).sum(dim=1)/(an[both]*gn[both])
 dn=torch.linalg.vector_norm(a-g,dim=1);zero_mismatch=int(((gn==0)&(dn!=0)).sum().item())
 relative=float((diff[nonzero]/g[nonzero].abs()).max().item()) if nonzero.any() else 0.0
 norm=float((dn[gn>0]/gn[gn>0]).max().item()) if (gn>0).any() else 0.0
 return dict(max_abs=float(diff.max().item()),max_relative_nonzero=relative,min_cosine=float(cos.min().item()),max_normalized_l2=None if zero_mismatch else norm,zero_golden_nonzero_output=zero_mismatch)

def worker(rank,args):
 import torch,torch_npu,deep_ep
 from deep_ep._store import StoreGroup
 torch.npu.set_device(rank);torch.set_num_threads(1)
 os.environ.update(RANK=str(rank),WORLD_SIZE='16',MASTER_ADDR='127.0.0.1',MASTER_PORT='30801',DEEPEP_SHMEM_ENDPOINT='tcp://127.0.0.1:30802',DEEPEP_LL_BACKEND='rdma',DEEPEP_UBX_EP16_COMBINE_META='1',DEEPEP_UBX_EP16_COMBINE_PATH='pair2_strict',DEEPEP_UBX_EP16_COMBINE_MODE='v2')
 group=StoreGroup.from_env(timeout=120,standalone=True,namespace='pair2_strict_verify');buf=None;results={}
 try:
  buf=deep_ep.ElasticBuffer(group=group,num_bytes=8<<30,num_max_tokens_per_rank=128,hidden=0,num_topk=0,explicitly_destroy=True,num_cpu_timeout_secs=120,use_1g_huge_pages=False)
  def check(name,bs,routes,cpu_sync=False):
   os.environ['DEEPEP_UBX_EP16_COMBINE_PATH']='pair2_strict'
   weights=make_weights(bs,1,signed=True);x,sc=make_fp8_input(rank,bs)
   recv,_,_,h,ev=buf.dispatch((x.npu(),sc.npu()),topk_idx=torch.tensor(routes[rank],dtype=torch.int64,device=f'npu:{rank}'),topk_weights=weights[rank].contiguous().npu(),num_experts=384,num_max_tokens_per_rank=128,do_expand=True,do_cpu_sync=cpu_sync,do_handle_copy=True)
   ev.current_stream_wait();torch.npu.synchronize()
   exp,sp,pp=cpu_oracle_metadata(routes,weights,rank,bs)
   actual=[[v&0xffffffff for v in r] for r in h.ubx_row_meta[:len(exp)].cpu().tolist()]
   assert [tuple(r[:5]) for r in actual]==exp,(rank,name,'row identity')
   assert [v&0xffffffff for v in h.ubx_source_plan.cpu().tolist()]==sp
   assert h.ubx_pair_plan.cpu().tolist()==pp
   localplans=[plan(rank,t,routes[rank][t]) for t in range(bs)]
   assert [v&0xffffffff for v in h.ubx_pair2_source_plan.cpu().tolist()]==localplans,(rank,name,'pair2_strict source plan')
   assert h.ubx_pair2_masks.cpu().tolist()==[pair_masks(rank,routes[rank][t]) for t in range(bs)],(rank,name,'pair2 masks')
   for row,(s,t,k,wb,e) in enumerate(exp):
    assert actual[row][5:]==[rowword(s,rank,routes[s][t],k),0,0],(rank,name,'pair2 row',row)
   eo,rows=run_expert_gemm_from_entries(recv[0],routes,rank,bs)
   assert rows==len(exp)==int(h.send_counts[-1].item())
   out,_,ev=buf.combine(eo,h,topk_weights=None);ev.current_stream_wait();torch.npu.synchronize()
   golden=ordered_golden(routes,weights,x,rank,bs)
   assert torch.equal(out.cpu(),golden),(rank,name,'ordered BF16 pair2_strict output')
   results[name]=dict(rows=rows,owners=0,exact=True,fp32_error=model_error(out.cpu(),fp32_golden(routes,weights,x,rank,bs)))
   if args.phase=='smoke':
    for i in range(3):
     payload=-eo if i==1 else eo
     reference=-golden if i==1 else golden
     again,_,event=buf.combine(payload,h,topk_weights=None);event.current_stream_wait();torch.npu.synchronize()
     assert torch.equal(again.cpu(),reference),(rank,name,'repeated bank',i)
     results[name+'_repeat'+str(i)]=dict(exact=True)
   return eo,h,golden
  prepared={}
  for bs in ((32,) if args.phase=='smoke' else (32,64,128)):prepared[bs]=check('normal'+str(bs),bs,make_balanced_routes(bs,1))
  if args.phase=='full':
   for m in range(9):
    routes=[[[((((s//4+1)&3)*4+(k%4))*24+k) if k<m else s*24+k for k in range(8)] for t in range(32)] for s in range(16)]
    check('remote_group_m'+str(m),32,routes)
   for kind in ('forward','no_local_merge','local_and_fm','four_partials'):
    routes=[]
    for source in range(16):
     remote_group=(source//4+1)%4
     r=(remote_group*4)|(source&2)
     if kind=='forward':experts=[(r^2)*24]+[-1]*7
     elif kind=='no_local_merge':experts=[(r^2)*24+k for k in range(8)]
     elif kind=='local_and_fm':experts=[(r^(2 if k&1 else 0))*24+k for k in range(8)]
     else:
      egress=[d for d in range(16) if d//4!=source//4 and ((d^source)&2)==0][:4]
      experts=[(egress[k//2]^(2 if k&1 else 0))*24+k for k in range(8)]
     routes.append([list(experts) for _ in range(32)])
    check('pair2_'+kind,32,routes)
   check('all_self',32,[[[s*24+k for k in range(8)] for t in range(32)] for s in range(16)])
   check('all_rank_zero',32,[[list(range(8)) for t in range(32)] for s in range(16)])
   check('all_invalid_nan_tail',32,make_all_invalid_routes(32))
   check('single_assignment',32,[[[s*24]+[-1]*7 for t in range(32)] for s in range(16)])
   check('cpu_sync_true',32,make_balanced_routes(32,1),cpu_sync=True)
   for bs in (64,128,32):check('bank_flip'+str(bs),bs,make_balanced_routes(bs,1))
  if args.phase=='full':
   check('all_invalid_exact_zero_rows',32,make_all_invalid_routes(32),cpu_sync=True)
   from deep_ep._runtime import runtime_of
   stream=runtime_of(buf).stream
   selected=[prepared[b] for b in (32,64,128)]
   mixed=[(eo,h,g) for eo,h,g in selected]+[(-eo,h,-g) for eo,h,g in selected]
   graph=torch.npu.NPUGraph();kept=[]
   with torch.npu.graph(graph,stream=stream):
    for eo,h,g in mixed:kept.append(buf.combine(eo,h,topk_weights=None))
   torch.npu.synchronize()
   for _ in range(10):
    with torch.npu.stream(stream):graph.replay()
    torch.npu.synchronize()
    for result,(_,_,g) in zip(kept,mixed):assert torch.equal(result[0].cpu(),g),'mixed BS graph bank reuse'
   results['mixed_bs_signed_60_graph_rounds']=dict(exact=True)
   del graph,kept
   eo,h,g=prepared[32];signed=[eo,-eo];graph=torch.npu.NPUGraph();kept=[]
   with torch.npu.graph(graph,stream=stream):
    for i in range(50):kept.append(buf.combine(signed[i&1],h,topk_weights=None))
   torch.npu.synchronize()
   with torch.npu.stream(stream):graph.replay()
   torch.npu.synchronize()
   for i,result in enumerate(kept):assert torch.equal(result[0].cpu(),-g if i&1 else g),'graph50 signed bank reuse'
   results['graph50_signed_bs32']=dict(exact=True)
   del graph,kept
  gathered=group.all_gather(results,'results')
  if rank==0:Path(args.out).write_text(json.dumps(dict(status='EXACT_PASS',ranks=16,case_count=len(results),cases=list(results),all_ranks=gathered),indent=2))
  group.barrier('done')
 except Exception as e:
  import traceback
  Path(args.out).with_name('rank-'+str(rank)+'-error.json').write_text(json.dumps(dict(error=str(e),traceback=traceback.format_exc())))
  group.abort(e);raise
 finally:
  if buf is not None:
   try:buf.destroy()
   except Exception:pass
  try:group.close()
  except Exception:pass
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--out',required=True);p.add_argument('--phase',choices=['smoke','full'],default='smoke');args=p.parse_args()
 import torch.multiprocessing as mp
 mp.spawn(worker,args=(args,),nprocs=16,join=True)
