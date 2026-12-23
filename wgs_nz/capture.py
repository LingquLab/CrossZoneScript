"""Single-card W/G/S at the historical 48-block workload."""
import os,sys,json,ctypes,hashlib,csv,statistics,math,time,importlib.metadata
from decimal import Decimal
from pathlib import Path
from datetime import timedelta
out=Path(__file__).resolve().parent
device=int(sys.argv[1])
mode=sys.argv[2]
assert mode in ('single','split','cache','cursor','ahead')
assert 0<=device<8 and not sys.flags.optimize
os.environ.update(TASK_QUEUE_ENABLE='0',HCCL_NPU_SOCKET_PORT_RANGE='auto',ASCEND_WORK_PATH=str(out/'runtime'),ASCEND_CACHE_PATH=str(out/'cache'))
assert os.environ.get('ASCEND_LAUNCH_BLOCKING','0')!='1'
import torch,torch_npu
import torch.distributed as dist
torch.npu.set_device(device)
dist.init_process_group('hccl',init_method=(out/'single.store').as_uri(),rank=0,world_size=1,timeout=timedelta(seconds=180))
stream=torch.npu.current_stream()
lib=ctypes.CDLL(str(out/('bridge1.so' if mode=='single' else 'bridge0.so')))
lib.wgs_prepare.argtypes=[ctypes.c_char_p,ctypes.c_void_p]
lib.wgs_prepare.restype=ctypes.c_void_p
lib.wgs_submit30.argtypes=[ctypes.c_void_p]
lib.wgs_submit30.restype=None
lib.wgs_validate.argtypes=[ctypes.c_void_p]
lib.wgs_validate.restype=ctypes.c_int
ctx=lib.wgs_prepare(str(out/(mode+'.o')).encode(),stream.npu_stream)
assert ctx
reduction=torch.ones(128,device='npu',dtype=torch.float32)
padding=torch.ones((20000,30000),device='npu',dtype=torch.bfloat16)
padding_out=torch.empty_like(padding)
dist.all_reduce(reduction)
torch.exp(padding,out=padding_out)
torch.npu.synchronize()
meta=dict(mode=mode,rounds=1 if mode=='single' else 2,expert_visits=6 if mode=='single' else 12,rows_per_visit=1024 if mode=='single' else 512,lookahead=mode in ('cache','ahead'),frontier=mode in ('cursor','ahead'),dedicated_g0=mode in ('cursor','ahead'),contiguous_nz=mode in ('cache','ahead'),device=device,torch=torch.__version__,torch_npu=importlib.metadata.version('torch_npu'),actual_ranks=1,snapshot_only=True,
    tokens_per_rank=1024,H=5120,I=2304,local_experts=6,fixture_topk=1,shared_experts=0,balance='6 experts x 8 routed blocks x 128',B=50,
    resources=dict(G_AIC=32,W_AIV=16,S_AIV=18),dynamic_l2_evict=1,deferred_fix_publish=1,weights='v2 3+3 K160',inputs='historical zero FP8 E4M3 and FP4, UE8M0, alpha=0.5, BF16 Z, sparse nonzero functional epochs',
    host_dispatch_snapshot=True,real_dispatch_combine=False,kernel_instrumented=False,interior_sync=False,per_call_events=False,
    pre_window='one rank HCCL AllReduce then one torch.npu.synchronize',exp_calls=20,padding_shape=[20000,30000],padding_dtype='bfloat16',
    profiler='Level1',formal_calls=25,discarded_calls=5,workspace='30 independent intermediate and signal regions, shared X1/SF1, weights, Z',end_to_end_measured=False)
(out/'metadata.json').write_text(json.dumps(meta,indent=2))
experimental=torch_npu.profiler._ExperimentalConfig(profiler_level=torch_npu.profiler.ProfilerLevel.Level1,l2_cache=False,data_simplification=False)
with torch_npu.profiler.profile(schedule=torch_npu.profiler.schedule(wait=0,warmup=0,active=1,repeat=1,skip_first=0),activities=[torch_npu.profiler.ProfilerActivity.CPU,torch_npu.profiler.ProfilerActivity.NPU],record_shapes=False,profile_memory=False,with_stack=False,on_trace_ready=torch_npu.profiler.tensorboard_trace_handler(str(out/'profiler')),experimental_config=experimental):
    dist.all_reduce(reduction)
    torch.npu.synchronize()
    for _ in range(20):torch.exp(padding,out=padding_out)
    lib.wgs_submit30(ctx)
assert lib.wgs_validate(ctx)==0
dist.destroy_process_group()
from analyze import analyze
result=analyze(out)
result.update(metadata=meta,completion_signals_checked=30,functional_epochs=[1,2],final_capture_output_verified=True)
(out/'result.json').write_text(json.dumps(result,indent=2))
