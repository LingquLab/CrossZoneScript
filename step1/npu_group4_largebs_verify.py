"""Independent group4 metadata and ordered BF16 partial Combine, seed1."""
import argparse,json,os,sys
from pathlib import Path
from reference import *

def group_members(experts,group):
 return [k for k,e in enumerate(experts) if 0<=e<384 and (e//24)//4==group]

def owner_key(source,experts,members):
 if os.environ.get('DEEPEP_UBX_EP16_GROUP4_FAST_SAMEPLANE','0')=='1':
  eligible=[k for k in members if ((experts[k]//24)^source)&2==0]
  if eligible:return eligible[0]
 return members[0]

def plan(source,token,experts):
 """Source plan depends only on source group and original valid expert occurrences."""
 expected=sum(1<<k for k,e in enumerate(experts) if 0<=e<384);partial=0
 for group in range(4):
  members=group_members(experts,group)
  if group!=source//4 and len(members)>=2:
   for k in members:expected&=~(1<<k)
   owner=owner_key(source,experts,members);expected|=1<<owner;partial|=1<<owner
 return expected|(partial<<8)

def rowword(source,local_rank,experts,k):
 members=group_members(experts,local_rank//4)
 common=sum(1<<j for j in members)
 if local_rank//4!=source//4 and len(members)>=2:
  owner=owner_key(source,experts,members);reducer=experts[owner]//24
  common|=(owner<<8)|(reducer<<11)|(int(k==owner)<<15)
 return common

def ordered_golden(routes,weights,x,rank,bs):
 """Group-specific k-order FP32 partials, each rounded once to BF16; k-order final."""
 import torch
 out=torch.zeros((bs,HIDDEN),dtype=torch.bfloat16);inputs=x.to(torch.float32)
 for t in range(bs):
  experts=routes[rank][t];word=plan(rank,t,experts)
  expected=word&255;partial_mask=(word>>8)&255
  contributions={k:expert_surrogate_row(inputs[t],e).to(torch.float32)*weights[rank,t,k]
                 for k,e in enumerate(experts) if 0<=e<384}
  partials={}
  for group in range(4):
   members=group_members(experts,group)
   if group==rank//4 or len(members)<2:continue
   acc=None
   for k in members:acc=contributions[k].clone() if acc is None else acc+contributions[k]
   partials[owner_key(rank,experts,members)]=acc.to(torch.bfloat16).to(torch.float32)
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
 print('[VERIFY_BOOT] rank='+str(rank)+' stage=entry',flush=True)
 import torch,deep_ep
 from deep_ep._store import StoreGroup
 torch.set_num_threads(1)
 print('[VERIFY_BOOT] rank='+str(rank)+' stage=imports',flush=True)
 os.environ.update(RANK=str(rank),WORLD_SIZE='16',MASTER_ADDR='127.0.0.1',MASTER_PORT=os.environ.get('EP16_VERIFY_MASTER_PORT','30801'),DEEPEP_SHMEM_ENDPOINT=os.environ.get('EP16_VERIFY_SHMEM_ENDPOINT','tcp://127.0.0.1:30802'),DEEPEP_LL_BACKEND='rdma',DEEPEP_UBX_EP16_COMBINE_META='1',DEEPEP_UBX_EP16_COMBINE_PATH='group4_fast',DEEPEP_UBX_EP16_COMBINE_MODE='v2')
 group=StoreGroup.from_env(timeout=120,standalone=True,namespace=os.environ.get('EP16_VERIFY_NAMESPACE','group4_fast_verify'));buf=None;results={}
 try:
  print('[VERIFY_BOOT] rank='+str(rank)+' stage=store_ready',flush=True)
  import torch_npu
  torch.npu.set_device(rank)
  print('[VERIFY_BOOT] rank='+str(rank)+' stage=device_ready',flush=True)
  group.barrier('device_ready')
  buf=deep_ep.ElasticBuffer(group=group,num_bytes=8<<30,num_max_tokens_per_rank=512,hidden=0,num_topk=0,explicitly_destroy=True,num_cpu_timeout_secs=120,use_1g_huge_pages=False)
  def check(name,bs,routes,cpu_sync=False):
   os.environ['DEEPEP_UBX_EP16_COMBINE_PATH']='group4_fast'
   weights=make_weights(bs,1,signed=True);x,sc=make_fp8_input(rank,bs)
   recv,_,_,h,ev=buf.dispatch((x.npu(),sc.npu()),topk_idx=torch.tensor(routes[rank],dtype=torch.int64,device=f'npu:{rank}'),topk_weights=weights[rank].contiguous().npu(),num_experts=384,num_max_tokens_per_rank=512,do_expand=True,do_cpu_sync=cpu_sync,do_handle_copy=True)
   ev.current_stream_wait();torch.npu.synchronize()
   exp,sp,pp=cpu_oracle_metadata(routes,weights,rank,bs)
   actual=[[v&0xffffffff for v in r] for r in h.ubx_row_meta[:len(exp)].cpu().tolist()]
   assert [tuple(r[:5]) for r in actual]==exp,(rank,name,'row identity')
   assert [v&0xffffffff for v in h.ubx_source_plan.cpu().tolist()]==sp
   assert h.ubx_pair_plan.cpu().tolist()==pp
   localplans=[plan(rank,t,routes[rank][t]) for t in range(bs)]
   assert [v&0xffffffff for v in h.ubx_group4_source_plan.cpu().tolist()]==localplans,(rank,name,'group4_fast source plan')
   # Read only owner rows; other owner-weight storage is intentionally uninitialized.
   owner_rows=[]
   for row,(s,t,k,wb,e) in enumerate(exp):
    word=rowword(s,rank,routes[s][t],k);is_owner=bool(word&(1<<15))
    assert actual[row][5:]==[word,0,0],(rank,name,'row plan',row)
    if is_owner:owner_rows.append(row)
   if owner_rows:
    gathered=h.ubx_group4_owner_weights[torch.tensor(owner_rows,dtype=torch.int64,device=f'npu:{rank}')].cpu()
    expected=torch.stack([weights[exp[i][0],exp[i][1]] for i in owner_rows])
    assert torch.equal(gathered.view(torch.int32),expected.view(torch.int32)),(rank,name,'owner weight snapshot')
   eo,rows=run_expert_gemm_from_entries(recv[0],routes,rank,bs)
   assert rows==len(exp)==int(h.send_counts[-1].item())
   out,_,ev=buf.combine(eo,h,topk_weights=None);ev.current_stream_wait();torch.npu.synchronize()
   golden=ordered_golden(routes,weights,x,rank,bs)
   assert torch.equal(out.cpu(),golden),(rank,name,'ordered BF16 group4_fast output')
   results[name]=dict(rows=rows,owners=len(owner_rows),exact=True,fp32_error=model_error(out.cpu(),fp32_golden(routes,weights,x,rank,bs)))
   if args.phase=='smoke':
    for i in range(3):
     payload=-eo if i==1 else eo
     reference=-golden if i==1 else golden
     again,_,event=buf.combine(payload,h,topk_weights=None);event.current_stream_wait();torch.npu.synchronize()
     assert torch.equal(again.cpu(),reference),(rank,name,'repeated bank',i)
     results[name+'_repeat'+str(i)]=dict(exact=True)
   return eo,h,golden
  prepared={}
  for bs in ((256,) if args.phase=='smoke' else (128,256,512)):prepared[bs]=check('normal'+str(bs),bs,make_balanced_routes(bs,1))
  if args.phase=='full':
   for m in range(9):
    routes=[[[((((s//4+1)&3)*4+(k%4))*24+k) if k<m else s*24+k for k in range(8)] for t in range(32)] for s in range(16)]
    check('remote_group_m'+str(m),32,routes)
   multiple=[[[((((s//4+1+k//2)&3)*4+(k%2))*24+k) if k<6 else s*24+k for k in range(8)] for t in range(32)] for s in range(16)]
   assert all(((plan(s,0,multiple[s][0])>>8)&255).bit_count()==3 for s in range(16))
   check('three_remote_partials',32,multiple)
   check('all_self',32,[[[s*24+k for k in range(8)] for t in range(32)] for s in range(16)])
   check('all_rank_zero',32,[[list(range(8)) for t in range(32)] for s in range(16)])
   check('all_invalid_nan_tail',32,make_all_invalid_routes(32))
   check('single_assignment',32,[[[s*24]+[-1]*7 for t in range(32)] for s in range(16)])
   check('cpu_sync_true',32,make_balanced_routes(32,1),cpu_sync=True)
   for bs in (256,512,128):check('bank_flip'+str(bs),bs,make_balanced_routes(bs,1))
  if args.phase=='full':
   check('large_empty512',512,make_all_invalid_routes(512))
   check('large_self512',512,[[[s*24+k for k in range(8)] for t in range(512)] for s in range(16)])
   check('large_rank_zero256',256,[[list(range(8)) for t in range(256)] for s in range(16)])
   check('all_invalid_exact_zero_rows',32,make_all_invalid_routes(32),cpu_sync=True)
   from deep_ep._runtime import runtime_of
   stream=runtime_of(buf).stream
   selected=[prepared[b] for b in (128,256,512)]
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
   eo,h,g=prepared[512];signed=[eo,-eo];graph=torch.npu.NPUGraph();kept=[]
   with torch.npu.graph(graph,stream=stream):
    for i in range(50):kept.append(buf.combine(signed[i&1],h,topk_weights=None))
   torch.npu.synchronize()
   with torch.npu.stream(stream):graph.replay()
   torch.npu.synchronize()
   for i,result in enumerate(kept):assert torch.equal(result[0].cpu(),-g if i&1 else g),'graph50 signed bank reuse'
   results['graph50_signed_bs512']=dict(exact=True)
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
