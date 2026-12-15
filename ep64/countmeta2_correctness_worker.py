"""Correctness and rank-relative timer checks, separate from performance collection."""
from datetime import timedelta
from pathlib import Path
import collections,hashlib,json,os,sys,time
import torch,torch_npu
import torch.distributed as dist
ROOT=Path(os.environ['MEGAMOE_RUN_ROOT']);SOURCE=Path(os.environ['MEGAMOE_RUNTIME_ROOT'])/'runtime/source'
sys.path[:0]=[str(SOURCE),str(SOURCE/'tests')]
REV='1c75d3dd434510aba0485ddefbd0690669162f96'
def main():
 rank=int(os.environ['RANK']);local=int(os.environ['LOCAL_RANK'])
 torch.npu.set_device(local)
 dist.init_process_group('hccl',timeout=timedelta(seconds=600),device_id=torch.device(f'npu:{local}'))
 group=dist.group.WORLD;assert group.size()==64
 def stage(name,**kw):print(json.dumps(dict(rank=rank,pid=os.getpid(),wall_time=time.time(),stage=name,**kw)),flush=True)
 x=torch.ones(1,dtype=torch.float32,device=f'npu:{local}');dist.all_reduce(x);torch.npu.synchronize();assert x.item()==64
 import deep_gemm as dg
 from test_mega_moe import MegaMoECase,check_output
 from deep_gemm.mega.timer import allocate_timer,export_trace
 directory=ROOT/'results'/f'rank{rank:04d}';directory.mkdir(parents=True)
 stage('native_symmbuffer_begin')
 native=dg.SymmBuffer(group,384,256,6,5120,2304,num_shared_experts=1)
 case=MegaMoECase(group,5120,2304,384,6,256,1,with_baseline=False,base=native,routing='balanced')
 native_view=case.buffer
 stage('dispatch_symmbuffer_begin')
 base=dg.SymmBuffer(group,384,256,6,5120,2304,num_shared_experts=1,dispatch_urma_write=True)
 base.prepare_combine_urma([r//8 for r in range(64)])
 candidate=dg.SymmBuffer(group,384,256,6,5120,2304,num_shared_experts=1,base=base)
 assert candidate.dispatch_urma_write and candidate._union_port_ids is None
 stage('channels_ready')
 tests=[];references=[]
 cases=((256,0,'balanced'),(255,1,'balanced'),(128,2,'balanced'),(256,1,'uniform'),(255,2,'uniform'),(128,0,'concentrated'),(255,0,'balanced'),(256,0,'balanced'))
 def inputs(tokens,seed,routing):
  case.routing='uniform' if routing=='concentrated' else routing
  case.create_inputs(tokens,seed_offset=seed)
  if routing=='concentrated':
   case.topk_idx=torch.arange(6,device=case.y.device,dtype=torch.int64).expand(tokens,6).contiguous()
   case.buffer.topk_idx[:tokens].copy_(case.topk_idx)
 for trial,(tokens,seed,routing) in enumerate(cases):
  stage('native_reference',trial=trial,tokens=tokens,seed=seed,routing=routing)
  case.buffer=native_view;case.combine_urma=False;inputs(tokens,seed,routing)
  dg._C.set_dry_run(True);case.run_fused(use_rms_norm=False,low_latency=True);dg._C.set_dry_run(False);dist.barrier(group)
  case.run_fused(use_rms_norm=False,low_latency=True);torch.npu.synchronize()
  reference=case.y.clone();references.append(reference)
  stage('candidate_correctness',trial=trial)
  case.buffer=candidate;case.combine_urma=True;inputs(tokens,seed,routing)
  stage('candidate_compile_begin',trial=trial)
  dg._C.set_dry_run(True);case.run_fused(use_rms_norm=False,low_latency=True);dg._C.set_dry_run(False)
  stage('candidate_compile_pass',trial=trial)
  dist.barrier(group)
  for repeat in range(2):
   stage('candidate_launch_begin',trial=trial,repeat=repeat)
   case.run_fused(use_rms_norm=False,low_latency=True)
   stage('candidate_launch_submitted',trial=trial,repeat=repeat)
   torch.npu.synchronize()
   stage('candidate_launch_completed',trial=trial,repeat=repeat)
   check_output(case.y,reference);assert bool(torch.isfinite(case.y).all().item())
   stage('candidate_output_pass',trial=trial,repeat=repeat)
  tests.append(dict(trial=trial,tokens=tokens,seed=seed,routing=routing,repeats=2,status='PASS'))
 (directory/'correctness.json').write_text(json.dumps(dict(status='PASS',tests=tests,reference='native MTE Dispatch + Combine, same inputs and weights',independent_math_reference=False),indent=2))
 stage('correctness_pass')
 timer=allocate_timer(case.y.device)
 dg._C.set_dry_run(True);case.run_fused(use_rms_norm=False,low_latency=True,timer=timer);dg._C.set_dry_run(False);dist.barrier(group)
 summaries=[]
 for sample in range(3):
  stage('timer_trace',sample=sample)
  case.run_fused(use_rms_norm=False,low_latency=True,timer=timer);torch.npu.synchronize();check_output(case.y,references[-1])
  raw=timer.cpu().tolist();out=directory/f'native-timer-{sample:02d}';export_trace(raw,out,rank=rank);del raw
  trace=json.loads((out/f'rank{rank:04d}_timer.json').read_text());events=trace['traceEvents'];assert trace['metadata']['timer_protocol']==11
  mt=[e for e in events if e.get('ph')=='X' and e.get('name','').startswith('AIV_DISPATCH_MTE_TOKEN_SEND_')]
  ur=[e for e in events if e.get('ph')=='X' and e.get('name','').startswith('AIV_DISPATCH_WRITE_ISSUE_')]
  barriers=[e for e in events if e.get('ph')=='X' and e.get('name','').startswith('AIV_DISPATCH_MTE_BARRIER_')]
  assert len(mt)==160 and len(ur)==224 and len(barriers)==160,(rank,len(mt),len(ur),len(barriers))
  packets=[(e['args']['peer'],e['args']['expert'],e['args']['chunk']) for e in mt+ur];assert len(set(packets))==384
  assert all(e['args']['rows']==4 for e in mt+ur)
  for peer in range(64):
   assert sum(e['args']['peer']==peer for e in mt)==(6 if peer//8==rank//8 else 2)
   assert sum(e['args']['peer']==peer for e in ur)==(0 if peer//8==rank//8 else 4)
  percore=[]
  for core in range(32):
   sends=[e for e in barriers+ur if e['tid']//6==core];assert sends
   receive=[e for e in events if e.get('ph')=='X' and e.get('tid',-1)//6==core and e.get('name','').startswith(('AIV_DISPATCH_WAIT_','AIV_DISPATCH_BLOCK_','AIV_SWIGLU_TILE_','AIV_SHARED_SWIGLU_TILE_'))]
   last=max(e['ts']+e['dur'] for e in sends)
   first=min((e['ts'] for e in receive),default=None)
   assert first is None or first+0.001>=last,(rank,core,last,first)
   percore.append(dict(core=core,last_send_end_us=last,first_recorded_receive_or_swiglu_start_us=first))
  summaries.append(dict(sample=sample,mte_chunks=len(mt),urma_chunks=len(ur),mte_barriers=len(barriers),mte_rows=sum(e['args']['rows'] for e in mt),urma_rows=sum(e['args']['rows'] for e in ur),packet_identity_unique=True,per_core_send_before_recorded_receive_and_swiglu=percore))
 metadata=dict(status='PASS',revision=REV,rank=rank,extension_sha256=hashlib.sha256(Path(dg._C.__file__).read_bytes()).hexdigest(),world_size=64,num_tokens=256,hidden=5120,intermediate_hidden=2304,topk=6,experts=384,shared_experts=1,routing='balanced',dispatch_urma_write=True,combine_urma=True,low_latency=True,union_sync=None,timer_diagnostic_samples=3,clock_alignment='rank-relative diagnostics only',performance_measurement=False)
 (directory/'metadata.json').write_text(json.dumps(metadata,indent=2));(directory/'trace-validation.json').write_text(json.dumps(dict(status='PASS',samples=summaries),indent=2))
 stage('trace_validation_pass');dist.barrier();dist.destroy_process_group()
if __name__=='__main__':main()
