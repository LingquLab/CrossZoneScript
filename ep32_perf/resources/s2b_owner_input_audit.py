"""Initial correctness native-byte admission; no D2H in graph performance calls."""
import argparse,hashlib,json,os,runpy,sys
from pathlib import Path
from source_first_logical_inputs import SPECS,framed
from s2a_clock_observer import install
EXPECTED='53c4d760eeed2dcb56bbc94748707b0907dd353539cf262bc428dabc82460de9'

def worker(rank,args,reference,audit):
 
 for name,(dtype,shape,width) in list(SPECS.items()):SPECS[name]=(dtype,[args.num_tokens,shape[1]],width)
 st=install(runpy.run_path(reference));helpers=runpy.run_path(str(Path(reference).with_name('test_dispatch.py')))
 import torch
 import torch_npu
 helpers['_import_installed_deep_ep']()
 from deep_ep._native import require_native
 native=require_native('same-input initial correctness admission');original=native.dispatch_low_latency;calls=0
 def checked(buffer,tensors,*launch):
  nonlocal calls
  if calls==0:
   def save():
    part=Path(audit)/('rank_%03d'%rank);part.mkdir(parents=True,exist_ok=False);record=dict(rank=rank,tensors={})
    for name,(dtype,shape,_) in SPECS.items():
     t=tensors[name];assert str(t.dtype)==dtype and list(t.shape)==shape and t.is_contiguous() and t.device.type=='npu',name
     data=t.detach().cpu().contiguous().view(torch.uint8).numpy().tobytes();(part/(name+'.bin')).write_bytes(data);record['tensors'][name]=dict(bytes=len(data),sha256=hashlib.sha256(data).hexdigest())
    (part/'native-inputs.json').write_text(json.dumps(record,indent=2))
   st['agree_check'](save,args,rank)
   def verify():
    digest=hashlib.sha256()
    for r in range(16):
     part=Path(audit)/('rank_%03d'%r);record=json.loads((part/'native-inputs.json').read_text())
     for name in sorted(SPECS):
      data=(part/(name+'.bin')).read_bytes();assert hashlib.sha256(data).hexdigest()==record['tensors'][name]['sha256'];digest.update(framed(r,name,data))
    actual=digest.hexdigest()
    assert actual=={32:EXPECTED,64:'9582fb21a08f91b784312faa1e47902307e61d246a47406c21ffc43625ae5c96',128:'e5091e775215a865c0c761c39ca992f9c4d95df7510aa9d255b56aeb5c473a57'}[args.num_tokens],'Owner actual native input hash mismatch'
    routes=st['make_routes'](16,args.num_tokens,8,384,0,'normal');route_hash=hashlib.sha256(json.dumps(routes,separators=(',',':')).encode()).hexdigest()
    assert route_hash=={32:'f659b94843708961e99922d5200b02a18625f28a7bab956baeae5e80edeb9601',64:'59e25b858f16b15922f6205b5d017f1fb7d1b1830b4272f81701b984fa0c1280',128:'5b7eae794d98eaba60e52aa787d05157f6e8964403af768f0f83aa510226767b'}[args.num_tokens]
    proof=dict(rank=rank,num_tokens=args.num_tokens,logical_sha256=actual,route_sha256=route_hash,shapes={n:v[1] for n,v in SPECS.items()},native_revision='2eadc911c8ec20d0a384b5ae7fe57b9ac7860659',admission='initial correctness bytes only; no D2H in sampled graph')
    (Path(audit)/('rank_%03d'%rank)/'admission.json').write_text(json.dumps(proof,indent=2))
   st['agree_check'](verify,args,rank)
  calls+=1
  return original(buffer,tensors,*launch)
 native.dispatch_low_latency=checked
 try:st['worker'](rank,args)
 finally:native.dispatch_low_latency=original

def main():
 p=argparse.ArgumentParser();p.add_argument('--reference-script',required=True);p.add_argument('--audit',required=True);own,remaining=p.parse_known_args();st=runpy.run_path(own.reference_script);args=st['parse_args'](remaining);world,_,local=st['launch_config'](args,os.environ);st['validate_args'](args,world)
 assert world==16 and args.num_processes==16 and args.num_nodes==1 and local is None
 assert args.clock_align and args.clock_align_mode=='graph' and not args.skip_perf_test and not args.skip_check and not args.ll_reference_profile
 assert args.num_tokens in [32,64,128]
 assert (args.num_max_tokens_per_rank,args.hidden,args.num_topk,args.num_experts,args.dtype,args.fp8_scale_dtype,args.seed,args.route)==(256,3584,8,384,'fp8','int32',0,'normal')
 Path(own.audit).mkdir(exist_ok=False);st['configure_endpoints'](args,os.environ)
 import torch.multiprocessing as mp
 mp.spawn(worker,args=(args,str(Path(own.reference_script).resolve()),str(Path(own.audit).resolve())),nprocs=16,join=True)
if __name__=='__main__':main()
