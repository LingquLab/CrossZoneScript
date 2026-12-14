"""Capture EP64 baseline/default/deferred timelines on BS32,64,128 without changing kernels."""
import argparse,hashlib,importlib.util,json,shlex,sys,tempfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'mega_env'))
from pod_probe import run_jump
BASE='cb8f76b5e5bcb9dd8de8a424822c9acbc7a3a2a6'
CAND='0fd0efd747076001daa28d2f18e06c4a1af2224c'
RUN='startup-timer1-e5b6781b-20261214-1'
WORKER='"""One steady-state timer=1 capture per BS on a fixed baseline or candidate package."""\nimport argparse,json,os\nfrom pathlib import Path\nimport sys\n\ndef summarize(events, alignment, bs, rank):\n from collections import defaultdict\n offset=alignment[\'offset_cycles\'];origin=alignment[\'reference_cycle\']\n families=defaultdict(list);lanes=defaultdict(lambda:defaultdict(list))\n for event in events:\n  _,core,lane,family,index,start,end,*_=event\n  interval=((start+offset-origin)/1000,(end+offset-origin)/1000)\n  families[family].append(interval);lanes[(core,lane)][family].append(interval)\n def union(rows):\n  total=0;last=None\n  for start,end in sorted(rows):\n   total+=max(0,end-max(start,last if last is not None else start));last=max(end,last if last is not None else end)\n  return total\n result={}\n for family,rows in families.items():\n  result[family]={\'count\':len(rows),\'first_us\':min(a for a,b in rows),\'last_us\':max(b for a,b in rows),\n       \'span_us\':max(b for a,b in rows)-min(a for a,b in rows),\'union_us\':union(rows),\n       \'max_event_us\':max(b-a for a,b in rows),\'max_lane_sum_us\':max(sum(b-a for a,b in record.get(family,[])) for record in lanes.values())}\n waits=[]\n for (core,lane),record in lanes.items():\n  if lane==\'AIC\':waits.append({\'core\':core,\'metadata_us\':union(record.get(\'AIC_METADATA_WAIT\',[])),\n    \'gmm1_us\':union(record.get(\'AIC_GMM1_WAIT\',[])),\'both_us\':union(record.get(\'AIC_METADATA_WAIT\',[])+record.get(\'AIC_GMM1_WAIT\',[]))})\n required=[\'KERNEL_TIMING\',\'AIV_METADATA\',\'AIC_METADATA_WAIT\',\'AIC_GMM1_WAIT\',\'AIC_GMM1_ISSUE\',\'AIC_GMM2_ISSUE\',\n           \'AIV_GMM1_PROLOGUE_ISSUE\',\'AIV_GMM2_PROLOGUE_ISSUE\',\'AIV_COMBINE_WAIT\',\'AIV_COMBINE_URMA_SEND\',\n           \'AIV_REDUCE_ISSUE\',\'AIC_END_SYNC\',\'AIV_OUTPUT_SYNC\']\n assert all(f in result for f in required),\'MISSING_TRACE_FAMILY\'\n return {\'bs\':bs,\'rank\':rank,\'timer\':1,\'capacity\':512,\'clock_reference\':origin,\'offset_cycles\':offset,\n         \'clock_error_bound_us\':alignment[\'error_bound_cycles\']/1000,\'release_skew_us\':alignment[\'release_skew_cycles\']/1000,\n         \'families\':result,\'worst_aic_wait\':max(waits,key=lambda row:row[\'both_us\'])}\n\ndef worker(local_rank,cfg):\n source=Path(cfg[\'source\']);os.chdir(source);sys.path[:0]=[str(source),str(source/\'tests\')]\n import torch\n import torch_npu\n import torch.distributed as dist\n import deep_gemm\n from deep_gemm.testing.envs import init_dist\n from deep_gemm.mega.clock_align import ClockAlign\n from deep_gemm.mega.timer import allocate_timer,export_trace,_decode\n from test_mega_moe import MegaMoECase,check_output,check_correctness\n torch.set_num_threads(1)\n rank,world,group=init_dist(local_rank,8);assert world==64\n assert Path(deep_gemm.__file__).resolve().parent==source/\'deep_gemm\'\n assert (source.parent/\'revision.txt\').read_text().strip()==cfg[\'revision\']\n out=Path(cfg[\'data\'])/cfg[\'label\'];out.mkdir(parents=True,exist_ok=True)\n case=MegaMoECase(group,5120,2304,384,6,512,num_shared_experts=1,activation_clamp=7.,with_baseline=False,routing=\'balanced\')\n timer=allocate_timer(case.buffer.buffer.device)\n record={\'rank\':rank,\'revision\':cfg[\'revision\'],\'label\':cfg[\'label\'],\'cases\':[]}\n try:\n  deep_gemm._C.set_dry_run(True)\n  try:\n   for bs in cfg[\'sizes\']:\n    case.create_inputs(bs);case.run_fused(low_latency=True);case.run_fused(low_latency=True,timer=timer)\n  finally:deep_gemm._C.set_dry_run(False)\n  dist.barrier(group);align=ClockAlign(group,200000)\n  for bs in cfg[\'sizes\']:\n   case.create_inputs(bs);check_correctness(case,2,low_latency=True)\n   reference=case.y.cpu()\n   golden=Path(\'/dev/shm\')/(\'startup-opt-e5b6781b-20261214-1-node\'+str(rank//8))/\'golden-main\'/f\'bs{bs}_rank{rank:04d}_seed0.pt\'\n   expected=torch.load(golden,map_location=\'cpu\',weights_only=True)\n   check_output(reference,expected)\n   assert torch.equal(reference.view(torch.int16),expected.view(torch.int16)), \'BASELINE_OUTPUT_NOT_BITWISE_EQUAL\'\n   for _ in range(10):case.run_fused(low_latency=True,timer=timer)\n   torch.npu.synchronize();dist.barrier(group)\n   with align.launch(f\'{cfg["label"]}-bs{bs}\') as (alignment,release):\n    case.run_fused(low_latency=True,timer=timer,before_launch=release)\n   output=case.y.cpu();check_output(output,reference)\n   equal=torch.equal(output.view(torch.int16),reference.view(torch.int16));assert equal,\'TIMER_OUTPUT_CHANGED\'\n   raw=timer.cpu().numpy();protocol,events=_decode(raw,rank)\n   directory=out/f\'bs{bs}\';directory.mkdir(exist_ok=True)\n   export_trace(raw,directory,rank=rank,clock_alignment=alignment)\n   row=summarize(events,alignment,bs,rank);row.update(protocol=protocol,correctness=True,timer_output_bitwise_equal=equal,event_count=len(events),trace_dir=str(directory))\n   record[\'cases\'].append(row)\n   (out/f\'rank{rank:04d}.json\').write_text(json.dumps(record))\n   del raw,events\n   dist.barrier(group)\n finally:\n  case.destroy();dist.destroy_process_group()\n\ndef main():\n parser=argparse.ArgumentParser();parser.add_argument(\'config\');cfg=json.loads(Path(parser.parse_args().config).read_text())\n import torch.multiprocessing\n torch.multiprocessing.spawn(worker,args=(cfg,),nprocs=8)\n\nif __name__==\'__main__\':main()\n'
DEPLOY=r'''
import concurrent.futures,hashlib,json,os,shlex,subprocess
packages=[('pull4','cb8f76b5e5bcb9dd8de8a424822c9acbc7a3a2a6','6c29d64873da6a125a52ff070712b00a106d16fcd9b7193b2cb68d21cf81e8a1'),('startup','0fd0efd747076001daa28d2f18e06c4a1af2224c','d17de7add110126b5d79175d1d3dc0b40f0a719e02dd2b742a6a73ced91f8e46')]
CPU="""
import hashlib,json,os,pathlib
root=pathlib.Path(('/dev/shm/' if NODE==1 else '/workspace/')+'small-bs-opt-e5b6781b-node'+str(NODE))
v=os.statvfs(root);assert not(v.f_flag&os.ST_NOEXEC) and v.f_bavail*v.f_frsize>512*1024**2,'RUNTIME_FS_NOT_READY'
for kind,revision,sha in PACKAGES:
 source=root/(kind+'-'+revision[:7])/'src'
 assert (source.parent/'revision.txt').read_text().strip()==revision,'REVISION_MISMATCH'
 libs=list((source/'deep_gemm').glob('_C*.so'));assert len(libs)==1 and hashlib.sha256(libs[0].read_bytes()).hexdigest()==sha,'BINARY_MISMATCH'
for rank in range(NODE*8,NODE*8+8):
 for bs in [32,64,128]:
  p=pathlib.Path('/dev/shm')/('startup-opt-e5b6781b-20261214-1-node'+str(NODE))/'golden-main'/('bs'+str(bs)+'_rank'+format(rank,'04d')+'_seed0.pt')
  assert p.is_file(),'MISSING_BASELINE_REFERENCE'
compile(WORKER,'worker_startup_timer1.py','exec')
p=root/'worker_startup_timer1.py';p.write_text(WORKER)
print(json.dumps({'node':NODE,'worker_sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'packages_verified':True,'references_verified':True}))
"""
def node(i):
 code='NODE='+str(i)+'\nPACKAGES='+repr(packages)+'\nWORKER='+repr(WORKER)+'\n'+CPU
 command=shlex.join(['docker','exec','-i','deepep_test','/usr/local/python3.12.13/bin/python3','-'])
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@7.248.102.'+str(57+i),command],input=code,text=True,capture_output=True,timeout=35)
 if p.returncode==0:return json.loads(p.stdout)
 return {'node':i,'rc':p.returncode,'errors':[line[:200] for line in p.stderr.splitlines() if line.startswith(('AssertionError:','OSError:','FileNotFoundError:'))][-3:]}
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(node,range(8)))
print(json.dumps({'nodes':rows,'npu_started':False}))
'''
EXTRA_ANALYSIS=r'''
_base_analyze=analyze
def analyze(ranks,bs):
 import statistics
 result=_base_analyze(ranks,bs)
 rows=[next(c for c in rank['cases'] if c['bs']==bs) for rank in ranks]
 result['revision']=ranks[0]['revision'];result['label']=ranks[0]['label']
 assert len({r['revision'] for r in ranks})==1 and len({r['label'] for r in ranks})==1
 for family,key in [('AIV_REDUCE_ISSUE','reduce_issue_counts'),('AIV_COMBINE_CQE_WAIT','cqe_wait_counts')]:
  counts=[r['families'].get(family,{}).get('count',0) for r in rows]
  result[key]={'min':min(counts),'median':statistics.median(counts),'max':max(counts),'ranks_with_events':sum(c>0 for c in counts)}
 critical=next(r for r in rows if r['rank']==result['critical_rank']);families=critical['families']
 def last(name):return families.get(name,{}).get('last_us')
 result['critical_rank_boundaries_us']={key:last(family) for key,family in [('kernel_end','KERNEL_TIMING'),('routed_FIX_observed','AIV_COMBINE_WAIT'),('URMA_submit_end','AIV_COMBINE_URMA_SEND'),('shared_FIX_observed','AIV_SHARED_GMM2_WAIT'),('reduce_issue_end','AIV_REDUCE_ISSUE'),('CQE_wait_end','AIV_COMBINE_CQE_WAIT')]}
 return result
'''
def load(name,path):
 spec=importlib.util.spec_from_file_location(name,path);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module
