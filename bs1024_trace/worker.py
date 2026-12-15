"""BS1024: timer=0 samples and three steady-state timer=1 captures per rank."""
import argparse,json,os
from pathlib import Path
import sys

def summarize(events, alignment, bs, rank):
 from collections import defaultdict
 offset=alignment['offset_cycles'];origin=alignment['reference_cycle']
 families=defaultdict(list);lanes=defaultdict(lambda:defaultdict(list))
 for event in events:
  _,core,lane,family,index,start,end,*_=event
  interval=((start+offset-origin)/1000,(end+offset-origin)/1000)
  families[family].append(interval);lanes[(core,lane)][family].append(interval)
 def union(rows):
  total=0;last=None
  for start,end in sorted(rows):
   total+=max(0,end-max(start,last if last is not None else start));last=max(end,last if last is not None else end)
  return total
 result={}
 for family,rows in families.items():
  result[family]={'count':len(rows),'first_us':min(a for a,b in rows),'last_us':max(b for a,b in rows),
       'span_us':max(b for a,b in rows)-min(a for a,b in rows),'union_us':union(rows),
       'max_event_us':max(b-a for a,b in rows),'max_lane_sum_us':max(sum(b-a for a,b in record.get(family,[])) for record in lanes.values())}
 waits=[]
 for (core,lane),record in lanes.items():
  if lane=='AIC':waits.append({'core':core,'metadata_us':union(record.get('AIC_METADATA_WAIT',[])),
    'gmm1_us':union(record.get('AIC_GMM1_WAIT',[])),'both_us':union(record.get('AIC_METADATA_WAIT',[])+record.get('AIC_GMM1_WAIT',[]))})
 required=['KERNEL_TIMING','AIV_METADATA','AIC_METADATA_WAIT','AIC_GMM1_WAIT','AIC_GMM1_ISSUE','AIC_GMM2_ISSUE',
           'AIV_GMM1_PROLOGUE_ISSUE','AIV_GMM2_PROLOGUE_ISSUE','AIV_COMBINE_WAIT','AIV_COMBINE_URMA_SEND',
           'AIV_REDUCE_ISSUE','AIC_END_SYNC','AIV_OUTPUT_SYNC']
 assert all(f in result for f in required),'MISSING_TRACE_FAMILY'
 return {'bs':bs,'rank':rank,'timer':1,'capacity':1024,'clock_reference':origin,'offset_cycles':offset,
         'clock_error_bound_us':alignment['error_bound_cycles']/1000,'release_skew_us':alignment['release_skew_cycles']/1000,
         'families':result,'worst_aic_wait':max(waits,key=lambda row:row['both_us'])}

def worker(local_rank,cfg):
 source=Path(cfg['source']);os.chdir(source);sys.path[:0]=[str(source),str(source/'tests')]
 import csv,math
 import torch
 import torch_npu
 import torch.distributed as dist
 import deep_gemm
 from deep_gemm.testing import bench_msprof
 from deep_gemm.testing.envs import init_dist
 from deep_gemm.mega.clock_align import ClockAlign
 from deep_gemm.mega.timer import allocate_timer,export_trace,_decode
 from test_mega_moe import MegaMoECase,check_output,check_correctness,sync_before_forward
 torch.set_num_threads(1)
 rank,world,group=init_dist(local_rank,8);assert world==64
 assert cfg['sizes']==[1024] and Path(deep_gemm.__file__).resolve().parent==source/'deep_gemm'
 assert (source.parent/'revision.txt').read_text().strip()==cfg['revision']
 out=Path(cfg['data'])/cfg['label'];out.mkdir(parents=True,exist_ok=True)
 case=MegaMoECase(group,5120,2304,384,6,1024,num_shared_experts=1,activation_clamp=7.,with_baseline=False,routing='balanced')
 timer=allocate_timer(case.buffer.buffer.device)
 record={'rank':rank,'revision':cfg['revision'],'label':cfg['label'],'cases':[]}
 try:
  case.create_inputs(1024)
  deep_gemm._C.set_dry_run(True)
  try:case.run_fused(low_latency=True);case.run_fused(low_latency=True,timer=timer)
  finally:deep_gemm._C.set_dry_run(False)
  dist.barrier(group);align=ClockAlign(group,200000)
  check_correctness(case,2,low_latency=True)
  reference=case.y.cpu()
  golden=Path('/dev/shm')/('startup-opt-e5b6781b-20261214-1-node'+str(rank//8))/'golden-main'/f'bs1024_rank{rank:04d}_seed0.pt'
  expected=torch.load(golden,map_location='cpu',weights_only=True)
  check_output(reference,expected)
  assert torch.equal(reference.view(torch.int16),expected.view(torch.int16)),'BASELINE_OUTPUT_NOT_BITWISE_EQUAL'
  clocks=[]
  def forward():
   sync_before_forward(group)
   with align.launch(cfg['label']+'/timer0') as (alignment,release):case.run_fused(low_latency=True,before_launch=release)
   clocks.append(alignment)
  sample=out/f'rank{rank:04d}_msprof.csv'
  bench_msprof(forward,kernel_names='mega_moe_impl',num_warmups=10,num_tests=30,backend='fast',barrier_comm_profiling=True,sample_csv=sample)
  with sample.open(newline='') as f:records=list(csv.DictReader(f))
  assert [int(row['iteration']) for row in records]==list(range(1,31))
  durations=[float(row['duration_us']) for row in records]
  assert all(math.isfinite(value) and value>0 for value in durations) and len(clocks)>=30
  for _ in range(10):case.run_fused(low_latency=True,timer=timer)
  captures=[]
  for capture in range(3):
   case.y.fill_(float('nan'));torch.npu.synchronize();dist.barrier(group)
   with align.launch(cfg['label']+'/timer1/'+str(capture)) as (alignment,release):case.run_fused(low_latency=True,timer=timer,before_launch=release)
   actual=case.y.cpu();check_output(actual,reference)
   assert torch.equal(actual.view(torch.int16),reference.view(torch.int16)),'TIMER_OUTPUT_CHANGED'
   raw=timer.cpu().numpy();protocol,events=_decode(raw,rank)
   directory=out/'bs1024'/('capture'+str(capture));directory.mkdir(parents=True,exist_ok=True)
   export_trace(raw,directory,rank=rank,clock_alignment=alignment)
   row=summarize(events,alignment,1024,rank)
   row.update(capture=capture,protocol=protocol,correctness=True,timer_output_bitwise_equal=True,event_count=len(events),trace_dir=str(directory))
   captures.append(row);del raw,events
   dist.barrier(group)
  record['cases'].append(dict(bs=1024,capacity=1024,correctness=True,bitwise_reference=True,timer_output_bitwise_equal=True,samples_us=durations,references=[info['reference_cycle'] for info in clocks[-30:]],captures=captures))
  (out/f'rank{rank:04d}.json').write_text(json.dumps(record))
 finally:case.destroy();dist.destroy_process_group()

def main():
 parser=argparse.ArgumentParser();parser.add_argument('config');cfg=json.loads(Path(parser.parse_args().config).read_text())
 import torch.multiprocessing
 torch.multiprocessing.spawn(worker,args=(cfg,),nprocs=8)
if __name__=='__main__':main()
