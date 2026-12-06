"""Audit the first actual native call only; no D2H or audit IO in sampled graphs."""
import argparse,os,sys,runpy,json,hashlib
from pathlib import Path
from c939_matrix_inputs import expected,specs,frame,REV,ROUTES,TABLES
from s2a_clock_observer import install

def worker(rank,args,reference,audit,mode):
 sys.path.insert(0,str(Path(reference).parent));st=install(runpy.run_path(reference));helper=runpy.run_path(str(Path(reference).with_name('test_dispatch.py')))
 import torch,torch_npu
 helper['_import_installed_deep_ep']()
 from deep_ep._native import require_native
 native=require_native('frozen c939 matrix native input identity');original=native.dispatch_low_latency;calls=0
 routes=st['make_routes'](16,args.num_tokens,8,384,0,'normal');schema=specs(args.num_tokens,mode);want=expected(rank,args.num_tokens,mode,routes)
 def checked(buffer,tensors,*launch):
  nonlocal calls
  if calls==0:
   def verify():
    record=dict(rank=rank,mode=mode,B=args.num_tokens,source_revision=REV,test_revision=REV,route_sha256=ROUTES[args.num_tokens],smooth_table_sha256=TABLES.get(mode),tensors={})
    digest=hashlib.sha256()
    for name in sorted(schema):
     dtype,shape=schema[name];x=tensors[name];assert str(x.dtype)==dtype and list(x.shape)==shape and x.device.type=='npu' and x.is_contiguous(),name
     raw=x.detach().cpu().contiguous().view(torch.uint8).numpy().tobytes();assert raw==want[name],'Actual native bytes mismatch: '+name
     record['tensors'][name]=dict(dtype=dtype,shape=shape,bytes=len(raw),sha256=hashlib.sha256(raw).hexdigest());digest.update(frame(rank,name,raw,schema[name]))
    record['native_logical_sha256']=digest.hexdigest();fixed=json.loads(Path(__file__).with_name('c939_matrix_expected.json').read_text())[str(args.num_tokens)+'-'+mode];assert record['native_logical_sha256']==fixed['rank_hashes'][rank];record['expected_logical_sha256']=hashlib.sha256(b''.join(frame(rank,n,want[n],schema[n]) for n in sorted(schema))).hexdigest()
    d=Path(audit);(d/('rank_%03d.json'%rank)).write_text(json.dumps(record,indent=2))
   st['agree_check'](verify,args,rank)
  calls+=1
  return original(buffer,tensors,*launch)
 native.dispatch_low_latency=checked
 try:st['worker'](rank,args)
 finally:native.dispatch_low_latency=original

def main():
 p=argparse.ArgumentParser();p.add_argument('--reference-script',required=True);p.add_argument('--audit',required=True);p.add_argument('--matrix-mode',choices=['mxfp8','shared','expert'],required=True);own,rest=p.parse_known_args()
 reference=str(Path(own.reference_script).resolve());sys.path.insert(0,str(Path(reference).parent));st=runpy.run_path(reference);args=st['parse_args'](rest);world,_,local=st['launch_config'](args,os.environ);st['validate_args'](args,world)
 assert world==16 and args.num_processes==16 and args.num_nodes==1 and local is None
 assert args.num_tokens in [32,64,128] and args.seed==0 and args.route=='normal' and args.fp8_scale_dtype=='int32'
 assert (args.hidden,args.num_experts,args.num_topk,args.num_max_tokens_per_rank)==(3584,384,8,256)
 assert args.dtype==('fp8' if own.matrix_mode=='mxfp8' else 'bf16') and args.smooth==(None if own.matrix_mode=='mxfp8' else own.matrix_mode)
 assert args.clock_align and args.clock_align_mode=='graph' and args.correctness_repeats==3 and not args.skip_check and not args.skip_perf_test and not args.ll_reference_profile
 Path(own.audit).mkdir(parents=True,exist_ok=False);st['configure_endpoints'](args,os.environ)
 import torch.multiprocessing as mp
 mp.spawn(worker,args=(args,reference,str(Path(own.audit).resolve()),own.matrix_mode),nprocs=16,join=True)
if __name__=='__main__':main()