def configure():
 old=load('original_timer_capture',Path(__file__).resolve().parents[1]/'pull4_timer/capture.py')
 runner=old.configure()
 runner.MATRIX[1]=[('pull4_timer1','pull4',BASE,{}),('startup_timer1','startup',CAND,{}),('defer64_timer1','startup',CAND,{'DG_DEFER_FINAL_CQE':'64'})]
 supervisor=runner.engine.SUPERVISOR;needle="str(root/'worker_timer1.py')";assert supervisor.count(needle)==1
 runner.engine.SUPERVISOR=supervisor.replace(needle,"str(root/'worker_startup_timer1.py')")
 original=runner.jump_source
 def jump():
  source=original();assert source.count('for family in f:')==1
  source=source.replace('for family in f:',"for family in sorted({family for r in rows for family in r['families']}):")
  assert source.count("report={'batch':BATCH")==1
  source=source.replace("report={'batch':BATCH",EXTRA_ANALYSIS+"\nreport={'batch':BATCH",1)
  source=source.replace("'sizes':[32,64]","'sizes':[32,64,128]")
  source=source.replace('for bs in [32,64]:report', 'for bs in [32,64,128]:report')
  source=source.replace('48200+BATCH*10+number','49500+BATCH*10+number')
  compile(source,'startup-timer-controller','exec');return source
 runner.jump_source=jump;compile(jump(),'startup-timer-controller','exec');return runner

