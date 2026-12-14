"""Deploy operational timer capture and run one bounded cb8f76b EP64 trace batch."""
import argparse,hashlib,importlib.util,json,sys,tempfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'mega_env'))
from pod_probe import run_jump

WORKER='"""One steady-state timer=1 capture per BS on the unmodified cb8f76b package."""\nimport argparse,json,os\nfrom pathlib import Path\nimport sys\n\ndef summarize(events, alignment, bs, rank):\n from collections import defaultdict\n offset=alignment[\'offset_cycles\'];origin=alignment[\'reference_cycle\']\n families=defaultdict(list);lanes=defaultdict(lambda:defaultdict(list))\n for event in events:\n  _,core,lane,family,index,start,end,*_=event\n  interval=((start+offset-origin)/1000,(end+offset-origin)/1000)\n  families[family].append(interval);lanes[(core,lane)][family].append(interval)\n def union(rows):\n  total=0;last=None\n  for start,end in sorted(rows):\n   total+=max(0,end-max(start,last if last is not None else start));last=max(end,last if last is not None else end)\n  return total\n result={}\n for family,rows in families.items():\n  result[family]={\'count\':len(rows),\'first_us\':min(a for a,b in rows),\'last_us\':max(b for a,b in rows),\n       \'span_us\':max(b for a,b in rows)-min(a for a,b in rows),\'union_us\':union(rows),\n       \'max_event_us\':max(b-a for a,b in rows),\'max_lane_sum_us\':max(sum(b-a for a,b in record.get(family,[])) for record in lanes.values())}\n waits=[]\n for (core,lane),record in lanes.items():\n  if lane==\'AIC\':waits.append({\'core\':core,\'metadata_us\':union(record.get(\'AIC_METADATA_WAIT\',[])),\n    \'gmm1_us\':union(record.get(\'AIC_GMM1_WAIT\',[])),\'both_us\':union(record.get(\'AIC_METADATA_WAIT\',[])+record.get(\'AIC_GMM1_WAIT\',[]))})\n required=[\'KERNEL_TIMING\',\'AIV_METADATA\',\'AIC_METADATA_WAIT\',\'AIC_GMM1_WAIT\',\'AIC_GMM1_ISSUE\',\'AIC_GMM2_ISSUE\',\n           \'AIV_GMM1_PROLOGUE_ISSUE\',\'AIV_GMM2_PROLOGUE_ISSUE\',\'AIV_COMBINE_WAIT\',\'AIV_COMBINE_URMA_SEND\',\n           \'AIV_REDUCE_ISSUE\',\'AIC_END_SYNC\',\'AIV_OUTPUT_SYNC\']\n assert all(f in result for f in required),\'MISSING_TRACE_FAMILY\'\n return {\'bs\':bs,\'rank\':rank,\'timer\':1,\'capacity\':512,\'clock_reference\':origin,\'offset_cycles\':offset,\n         \'clock_error_bound_us\':alignment[\'error_bound_cycles\']/1000,\'release_skew_us\':alignment[\'release_skew_cycles\']/1000,\n         \'families\':result,\'worst_aic_wait\':max(waits,key=lambda row:row[\'both_us\'])}\n\ndef worker(local_rank,cfg):\n source=Path(cfg[\'source\']);os.chdir(source);sys.path[:0]=[str(source),str(source/\'tests\')]\n import torch\n import torch.distributed as dist\n import deep_gemm\n from deep_gemm.testing.envs import init_dist\n from deep_gemm.mega.clock_align import ClockAlign\n from deep_gemm.mega.timer import allocate_timer,export_trace,_decode\n from test_mega_moe import MegaMoECase,check_output,check_correctness\n torch.set_num_threads(1)\n rank,world,group=init_dist(local_rank,8);assert world==64\n assert Path(deep_gemm.__file__).resolve().parent==source/\'deep_gemm\'\n assert (source.parent/\'revision.txt\').read_text().strip()==\'cb8f76b5e5bcb9dd8de8a424822c9acbc7a3a2a6\'\n out=Path(cfg[\'data\'])/cfg[\'label\'];out.mkdir(parents=True,exist_ok=True)\n case=MegaMoECase(group,5120,2304,384,6,512,num_shared_experts=1,activation_clamp=7.,with_baseline=False,routing=\'balanced\')\n timer=allocate_timer(case.buffer.buffer.device)\n record={\'rank\':rank,\'revision\':\'cb8f76b5e5bcb9dd8de8a424822c9acbc7a3a2a6\',\'cases\':[]}\n try:\n  deep_gemm._C.set_dry_run(True)\n  try:\n   for bs in [32,64]:\n    case.create_inputs(bs);case.run_fused(low_latency=True);case.run_fused(low_latency=True,timer=timer)\n  finally:deep_gemm._C.set_dry_run(False)\n  dist.barrier(group);align=ClockAlign(group,200000)\n  for bs in [32,64]:\n   case.create_inputs(bs);check_correctness(case,2,low_latency=True)\n   reference=case.y.cpu()\n   golden=Path(\'/dev/shm\')/(\'small-bs-opt-e5b6781b-20261214-2-node\'+str(rank//8))/\'golden-main\'/f\'bs{bs}_rank{rank:04d}_seed0.pt\'\n   check_output(reference,torch.load(golden,map_location=\'cpu\',weights_only=True))\n   for _ in range(10):case.run_fused(low_latency=True,timer=timer)\n   torch.npu.synchronize();dist.barrier(group)\n   with align.launch(f\'pull4-timer1-bs{bs}\') as (alignment,release):\n    case.run_fused(low_latency=True,timer=timer,before_launch=release)\n   output=case.y.cpu();check_output(output,reference)\n   equal=torch.equal(output.view(torch.int16),reference.view(torch.int16));assert equal,\'TIMER_OUTPUT_CHANGED\'\n   raw=timer.cpu().numpy();protocol,events=_decode(raw,rank)\n   directory=out/f\'bs{bs}\';directory.mkdir(exist_ok=True)\n   export_trace(raw,directory,rank=rank,clock_alignment=alignment)\n   row=summarize(events,alignment,bs,rank);row.update(protocol=protocol,correctness=True,timer_output_bitwise_equal=equal,event_count=len(events),trace_dir=str(directory))\n   record[\'cases\'].append(row)\n   (out/f\'rank{rank:04d}.json\').write_text(json.dumps(record))\n   del raw,events\n   dist.barrier(group)\n finally:\n  case.destroy();dist.destroy_process_group()\n\ndef main():\n parser=argparse.ArgumentParser();parser.add_argument(\'config\');cfg=json.loads(Path(parser.parse_args().config).read_text())\n import torch.multiprocessing\n torch.multiprocessing.spawn(worker,args=(cfg,),nprocs=8)\n\nif __name__==\'__main__\':main()\n'

