"""EP64 queued MegaMoE capture: one fence, 20 exp paddings, 30 calls, keep last25."""
import argparse
import datetime
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys

import torch
import torch.distributed as dist
import torch.multiprocessing as mp
import torch_npu


def host_join(store, label, rank, world):
    store.set(f'{label}_{rank}', '1')
    store.wait([f'{label}_{value}' for value in range(world)], datetime.timedelta(seconds=600))


def profile_queued(case, directory, padding, exp_output, sync_value):
    # This is the complete measured submission sequence. Do not insert GPU readback,
    # per-call events, waits, buffer allocation/clearing, or profiler.step().
    with torch_npu.profiler.profile(
        activities=[torch_npu.profiler.ProfilerActivity.CPU, torch_npu.profiler.ProfilerActivity.NPU],
        schedule=torch_npu.profiler.schedule(wait=0, warmup=0, active=1, repeat=1, skip_first=0),
        on_trace_ready=torch_npu.profiler.tensorboard_trace_handler(str(directory)),
        record_shapes=False, profile_memory=False, with_stack=False, with_flops=False, with_modules=False,
        experimental_config=torch_npu.profiler._ExperimentalConfig(
            aic_metrics=torch_npu.profiler.AiCMetrics.PipeUtilization,
            profiler_level=torch_npu.profiler.ProfilerLevel.Level1,
            l2_cache=False, data_simplification=False),
    ):
        dist.all_reduce(sync_value, group=case.buffer.group)
        torch.npu.synchronize()
        for _ in range(20):
            torch.exp(padding, out=exp_output)
        for index in range(30):
            with torch.profiler.record_function(f'megamoe_queued_{index:02d}'):
                case.run_fused(low_latency=True, timer=None)
        # Profiler stop/export occurs only after all30 calls have been submitted.


def worker(local, options):
    import deep_gemm
    from deep_gemm.testing.envs import init_dist
    rank, world, group = init_dist(local, 8)
    assert world == 64
    store = dist.distributed_c10d._get_default_store()
    context = torch.zeros(1, dtype=torch.float32, device=f'npu:{local}')
    host_join(store, 'context_ready', rank, world)
    # Preparation only: create HCCL's communicator before SymmBuffer's AIV channels.
    dist.all_reduce(context, group=group)
    # Preparation fence: finish first collective/channel initialization before
    # SymmBuffer starts a second channel exchange. This is outside profiling.
    torch.npu.synchronize()
    sys.path.insert(0, '/deepep-test/timer-src/main-timer/tests')
    from test_mega_moe import MegaMoECase
    case = MegaMoECase(group, 5120, 2304, 384, 6, 1024, num_shared_experts=1,
                      activation_clamp=10, with_baseline=False, routing='balanced')
    case.create_inputs(1024)
    if local == 0:
        deep_gemm._C.set_dry_run(True)
        try:
            case.run_fused(low_latency=True, timer=None)
        finally:
            deep_gemm._C.set_dry_run(False)
    host_join(store, 'jit_compiled', rank, world)
    # Load and execute once in preparation; excluded from the profiler capture.
    case.run_fused(low_latency=True, timer=None)
    padding = torch.full((20000, 30000), 0.125, dtype=torch.float32, device='npu')
    exp_output = torch.empty_like(padding)
    sync_value = torch.ones(128, dtype=torch.float32, device='npu')
    directory = options.output_dir / f'rank_{rank:03d}'
    directory.mkdir(parents=True, exist_ok=False)
    host_join(store, 'inputs_and_jit_prepared', rank, world)
    profile_queued(case, directory, padding, exp_output, sync_value)
    metadata = dict(rank=rank, world=world, arm=options.arm, block=options.block,
        installed_package=deep_gemm.__file__, kernel_timer_enabled=False, metadata_allgather=False,
        config=dict(ep=64,bs=1024,topk=6,experts=384,hidden=5120,intermediate_hidden=2304,
                    shared=1,routing='balanced',low_latency=True,activation_clamp=10,rms_norm=False),
        preparation_calls=1, capture_calls=30, discarded_calls=5, retained_calls=25,
        padding_shape=[20000,30000],padding_dtype='float32',padding_exp_calls=20,
        explicit_syncs_in_profile=1, per_call_syncs=0,
        capture_sequence='AllReduce -> synchronize -> exp20 -> MegaMoE30',
        reference_sha256='6c2e57b02e854ffeec2e57e23c4381a149a798f14cb0d5ac2b3cd8e0ed8481d0')
    (directory/'capture-metadata.json').write_text(json.dumps(metadata,indent=2))
    # Keep storage alive until after profiler export. No output readback or cleanup
    # collective is needed for this performance-only experiment.
    _keepalive.extend((case,padding,exp_output,sync_value,context))
    print(json.dumps(dict(rank=rank,capture_complete=True,arm=options.arm,block=options.block)),flush=True)


_keepalive=[]
if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--arm',choices=('historical','current'),required=True)
    parser.add_argument('--block',type=int,required=True)
    parser.add_argument('--output-dir',type=Path,required=True)
    options=parser.parse_args()
    mp.spawn(worker,args=(options,),nprocs=8)
    print('QUEUED_MEGA_MOE_CAPTURE_OK',flush=True)