def compact(result):
 out={key:value for key,value in result.items() if key!='results'};out['results']=[]
 families=['AIV_METADATA','AIC_METADATA_WAIT','AIC_GMM1_WAIT','AIV_DISPATCH_BLOCK','AIV_DISPATCH_WAIT','AIV_DISPATCH_SYNC','AIC_GMM1_ISSUE','AIC_GMM2_ISSUE','AIV_GMM1_PROLOGUE_ISSUE','AIV_GMM2_PROLOGUE_ISSUE','AIV_FINAL_REDUCE_POLL','AIV_REDUCE_ISSUE','AIV_COMBINE_CQE_WAIT','AIC_END_SYNC','AIV_OUTPUT_SYNC']
 for row in result['results']:
  keep={k:v for k,v in row.items() if k not in ['families_all_ranks','critical_rank_families']}
  keep['families_all_ranks']={name:row['families_all_ranks'][name] for name in families if name in row['families_all_ranks']}
  keep['critical_rank_families']={name:row['critical_rank_families'][name] for name in ['AIV_METADATA','AIC_METADATA_WAIT','AIC_GMM1_WAIT','AIV_DISPATCH_BLOCK','AIV_COMBINE_CQE_WAIT','AIV_REDUCE_ISSUE','AIC_END_SYNC','AIV_OUTPUT_SYNC'] if name in row['critical_rank_families']}
  out['results'].append(keep)
 return out

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
 args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
 assert args['batch']==1 and args['run_id']==RUN
 previous=json.loads((Path.cwd()/'small-bs-opt-run-batch2.json').read_text())
 assert previous['run_id']=='startup-opt-e5b6781b-20261214-1' and previous['state']=='BATCH_COMPLETE'
 assert all(n.get('rc')==0 and n.get('owned_remaining')==0 for w in previous['workers'] for n in w['nodes'])
 with tempfile.TemporaryFile() as f:
  f.write(('WORKER='+repr(WORKER)+'\n'+DEPLOY).encode());f.seek(0)
  deployment=json.loads(run_jump(args,'python3 -',input_file=f,timeout=55))
 (Path.cwd()/'startup-opt-timer1-deploy.json').write_text(json.dumps(deployment))
 sha=hashlib.sha256(WORKER.encode()).hexdigest()
 if not(len(deployment['nodes'])==8 and all(n.get('worker_sha256')==sha and n.get('packages_verified') and n.get('references_verified') for n in deployment['nodes'])):
  print(json.dumps(deployment));raise SystemExit(1)
 runner=configure()
 code='BATCH=1\nRUN_ID='+repr(RUN)+'\nNPU_SOURCE='+repr(runner.engine.NPU_SOURCE)+'\nSUPERVISOR='+repr(runner.engine.SUPERVISOR)+'\nHOST='+repr(runner.engine.HOST)+'\nCOLLECT='+repr(runner.engine.COLLECT)+'\n'+runner.jump_source()
 command=shlex.join(['env','MEGAMOE_CONTROLLER_RUN_ID='+RUN,'MEGAMOE_CONTROLLER_BATCH=1','python3','-'])
 with tempfile.TemporaryFile() as f:
  f.write(code.encode());f.seek(0)
  result=json.loads(run_jump(args,command,input_file=f,timeout=4500))
 (Path.cwd()/'startup-opt-timer1-full.json').write_text(json.dumps(result))
 output=compact(result);encoded=json.dumps(output,separators=(',',':'))
 if len(encoded.encode())>60000:
  for row in output['results']:row.pop('critical_rank_families',None)
  encoded=json.dumps(output,separators=(',',':'))
 assert len(encoded.encode())<60000,'COMPACT_TIMER_OUTPUT_TOO_LARGE'
 (Path.cwd()/'startup-opt-timer1-summary.json').write_text(encoded)
 print(encoded)
 if result['state'] not in ['BATCH_COMPLETE','WAITING_IDLE_WINDOW_ENDED','FRESH_GATE_NOT_IDLE']:raise SystemExit(1)
if __name__=='__main__':main()
