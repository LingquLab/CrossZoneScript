"""Pinned public API, aligned 50/50 Event sampling, correctness and final native trace."""
from datetime import timedelta,datetime,timezone
import argparse,gc,hashlib,json,os
from pathlib import Path
import sys,zipfile,traceback

ROOT=Path(__file__).parent
p=argparse.ArgumentParser();p.add_argument('branch',choices=['faststart']);p.add_argument('bs',type=int,choices=[256,512,1024]);p.add_argument('mode',choices=['baseline','profile','mte-baseline']);p.add_argument('run_id');args=p.parse_args()
dispatch_enabled=args.mode!='mte-baseline'
task=Path('/home/hzy/test-runs/pr43-faststart-6ed077d-64p-retry-20261213')/args.branch;snapshot=task/'snapshot';sys.path.insert(0,str(snapshot));sys.path.insert(0,str(snapshot/'tests'))
import torch
import torch_npu
import torch.distributed as dist
import deep_gemm
from test_mega_moe import MegaMoECase
from deep_gemm.mega.clock_align import ClockAlign
from deep_gemm.mega import timer as timing
from profile_analysis import summarize
from native_profile import fixed_sample,trace_details

def main():
 rank,local=int(os.environ['RANK']),int(os.environ['LOCAL_RANK'])
 output=ROOT/'results'/args.run_id;output.mkdir(parents=True,exist_ok=True);record_path=output/f'rank{rank:04d}.json'
 row=dict(rank=rank,local_rank=local,branch=args.branch,commit=json.loads((snapshot/'source-manifest.json').read_text())['commit'],bs=args.bs,mode=args.mode,pass_=False,stage='init_dist',world=64,num_experts=384,experts_per_rank=6,hidden=5120,intermediate_hidden=2304,topk=6,shared_experts=1,activation_clamp=10,routing='balanced',dispatch='urma-fast-start-write' if dispatch_enabled else 'native-mte',dispatch_urma=dispatch_enabled,combine='urma-v0',timer=args.mode=='profile',warmups=50,iterations=50,clock_alignment=True,clock_align_lead_us=200000,clock_alignment_wait_in_event=False,runtime_jit_compilation=False)
 row['source_modified']=False;row['source_patch']=None;row['fused_launch_requested']=False;row['faststart_kernel_completed']=False
 assert row['commit']=='6ed077d7fc75c46ca328fd1b08f9997caa4ca719'
 def save():record_path.write_text(json.dumps(row,indent=2))
 save()
 try:
  torch.npu.set_device(local);torch.set_default_dtype(torch.bfloat16);torch.set_default_device('npu')
  dist.init_process_group('hccl',timeout=timedelta(seconds=180));group=dist.distributed_c10d._get_default_group();assert group.size()==64
  assert deep_gemm.get_npu_arch()==3510,'Offline target does not match runtime NPU arch'
  dist.all_reduce(torch.ones(1,device='npu',dtype=torch.float32));torch.npu.synchronize()
  control=dist.new_group(backend='gloo',timeout=timedelta(seconds=180))
  row['stage']='create_case';save()
  base=deep_gemm.SymmBuffer(group,384,args.bs,6,5120,2304,num_shared_experts=1,dispatch_urma_write=dispatch_enabled)
  case=MegaMoECase(group,5120,2304,384,6,args.bs,num_shared_experts=1,activation_clamp=10.0,with_baseline=False,base=base,rms_norm=False,routing='balanced')
  assert case.buffer.dispatch_urma_write==dispatch_enabled and case.buffer._union_sync_mode==0
  # An independent native-MTE layout is required: Dispatch URMA requires Combine URMA.
  reference=MegaMoECase(group,5120,2304,384,6,args.bs,num_shared_experts=1,activation_clamp=10.0,with_baseline=False,rms_norm=False,routing='balanced')
  assert not reference.buffer.dispatch_urma_write and reference.buffer._union_sync_mode==0
  case.buffer.prepare_combine_urma([r//8 for r in range(64)]);case.combine_urma=True
  clock=ClockAlign(group,200000);timer=timing.allocate_timer('npu') if args.mode=='profile' else None
  launches=0;alignment_rejections=[]
  def call(label,*,stats=None,out=None,urma=True,active_timer=None,events=None):
   nonlocal launches
   while True:
    info={}
    try:
     with clock.launch(label) as (info,align):
      def before():
       align()
       row.update(last_fused_operation=label,last_fused_backend='faststart_urma' if urma else 'mte_reference',fused_launch_requested=True)
       if not row.get('first_launch_marker_saved'):
        row['first_launch_marker_saved']=True;row['first_launch_requested_at_utc']=datetime.now(timezone.utc).isoformat();save()
       if events:events[0].record()
      y=(case if urma else reference).run_fused(cumulative_local_expert_recv_stats=stats,out=out,low_latency=True,combine_urma=urma,timer=active_timer,before_launch=before)
      if events:events[1].record();events[1].synchronize()
     if urma and not row['faststart_kernel_completed']:
      torch.npu.synchronize();row['faststart_kernel_completed']=True;row['first_kernel_completed_at_utc']=datetime.now(timezone.utc).isoformat();save()
     launches+=1;return y,dict(info)
    except RuntimeError as exc:
     # Calibration errors are collective and happen before the fused launch.
     # Deadline errors are collective and happen after the fused launch finishes.
     # Keep the lead fixed and retain raw evidence for either rejected attempt.
     kind='deadline' if ': missed clock-align deadline on ranks [' in str(exc) else 'calibration' if ': clock calibration failed on ranks [' in str(exc) else None
     if kind is None:raise
     diagnostic=dict(operation=label,error=str(exc),kind=kind,clock_info=dict(info))
     try:diagnostic['samples']=clock.samples.cpu().tolist()
     except Exception as read_error:diagnostic['sample_read_error']=str(read_error)[-400:]
     diagnostics=output/'alignment-diagnostics';diagnostics.mkdir(exist_ok=True)
     evidence=diagnostics/('rank'+format(rank,'04d')+'-attempt'+str(len(alignment_rejections)+1)+'.json');evidence.write_text(json.dumps(diagnostic))
     alignment_rejections.append(dict(operation=label,error=str(exc),kind=kind,reference_cycle=info.get('reference_cycle'),evidence=str(evidence)))
     row['alignment_rejections']=alignment_rejections;save()
     if len(alignment_rejections)>5 or sum(e['kind']=='calibration' for e in alignment_rejections)>2:raise
     if stats is not None:stats.zero_()
     dist.barrier(group=control)
  row['stage']='correctness';save();references={}
  for index,seed in enumerate([0,1,0]):
   case.create_inputs(args.bs,seed_offset=seed);reference.create_inputs(args.bs,seed_offset=seed);case.y.fill_(float('nan'))
   assert torch.equal(case.topk_idx,reference.topk_idx) and torch.equal(case.topk_weights,reference.topk_weights)
   stats=torch.zeros(6,device='npu',dtype=torch.int32);torch.npu.synchronize();dist.barrier(group=control)
   y,_=call(f'correctness/{index}/urma',stats=stats);y=y.clone();torch.npu.synchronize();assert bool(torch.isfinite(y).all().item()),'Fast-start non-finite output'
   ref=torch.full_like(y,float('nan'));dist.barrier(group=control);call(f'correctness/{index}/mte',out=ref,urma=False);torch.npu.synchronize()
   assert bool(torch.isfinite(ref).all().item()),'MTE reference non-finite output'
   assert torch.equal(y.view(torch.int16),ref.view(torch.int16)),'URMA/MTE reference mismatch'
   if seed in references:assert torch.equal(y.view(torch.int16),references[seed]),'Repeated output differs'
   else:references[seed]=y.view(torch.int16).clone()
   counts=torch.bincount(case.topk_idx.flatten(),minlength=384).to(dtype=torch.int32);dist.all_reduce(counts,group=group)
   assert torch.equal(stats,counts.reshape(64,6)[rank]),'Expert counts mismatch'
  row['correctness']=dict(rounds=3,finite_output='PASS',repeated_output='PASS',mte_reference='PASS',expert_counts='PASS')
  row['stage']='warmups';save()
  for i in range(50):dist.barrier(group=control);call(f'warmup/{i+1}',active_timer=timer);torch.npu.synchronize()
  row['stage']='measure';save();starts=[torch.npu.Event(enable_timing=True) for _ in range(50)];ends=[torch.npu.Event(enable_timing=True) for _ in range(50)]
  durations=[];samples=[];fixed=[];native_fixed=[]
  for i in range(50):
   dist.barrier(group=control);_,info=call(f'measure/{i+1}',active_timer=timer,events=(starts[i],ends[i]))
   elapsed=starts[i].elapsed_time(ends[i])*1000;assert 0<elapsed<1000000
   durations.append(elapsed);samples.append(info)
   if timer is not None:
    leading=timer[:timing.N_CORE_COUNT*timing.COUNTERS_PER_CORE].view(timing.N_CORE_COUNT,timing.COUNTERS_PER_CORE)[:,:2*len(timing.FIXED_NAMES)].cpu().tolist()
    values={}
    for j,name in enumerate(timing.FIXED_NAMES):
     spans=[(line[2*j],line[2*j+1]) for line in leading if 0<line[2*j]<=line[2*j+1]]
     if spans:values[name]=dict(envelope_us=(max(b for a,b in spans)-min(a for a,b in spans))/1000,max_lane_us=max(b-a for a,b in spans)/1000)
    fixed.append(values)
    boundaries=timer[timing.WORK_TAG_BASE:].view(32,timing.WORK_TAGS_PER_CORE)[:,:2].cpu().tolist()
    fast=timer[timing.WORK_TAG_BASE:].view(32,timing.WORK_TAGS_PER_CORE)[:,timing.FAST_START_OFFSET:timing.FAST_START_OFFSET+7].cpu().tolist()
    native_fixed.append(fixed_sample(leading,boundaries,fast))
  assert bool(torch.isfinite(case.y).all().item()) and torch.equal(case.y.view(torch.int16),references[0]),'Measured output differs'
  assert launches==106
  row.update(alignment_rejections=alignment_rejections,rejected_alignment_count=len(alignment_rejections),total_fused_launches=launches+sum(e['kind']=='deadline' for e in alignment_rejections),calibration_retry_count=sum(e['kind']=='calibration' for e in alignment_rejections),durations_us=durations,clock_samples=samples,verified_aligned_launches=launches,max_measured_release_skew_us=max(i['release_skew_cycles'] for i in samples)/timing.CYCLES_PER_US,max_calibration_error_bound_us=max(i['error_bound_cycles'] for i in samples)/timing.CYCLES_PER_US,output_verified_after_measurement=True)
  if timer is not None:
   row['stage']='export_profile';save();raw=timer.cpu().numpy();protocol,events=timing._decode(raw,rank)
   profile=summarize(events);profile.update(timer_protocol=protocol,trace_iteration=50,event_duration_us=durations[-1],event_outside_native_timer_us=durations[-1]-profile['kernel_span_us'])
   row['native_details']=trace_details(events,native_fixed[-1]);row['native_fixed_rounds']=native_fixed
   trace=output/'traces';trace.mkdir(exist_ok=True)
   count=timing.export_trace(raw,trace,rank=rank,clock_alignment=samples[-1]);assert count>0
   archive=trace/f'rank{rank:04d}_profile.zip'
   with zipfile.ZipFile(archive,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=3) as z:
    for suffix in ['json','csv']:
     path=trace/f'rank{rank:04d}_timer.{suffix}';z.write(path,arcname=path.name);path.unlink()
   row.update(profile=profile,fixed_timer_rounds=fixed,trace_zip=str(archive),trace_zip_bytes=archive.stat().st_size,trace_zip_sha256=hashlib.sha256(archive.read_bytes()).hexdigest(),trace_events=count)
   del raw,events
  row.update(stage='complete',pass_=True);save();dist.barrier(group=control)
  reference.destroy();case.destroy();base.destroy();dist.destroy_process_group(control);dist.destroy_process_group();return 0
 except Exception as exc:
  failure=traceback.format_exc();(output/('rank'+format(rank,'04d')+'-error.txt')).write_text(failure)
  row.update(error_head=str(exc)[:2400],error_type=type(exc).__name__,error=str(exc)[-2000:],partial_valid_durations_us=locals().get('durations',[]),partial_clock_samples=locals().get('samples',[]));save();raise

if __name__=='__main__':raise SystemExit(main())