DEPLOY=r'''
import concurrent.futures,hashlib,json,shlex,subprocess
def node(i):
 root=('/dev/shm/' if i==1 else '/workspace/')+'small-bs-opt-e5b6781b-node'+str(i)
 code="import pathlib,hashlib,json\np=pathlib.Path("+repr(root+'/worker_timer1.py')+");p.write_text("+repr(WORKER)+");print(json.dumps(dict(node="+str(i)+",sha256=hashlib.sha256(p.read_bytes()).hexdigest())))"
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@7.248.102.'+str(57+i),shlex.join(['docker','exec','-i','deepep_test','python3','-'])],input=code,capture_output=True,text=True,timeout=25)
 return json.loads(p.stdout) if p.returncode==0 else {'node':i,'rc':p.returncode}
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(node,range(8)))
print(json.dumps({'nodes':rows}))
'''

ANALYSIS=r'''
def analyze(ranks,bs):
 import statistics
 rows=[next(c for c in r['cases'] if c['bs']==bs) for r in ranks]
 assert len(rows)==64 and len({r['rank'] for r in rows})==64
 assert len({r['clock_reference'] for r in rows})==1
 assert all(r['correctness'] and r['timer_output_bitwise_equal'] for r in rows)
 critical=max(rows,key=lambda r:r['families']['KERNEL_TIMING']['last_us'])
 f=critical['families'];global_f={}
 for family in f:
  found=[r['families'][family] for r in rows if family in r['families']]
  global_f[family]={'first_us':min(x['first_us'] for x in found),'last_us':max(x['last_us'] for x in found),
    'max_lane_sum_us':max(x['max_lane_sum_us'] for x in found),'rank_median_max_lane_sum_us':statistics.median(x['max_lane_sum_us'] for x in found)}
 ready=global_f['AIV_COMBINE_WAIT']['last_us'];submit=global_f['AIV_COMBINE_URMA_SEND']['last_us'];reduced=global_f['AIV_REDUCE_ISSUE']['last_us']
 start=global_f['KERNEL_TIMING']['first_us'];end=global_f['KERNEL_TIMING']['last_us']
 compute_families=['AIC_GMM1_ISSUE','AIC_GMM2_ISSUE','AIC_SHARED_GMM1_ISSUE','AIC_SHARED_GMM2_ISSUE','AIV_GMM1_PROLOGUE_ISSUE','AIV_GMM2_PROLOGUE_ISSUE']
 compute_start=min(global_f[x]['first_us'] for x in compute_families if x in global_f)
 compute_end=max(global_f[x]['last_us'] for x in compute_families if x in global_f)
 return {'bs':bs,'ranks':64,'captures_per_rank':1,'warmups_timer1':10,'revision':'cb8f76b5e5bcb9dd8de8a424822c9acbc7a3a2a6','timer':1,'capacity':512,
  'correctness':True,'timer_output_bitwise_equal':True,'critical_rank':critical['rank'],'global_kernel_span_us':end-start,
  'rank_kernel_span_p50_us':statistics.median(r['families']['KERNEL_TIMING']['span_us'] for r in rows),
  'max_clock_error_bound_us':max(r['clock_error_bound_us'] for r in rows),'max_release_skew_us':max(r['release_skew_us'] for r in rows),
  'six_sections_us':{'metadata_global_envelope':global_f['AIV_METADATA']['last_us']-global_f['AIV_METADATA']['first_us'],
   'max_single_AIC_metadata_plus_gmm1_wait':max(r['worst_aic_wait']['both_us'] for r in rows),
   'compute_and_weight_issue_global_envelope':compute_end-compute_start,
   'last_routed_FIX_observed_to_last_URMA_submit':submit-ready,
   'last_URMA_submit_to_last_reduce_issue_end':reduced-submit,
   'last_reduce_issue_end_to_kernel_end':end-reduced},
  'boundaries_us_from_reference':{'kernel_start':start,'routed_FIX_last_observed':ready,'last_URMA_submit':submit,'last_reduce_issue_end':reduced,'kernel_end':end},
  'families_all_ranks':global_f,'critical_rank_families':f,'critical_rank_wait':critical['worst_aic_wait'],
  'interpretation':'Overlapping scalar issue/wait envelopes; not additive hardware stage times. FIX observed and reduce issue end are proxies, not exact publication timestamps.'}
'''

