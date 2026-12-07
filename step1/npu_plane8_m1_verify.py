"""Independent row/plan/owner-weight oracle and exact Direct fallback, seed 1."""
import argparse,json,os,sys
from pathlib import Path
from reference import *

def plan(source,token,experts):
 valid=[k for k,e in enumerate(experts) if 0<=e<384]
 opp=[k for k in valid if ((experts[k]//24)^source)&2]
 owner=8;rank=None
 if len(opp)>=2:
  ranks=sorted({experts[k]//24 for k in opp});fast=[d for d in ranks if d//4!=source//4]
  ranks=fast or ranks;rank=ranks[token%len(ranks)]
  owner=next(k for k in opp if experts[k]//24==rank)
 expected=sum(1<<k for k in valid if k not in opp) | (1<<owner) if owner<8 else sum(1<<k for k in valid)
 common=sum(1<<k for k in opp)
 if owner<8:common|=(owner<<8)|(rank<<11)
 return expected|(owner<<8),common,owner

def worker(rank,args):
 import torch,torch_npu,deep_ep
 from deep_ep._store import StoreGroup
 torch.npu.set_device(rank);torch.set_num_threads(1)
 os.environ.update(RANK=str(rank),WORLD_SIZE='16',MASTER_ADDR='127.0.0.1',MASTER_PORT='30801',DEEPEP_SHMEM_ENDPOINT='tcp://127.0.0.1:30802',DEEPEP_LL_BACKEND='rdma',DEEPEP_UBX_EP16_COMBINE_META='1',DEEPEP_UBX_EP16_COMBINE_PATH='plane8',DEEPEP_UBX_EP16_COMBINE_MODE='v1')
 group=StoreGroup.from_env(timeout=120,standalone=True,namespace='plane8_m1');buf=None;results={}
 try:
  buf=deep_ep.ElasticBuffer(group=group,num_bytes=8<<30,num_max_tokens_per_rank=128,hidden=0,num_topk=0,explicitly_destroy=True,num_cpu_timeout_secs=120,use_1g_huge_pages=False)
  def check(name,bs,routes,cpu_sync=False):
   os.environ['DEEPEP_UBX_EP16_COMBINE_PATH']='plane8'
   weights=make_weights(bs,1,signed=True);x,sc=make_fp8_input(rank,bs)
   recv,_,_,h,ev=buf.dispatch((x.npu(),sc.npu()),topk_idx=torch.tensor(routes[rank],dtype=torch.int64,device=f'npu:{rank}'),topk_weights=weights[rank].contiguous().npu(),num_experts=384,num_max_tokens_per_rank=128,do_expand=True,do_cpu_sync=cpu_sync,do_handle_copy=True)
   ev.current_stream_wait();torch.npu.synchronize()
   exp,sp,pp=cpu_oracle_metadata(routes,weights,rank,bs)
   actual=[[v&0xffffffff for v in r] for r in h.ubx_row_meta[:len(exp)].cpu().tolist()]
   assert [tuple(r[:5]) for r in actual]==exp,(rank,name,'row identity')
   assert [v&0xffffffff for v in h.ubx_source_plan.cpu().tolist()]==sp
   assert h.ubx_pair_plan.cpu().tolist()==pp
   localplans=[plan(rank,t,routes[rank][t])[0] for t in range(bs)]
   assert [v&0xffffffff for v in h.ubx_plane8_source_plan.cpu().tolist()]==localplans,(rank,name,'plane8 source plan')
   # Read only owner rows; other owner-weight storage is intentionally uninitialized.
   owner_rows=[]
   for row,(s,t,k,wb,e) in enumerate(exp):
    _,common,owner=plan(s,t,routes[s][t]);is_owner=owner<8 and k==owner
    assert actual[row][5:]==[common|(int(is_owner)<<15),0,0],(rank,name,'row plan',row)
    if is_owner:owner_rows.append(row)
   if owner_rows:
    gathered=h.ubx_owner_weights[torch.tensor(owner_rows,dtype=torch.int64,device=f'npu:{rank}')].cpu()
    expected=torch.stack([weights[exp[i][0],exp[i][1]] for i in owner_rows])
    assert torch.equal(gathered.view(torch.int32),expected.view(torch.int32)),(rank,name,'owner weight snapshot')
   eo,rows=run_expert_gemm_from_entries(recv[0],routes,rank,bs)
   assert rows==len(exp)==int(h.send_counts[-1].item())
   # A separate existing Direct path validates payloads and the preserved Pair plan.
   os.environ['DEEPEP_UBX_EP16_COMBINE_PATH']='direct'
   out,_,ev=buf.combine(eo,h,topk_weights=None);ev.current_stream_wait();torch.npu.synchronize()
   golden=cpu_golden_combine(routes,weights,x,rank,bs)
   assert torch.equal(out.cpu(),golden),(rank,name,'Direct fallback')
   results[name]=dict(rows=rows,owners=len(owner_rows),exact=True)
  for bs in (32,64,128):check('normal'+str(bs),bs,make_balanced_routes(bs,1))
  for m in range(9):
   deltas=[2,3,6,7,10,11,14,15]
   routes=[[[((s^deltas[k])*24+k) if k<m else s*24+k for k in range(8)] for t in range(32)] for s in range(16)]
   check('opposite_m'+str(m),32,routes)
  slow=[[[((s^2)*24 if k==0 else (s^3)*24+1) if k<2 else s*24+k for k in range(8)] for t in range(32)] for s in range(16)]
  check('slow_exit_fallback',32,slow)
  check('all_self',32,[[[s*24+k for k in range(8)] for t in range(32)] for s in range(16)])
  check('all_rank_zero',32,[[list(range(8)) for t in range(32)] for s in range(16)])
  check('all_invalid_nan_tail',32,make_all_invalid_routes(32))
  check('single_assignment',32,[[[s*24]+[-1]*7 for t in range(32)] for s in range(16)])
  check('cpu_sync_true',32,make_balanced_routes(32,1),cpu_sync=True)
  for bs in (64,128,32):check('bank_flip'+str(bs),bs,make_balanced_routes(bs,1))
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
 p=argparse.ArgumentParser();p.add_argument('--out',required=True);args=p.parse_args()
 import torch.multiprocessing as mp
 mp.spawn(worker,args=(args,),nprocs=16,join=True)
