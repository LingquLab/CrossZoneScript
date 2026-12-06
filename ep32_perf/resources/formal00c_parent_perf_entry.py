"""Run same-pin Smooth ST/oracle; audit metadata only after each case, outside graph."""
import argparse,os,runpy,sys,json,hashlib
from pathlib import Path
from s2a_clock_observer import install

def worker(rank,args,reference):
 sys.path.insert(0,str(Path(reference).parent))
 st=install(runpy.run_path(reference));ns=st['worker'].__globals__;original=ns['comparison_metadata']
 def audited(case,world,m):
  meta=original(case,world,m)
  from ep16_smooth_reference import make_smooth
  table=make_smooth(case.smooth,case.num_experts,case.hidden)
  expected=hashlib.sha256(table.numpy().tobytes(order='C')).hexdigest();routes=st['make_routes'](world,case.num_tokens,case.num_topk,case.num_experts,case.seed,case.route)
  route=hashlib.sha256(json.dumps(routes,separators=(',',':')).encode()).hexdigest()
  assert meta['smooth_table_sha256']==expected and meta['route_sha256']==route
  d=Path(case.run_directory)/'smooth-input-audit';d.mkdir(exist_ok=True)
  (d/('rank_%03d.json'%rank)).write_text(json.dumps(dict(rank=rank,smooth=case.smooth,seed=case.seed,num_tokens=case.num_tokens,correctness_repeats=case.correctness_repeats,smooth_table_sha256=expected,route_sha256=route,source_revision='00c508b0af8eadf915a0bfab2f079c47d905ca83',test_revision='00c508b0af8eadf915a0bfab2f079c47d905ca83',evidence='Same-pin ST H2D-exact table and INT8/FP32scale-bit row oracle; metadata captured after full case, no sampled-graph IO'),indent=2))
  return meta
 ns['comparison_metadata']=audited
 st['worker'](rank,args)

def main():
 p=argparse.ArgumentParser();p.add_argument('--reference-script',required=True);own,rest=p.parse_known_args();reference=str(Path(own.reference_script).resolve());sys.path.insert(0,str(Path(reference).parent));st=runpy.run_path(reference);args=st['parse_args'](rest);world,_,local=st['launch_config'](args,os.environ);st['validate_args'](args,world)
 assert world==16 and args.num_processes==16 and local is None and args.num_nodes==1
 assert args.smooth=='expert' and args.num_tokens==32 and args.dtype=='bf16' and args.dispatch_only and not args.skip_perf_test and not args.skip_check and not args.ll_reference_profile
 assert args.clock_align and args.clock_align_mode=='graph' and args.correctness_repeats>=3
 assert args.num_tokens in [32,64,128] and (args.hidden,args.num_topk,args.num_experts,args.num_max_tokens_per_rank)==(3584,8,384,256)
 st['configure_endpoints'](args,os.environ)
 import torch.multiprocessing as mp
 mp.spawn(worker,args=(args,reference),nprocs=16,join=True)
if __name__=='__main__':main()
