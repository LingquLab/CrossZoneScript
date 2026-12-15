"""Three isolated instrumented calls, each released by ClockAlign at launch."""
from datetime import timedelta
from pathlib import Path
import csv,hashlib,json,os,sys,time
import torch,torch_npu
import torch.distributed as dist
ROOT=Path(os.environ['MEGAMOE_RUN_ROOT']);SOURCE=Path(os.environ['MEGAMOE_RUNTIME_ROOT'])/'runtime/source'
sys.path[:0]=[str(SOURCE),str(SOURCE/'tests')]
REV='9c124044f70771a50bcc3ac1f5bc7464e34535dd'
def main():
 rank=int(os.environ['RANK']);local=int(os.environ['LOCAL_RANK']);torch.npu.set_device(local)
 dist.init_process_group('hccl',timeout=timedelta(seconds=600),device_id=torch.device(f'npu:{local}'));group=dist.group.WORLD;assert group.size()==64
 def stage(name,**kw):print(json.dumps(dict(rank=rank,pid=os.getpid(),wall_time=time.time(),stage=name,**kw)),flush=True)
 x=torch.ones(1,dtype=torch.float32,device=f'npu:{local}');dist.all_reduce(x);torch.npu.synchronize();assert x.item()==64
 import deep_gemm as dg
 from test_mega_moe import MegaMoECase,check_output
 from deep_gemm.mega.clock_align import ClockAlign
 from deep_gemm.mega.timer import allocate_timer,export_trace
 from deep_gemm.mega import timer as timer_layout
 d=ROOT/'results'/f'rank{rank:04d}';d.mkdir(parents=True)
 stage('native_symmbuffer_begin');native=dg.SymmBuffer(group,384,256,6,5120,2304,num_shared_experts=1)
 stage('clock_validation_begin');clock=ClockAlign(group,200000)
 dg._C._clock_align_sleep_until(0,clock.release);warm=clock.release.cpu().tolist();assert min(warm)>0 and warm[1]>=warm[0]
 validations=[]
 for i in range(3):
  with clock.launch(f'aligned timer clock validation {i}') as (info,release):release()
  validations.append(dict(info))
 (d/'clock-validation.json').write_text(json.dumps(validations,indent=2));stage('clock_validation_pass')
 case=MegaMoECase(group,5120,2304,384,6,256,1,with_baseline=False,base=native,routing='balanced');case.create_inputs(256)
 dg._C.set_dry_run(True);case.run_fused(use_rms_norm=False,low_latency=True);dg._C.set_dry_run(False);dist.barrier(group)
 case.run_fused(use_rms_norm=False,low_latency=True);torch.npu.synchronize();reference=case.y.clone()
 stage('dispatch_symmbuffer_begin');base=dg.SymmBuffer(group,384,256,6,5120,2304,num_shared_experts=1,dispatch_urma_write=True)
 stage('dispatch_buffer_ready');stage('combine_channels_begin')
 base.prepare_combine_urma([r//8 for r in range(64)]);stage('combine_channels_ready')
 case.buffer=dg.SymmBuffer(group,384,256,6,5120,2304,num_shared_experts=1,base=base);stage('candidate_view_ready')
 assert case.buffer.dispatch_urma_write and case.buffer._union_port_ids is None
 case.combine_urma=True;case.create_inputs(256)
 timers=[allocate_timer(case.y.device) for _ in range(3)];outputs=[torch.empty_like(case.y) for _ in range(3)]
 stage('compile_timer_begin');dg._C.set_dry_run(True);case.run_fused(use_rms_norm=False,low_latency=True,timer=timers[0],out=outputs[0]);dg._C.set_dry_run(False);dist.barrier(group)
 for _ in range(3):
  case.run_fused(use_rms_norm=False,low_latency=True,timer=timers[0],out=outputs[0]);torch.npu.synchronize()
 check_output(outputs[0],reference);assert bool(torch.isfinite(outputs[0]).all().item())
 stage('aligned_capture_begin');alignments=[]
 for sample in range(3):
  stage('aligned_timer_launch',sample=sample)
  with clock.launch(f'aligned instrumented sample {sample}') as (info,release):
   # run_fused zeroes the timer before its C++ before_launch callback.
   # ClockAlign then drains that work and queues timed release immediately before MegaMoE.
   case.run_fused(use_rms_norm=False,low_latency=True,timer=timers[sample],out=outputs[sample],before_launch=release)
  alignments.append(dict(info))
 stage('aligned_capture_complete')
 torch.npu.synchronize()
 for output in outputs:check_output(output,reference);assert bool(torch.isfinite(output).all().item())
 (d/'correctness.json').write_text(json.dumps(dict(status='PASS',reference='native MTE Dispatch + Combine, same inputs and weights',independent_math_reference=False,captured_outputs_checked=3),indent=2))
 (d/'clock-alignments.json').write_text(json.dumps(alignments,indent=2))
 summaries=[];phase_validations=[]
 for sample in range(3):
  stage('timer_export',sample=sample);raw=timers[sample].cpu().tolist();out=d/f'native-timer-{sample:02d}'
  cores=[]
  for core in range(32):
   lane=3*core+1;start=timer_layout.N_TIMING_COUNT_END+lane*timer_layout.TAGS_PER_CORE+2*timer_layout.MAX_TAGGED_ITER
   warps=[[int(raw[start+warp*12+phase]) for phase in range(10)] for warp in range(16)]
   valid=all(min(w)>0 and all(b>=a for a,b in zip(w,w[1:])) for w in warps)
   phase_validations.append(dict(sample=sample,core=core,valid=valid,zero_entries=sum(v==0 for w in warps for v in w),nonmonotonic_pairs=sum(b<a for w in warps for a,b in zip(w,w[1:]))))
   origin=min(w[0] for w in warps);relative=[[v-origin for v in w] for w in warps]
   offset=lane*timer_layout.COUNTERS_PER_CORE+2*timer_layout.FIXED_NAMES.index('AIV_METADATA')
   cores.append(dict(core=core,clock64_origin=origin,warp_phase_cycles=relative,system_metadata_cycles=int(raw[offset+1])-int(raw[offset])))
  out.mkdir(parents=True,exist_ok=True)
  phases=dict(revision=REV,rank=rank,sample=sample,scope='Diagnostic SIMT clock64 snapshots, not a <20 us acceptance measurement',phase_names=['entry','bank_ready','routes_ready','source_directory_done','count_send_done','weight_issue_done','count_reduce_done','ready_published','global_ready','vf_exit'],clock='SIMT clock64; raw cycles, no assumed conversion to system time',system_clock_cycles_per_us=1000,cores=cores)
  (out/f'rank{rank:04d}_metadata_phases.json').write_text(json.dumps(phases,indent=2))
  export_trace(raw,out,rank=rank,clock_alignment=alignments[sample]);del raw
 for sample in range(3):
  stage('trace_validation',sample=sample);out=d/f'native-timer-{sample:02d}'
  trace=json.loads((out/f'rank{rank:04d}_timer.json').read_text());events=trace['traceEvents'];meta=trace['metadata'];assert meta['timer_protocol']==11 and meta['clock']=='rank0-calibrated'
  mt=[e for e in events if e.get('ph')=='X' and e.get('name','').startswith('AIV_DISPATCH_MTE_TOKEN_SEND_')]
  ur=[e for e in events if e.get('ph')=='X' and e.get('name','').startswith('AIV_DISPATCH_WRITE_ISSUE_')]
  bars=[e for e in events if e.get('ph')=='X' and e.get('name','').startswith('AIV_DISPATCH_MTE_BARRIER_')]
  assert len(mt)==len(bars)==160 and len(ur)==224
  assert len({(e['args']['peer'],e['args']['expert'],e['args']['chunk']) for e in mt+ur})==384
  assert all(e['args']['rows']==4 for e in mt+ur)
  for peer in range(64):
   assert sum(e['args']['peer']==peer for e in mt)==(6 if peer//8==rank//8 else 2)
   assert sum(e['args']['peer']==peer for e in ur)==(0 if peer//8==rank//8 else 4)
  percore=[]
  for core in range(32):
   sends=[e for e in bars+ur if e['tid']//6==core];assert sends
   receive=[e for e in events if e.get('ph')=='X' and e.get('tid',-1)//6==core and e.get('name','').startswith(('AIV_DISPATCH_WAIT_','AIV_DISPATCH_BLOCK_','AIV_SWIGLU_TILE_','AIV_SHARED_SWIGLU_TILE_'))]
   last=max(e['ts']+e['dur'] for e in sends);first=min((e['ts'] for e in receive),default=None);assert first is None or first+.001>=last
   percore.append(dict(core=core,last_send_end_us=last,first_recorded_receive_or_swiglu_start_us=first))
  md=[e for e in events if e.get('name')=='AIV_METADATA' and e.get('ph')=='X'];assert len(md)==32
  markers=[e for e in events if e.get('name')=='KERNEL_TIMING']
  assert len(markers)==64 and {e['tid'] for e in markers}=={core*6+lane for core in range(32) for lane in (0,1)}
  ks=[e['ts'] for e in markers]
  with (out/f'rank{rank:04d}_timer.csv').open(newline='') as f:raw_kernel=[e for e in csv.DictReader(f) if e['family']=='KERNEL_TIMING']
  assert len(raw_kernel)==96 and {(int(e['core']),e['lane']) for e in raw_kernel}=={(core,lane) for core in range(32) for lane in ('AIC','AIV0','AIV1')}
  summaries.append(dict(sample=sample,mte_chunks=160,urma_chunks=224,mte_barriers=160,packet_identity_unique=True,clock_alignment=alignments[sample],kernel_start_us=min(ks),kernel_span_us=meta['kernel_span_us'],metadata_duration_us=[e['dur'] for e in sorted(md,key=lambda e:e['tid'])],per_core_send_before_recorded_receive_and_swiglu=percore))
 metadata=dict(status='PASS',revision=REV,rank=rank,extension_sha256=hashlib.sha256(Path(dg._C.__file__).read_bytes()).hexdigest(),world_size=64,num_tokens=256,hidden=5120,intermediate_hidden=2304,topk=6,experts=384,shared_experts=1,routing='balanced',dispatch_urma_write=True,combine_urma=True,low_latency=True,union_sync=None,timer_diagnostic_samples=3,clock_alignment='ClockAlign per sample, callback immediately before fused kernel',timer_zeroing='inside run_fused, before ClockAlign callback and release',timer_readback_and_export='after all three captures',performance_measurement=False,diagnostic_sampling='isolated aligned calls; different from continuous performance window',local_dispatch='all MTE inbox writes',remote_dispatch='first two packets MTE then URMA',dispatch_send_first=True,write_metadata='count plus weight plus per-source return_base and full epoch')
 (d/'metadata.json').write_text(json.dumps(metadata,indent=2));(d/'trace-validation.json').write_text(json.dumps(dict(status='PASS',samples=summaries),indent=2))
 (d/'phase-validation.json').write_text(json.dumps(dict(status='PASS' if all(x['valid'] for x in phase_validations) else 'FAIL',samples=phase_validations),indent=2))
 assert len(phase_validations)==96 and all(x['valid'] for x in phase_validations),'Phase snapshot validation failed; all exports preserved'
 stage('trace_validation_pass');dist.barrier();dist.destroy_process_group()
if __name__=='__main__':main()
