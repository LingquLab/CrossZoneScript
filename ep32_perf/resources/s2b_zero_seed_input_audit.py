"""Initial correctness native-byte admission; no D2H in graph performance calls."""
import argparse,hashlib,json,os,runpy,sys
from pathlib import Path
from source_first_logical_inputs import SPECS,framed
from s2a_clock_observer import install
def expected_inputs(st, batch, seed):
 import struct
 for name,(dtype,shape,width) in list(SPECS.items()):SPECS[name]=(dtype,[batch,shape[1]],width)
 routes=st['make_routes'](16,batch,8,384,seed,'normal')
 assert all(len(row)==len(set(row))==8 for rows in routes for row in rows)
 # Fixed ST payload uses exact integers in [-8,15], all exactly representable
 # in BF16 and E4M3. Scalar encoding is independent of the native capture.
 def fp8_integer(value):
  sign=128 if value<0 else 0;n=abs(value)
  if n==0:return 0
  exponent=n.bit_length()-1
  return sign|((exponent+7)<<3)|((n-(1<<exponent))<<(3-exponent))
 codes={n:fp8_integer(n) for n in range(-8,16)}
 digest=hashlib.sha256()
 for rank in range(16):
  payload=bytearray()
  for token in range(batch):
   row=bytearray(codes[(rank*3+token*5+col)%17-8] for col in range(3584))
   row[:4]=bytes(codes[n] for n in [rank//16,rank%16,token//16,token%16]);payload.extend(row)
  indices=[expert for row in routes[rank] for expert in row]
  tensors={'indices':struct.pack('<'+'i'*len(indices),*indices),'input':bytes(payload),'scales':bytes.fromhex('7f7f7f7f')*(batch*28),'weights':struct.pack('<8f',*(n/32 for n in range(1,9)))*batch}
  for name in sorted(SPECS):digest.update(framed(rank,name,tensors[name]))
 return dict(seed=seed,num_tokens=batch,logical_sha256=digest.hexdigest(),route_sha256=hashlib.sha256(json.dumps(routes,separators=(',',':')).encode()).hexdigest())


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
    expected=json.loads((Path(audit)/'expected-inputs.json').read_text())
    assert (expected['seed'],expected['num_tokens'])==(args.seed,args.num_tokens)
    assert actual==expected['logical_sha256'],'Seed-aware actual native input hash mismatch'
    routes=st['make_routes'](16,args.num_tokens,8,384,args.seed,'normal');route_hash=hashlib.sha256(json.dumps(routes,separators=(',',':')).encode()).hexdigest()
    assert route_hash==expected['route_sha256']
    proof=dict(rank=rank,seed=args.seed,num_tokens=args.num_tokens,logical_sha256=actual,route_sha256=route_hash,shapes={n:v[1] for n,v in SPECS.items()},native_revision='f725dd93f3005b3a0a4ce14b3abe6e6595a38aa1',admission='initial correctness bytes only; no D2H in sampled graph')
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
 assert (args.num_max_tokens_per_rank,args.hidden,args.num_topk,args.num_experts,args.dtype,args.fp8_scale_dtype,args.route)==(256,3584,8,384,'fp8','int32','normal')
 assert args.seed in [1,2,3]
 Path(own.audit).mkdir(exist_ok=False);(Path(own.audit)/'expected-inputs.json').write_text(json.dumps(expected_inputs(st,args.num_tokens,args.seed),indent=2));st['configure_endpoints'](args,os.environ)
 import torch.multiprocessing as mp
 mp.spawn(worker,args=(args,str(Path(own.reference_script).resolve()),str(Path(own.audit).resolve())),nprocs=16,join=True)
if __name__=='__main__':main()
