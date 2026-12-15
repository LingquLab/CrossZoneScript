"""EP64 preparation-only smoke, without candidate kernel or performance capture."""
from datetime import timedelta
from pathlib import Path
import faulthandler,json,os,sys
import torch,torch_npu
import torch.distributed as dist
root=Path(os.environ['MEGAMOE_RUN_ROOT']);runtime=Path(os.environ['MEGAMOE_RUNTIME_ROOT'])
sys.path[:0]=[str(runtime/'runtime/source'),str(runtime/'runtime/source/tests')]
rank=int(os.environ['RANK']);local=int(os.environ['LOCAL_RANK'])
torch.npu.set_device(local)
dist.init_process_group('hccl',timeout=timedelta(seconds=450),device_id=torch.device(f'npu:{local}'))
assert dist.get_world_size()==64
faulthandler.enable();faulthandler.dump_traceback_later(90,repeat=True)
def stage(name):print(json.dumps(dict(rank=rank,pid=os.getpid(),stage=name)),flush=True)
stage('allreduce_begin')
x=torch.ones(1,dtype=torch.float32,device=f'npu:{local}')
dist.all_reduce(x);torch.npu.synchronize();assert x.item()==64
stage('allreduce_pass')
import deep_gemm as dg
stage('native_symmbuffer_begin')
native=dg.SymmBuffer(dist.group.WORLD,384,256,6,5120,2304,num_shared_experts=1)
torch.npu.synchronize();stage('native_symmbuffer_pass')
stage('dispatch_symmbuffer_begin')
candidate=dg.SymmBuffer(dist.group.WORLD,384,256,6,5120,2304,num_shared_experts=1,dispatch_urma_write=True)
torch.npu.synchronize();stage('dispatch_symmbuffer_pass')
stage('allpeer_urma_prepare_begin')
candidate.prepare_combine_urma([r//8 for r in range(64)])
torch.npu.synchronize();stage('allpeer_urma_prepare_pass')
(root/'results').mkdir(exist_ok=True)
(root/'results'/f'rank{rank:04d}-init.json').write_text(json.dumps(dict(rank=rank,status='PASS',native_symmbuffer=True,dispatch_symmbuffer=True,allpeer_channel_prepare=True)))
faulthandler.cancel_dump_traceback_later()
dist.barrier();dist.destroy_process_group()