def load(name,path):
 spec=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m

def configure():
 resume=load('timer_resume',Path(__file__).resolve().parents[1]/'small_bs_opt/continue.py')
 runner=resume.configured_runner()
 runner.MATRIX[1]=[('pull4_timer1','pull4',runner.PULL4,{})]
 supervisor=runner.engine.SUPERVISOR
 assert supervisor.count("str(root/'worker.py')")==1
 runner.engine.SUPERVISOR=supervisor.replace("str(root/'worker.py')","str(root/'worker_timer1.py')")
 original=runner.jump_source
 def jump():
  s=original().replace("'sizes':[32,64,128,256,512]","'sizes':[32,64]")
  s=s.replace("'timeout':min(260,remaining)","'timeout':min(500,remaining)")
  s=s.replace('47100+BATCH*10+number','48200+BATCH*10+number')
  begin=s.index('   for j,bs in enumerate([32,64,128,256,512]):')
  finish=s.index("   report['state']='BATCH_COMPLETE'",begin)
  s=s[:begin]+"   for bs in [32,64]:report['results'].append(analyze(all_ranks,bs))\n"+s[finish:]
  return ANALYSIS+'\n'+s
 runner.jump_source=jump
 compile(jump(),'timer-jump','exec')
 return runner

def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
 args=json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))
 assert args['batch']==1 and args['run_id']=='pull4-timer1-e5b6781b-20261214-1'
 previous=json.loads((Path.cwd()/'small-bs-opt-run-batch4.json').read_text())
 assert previous['state']=='BATCH_COMPLETE' and all(n.get('rc')==0 and n.get('owned_remaining')==0 for w in previous['workers'] for n in w['nodes'])
 code='WORKER='+repr(WORKER)+'\n'+DEPLOY
 with tempfile.TemporaryFile() as stream:
  stream.write(code.encode());stream.seek(0)
  deployed=json.loads(run_jump(args,'python3 -',input_file=stream,timeout=45))
 expected=hashlib.sha256(WORKER.encode()).hexdigest()
 assert len(deployed['nodes'])==8 and all(n.get('sha256')==expected for n in deployed['nodes'])
 runner=configure();runner.main()

if __name__=='__main__':main()
