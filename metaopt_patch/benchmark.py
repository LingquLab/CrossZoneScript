"""Queued EP64 metadata timing; correctness and readback stay outside capture."""
import argparse
import datetime
import json
from pathlib import Path
import sys

import torch
import torch.distributed as dist
import torch.multiprocessing as mp
import torch_npu


def host_join(store, label, rank, world):
    store.set(f'{label}_{rank}', '1')
    store.wait([f'{label}_{value}' for value in range(world)], datetime.timedelta(seconds=600))


def validate(case, options, rank, check_output, timer):
    """Compare the patch with saved original outputs before the timing window."""
    base = options.reference_dir/f'low{options.low_latency}'
    base.mkdir(parents=True, exist_ok=True)
    routes = case.buffer.topk_idx[:1024]
    original = routes.clone()
    rows = []
    for label in ('valid_routes', 'ignored_routes', 'all_routes_ignored'):
        routes.copy_(original)
        if label == 'ignored_routes':
            routes.view(-1)[::13] = -1
        elif label == 'all_routes_ignored':
            routes.fill_(-1)
        flat = routes.reshape(-1)
        valid = flat[flat >= 0]
        expected = torch.zeros(384, dtype=torch.int32, device=case.y.device)
        expected.scatter_add_(0, valid, torch.ones_like(valid, dtype=torch.int32))
        dist.all_reduce(expected, group=case.buffer.group)
        timer.zero_()  # Preparation only; correctness also uses timer-on.
        case.run_fused(low_latency=False, timer=timer)
        actual = case.y.cpu()
        counts = case.buffer.expert_recv_count.sum(dim=0).cpu()
        assert torch.equal(counts, expected.reshape(64, -1)[rank].cpu()), label
        assert torch.isfinite(actual).all().item(), label
        path = base/f'rank_{rank:03d}_{label}.pt'
        if options.arm == 'historical' and not path.exists():
            torch.save(dict(output=actual, counts=counts), path)
            rows.append(dict(case=label,reference_created=True,counts_equal=True,finite=True))
        else:
            reference = torch.load(path, map_location='cpu', weights_only=True)
            check_output(actual, reference['output'])
            assert torch.equal(counts, reference['counts']), label
            rows.append(dict(case=label,reference_created=False,counts_equal=True,finite=True,
                bitwise_equal=torch.equal(actual, reference['output']),
                max_abs_error=(actual.float()-reference['output'].float()).abs().max().item()))
    routes.copy_(original)
    return rows


def profile_queued(case, directory, padding, exp_output, sync_value, timers, low_latency):
    # Everything measured is submitted here. No per-call reset, wait or readback.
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
                case.run_fused(low_latency=low_latency, timer=timers[index])
        # Profiler drains/exports only after the last submission.


def fixed_timer_snapshot(timers, protocol):
    # This executes only after the profiler has exported the complete window.
    # Save raw clocks for all96 lanes and all30 calls, including discarded calls.
    rows = []
    width = len(protocol.FIXED_NAMES)*2
    for timer in timers:
        matrix = timer[:protocol.N_TIMING_COUNTER].view(protocol.N_CORE_COUNT, protocol.COUNTERS_PER_CORE)
        rows.append(torch.cat((matrix[:, :width], matrix[:, protocol.VERSION_OFFSET:protocol.VERSION_OFFSET+1]), dim=1))
    data = torch.stack(rows).cpu().tolist()
    assert len(data) == 30
    for call in data:
        assert len(call) == 96
        for lane in call:
            assert lane[-1] == 3 and 0 < lane[0] <= lane[1]
        for core in range(32):
            lane = call[core*3+1]
            assert lane[0] <= lane[2] <= lane[3] <= lane[1]
    return dict(timer_protocol=3,cycles_per_us=protocol.CYCLES_PER_US,
        fixed_names=protocol.FIXED_NAMES,version_last_column=True,calls=data,
        cross_rank_clocks_aligned=False,readback_after_profiler_export=True)


def worker(local, options):
    import deep_gemm
    from deep_gemm.mega import timer as protocol
    from deep_gemm.testing.envs import init_dist
    rank, world, group = init_dist(local, 8)
    assert world == 64
    store = dist.distributed_c10d._get_default_store()
    context = torch.zeros(1, dtype=torch.float32, device=f'npu:{local}')
    host_join(store, 'context_ready', rank, world)
    dist.all_reduce(context, group=group)
    torch.npu.synchronize()  # Preparation fence before SymmBuffer channel creation.
    sys.path.insert(0, '/deepep-test/timer-src/main-timer/tests')
    from test_mega_moe import MegaMoECase, check_output
    case = MegaMoECase(group,5120,2304,384,6,1024,num_shared_experts=1,
                      activation_clamp=10,with_baseline=False,routing='balanced')
    case.create_inputs(1024)
    # Preallocate every independent buffer; all30 views remain alive throughout.
    timer_storage = torch.zeros((30, protocol.TOTAL_BUFFER_SIZE), dtype=torch.int64, device=case.y.device)
    timers = tuple(timer_storage.unbind(0))
    if local == 0:
        deep_gemm._C.set_dry_run(True)
        try:
            case.run_fused(low_latency=False,timer=timers[0])
        finally:
            deep_gemm._C.set_dry_run(False)
    host_join(store,'jit_compiled',rank,world)
    validation = validate(case, options, rank, check_output, timers[0])
    timers[0].zero_()
    case.run_fused(low_latency=False,timer=timers[0])
    timers[0].zero_()  # Preparation only; never clear a buffer in the window.
    padding = torch.full((20000,30000),0.125,dtype=torch.float32,device='npu')
    exp_output = torch.empty_like(padding)
    sync_value = torch.ones(128,dtype=torch.float32,device='npu')
    directory = options.output_dir/f'rank_{rank:03d}'
    directory.mkdir(parents=True,exist_ok=False)
    host_join(store,'all_prepared',rank,world)
    profile_queued(case,directory,padding,exp_output,sync_value,timers,bool(options.low_latency))
    snapshot = fixed_timer_snapshot(timers,protocol)
    (directory/'timer-fixed.json').write_text(json.dumps(snapshot))
    metadata = dict(rank=rank,world=world,arm=options.arm,block=options.block,
        installed_package=deep_gemm.__file__,kernel_timer_enabled=True,metadata_allgather=False,
        config=dict(ep=64,bs=1024,topk=6,experts=384,hidden=5120,intermediate_hidden=2304,
            shared=1,routing='balanced',low_latency=bool(options.low_latency),activation_clamp=10,rms_norm=False),
        capture_calls=30,discarded_calls=5,retained_calls=25,padding_shape=[20000,30000],
        padding_dtype='float32',padding_exp_calls=20,explicit_syncs_in_profile=1,per_call_syncs=0,
        measurement_buffers_preallocated=30,timer_bytes_per_call=protocol.TOTAL_BUFFER_SIZE*8,
        timer_readback_after_profiler_export=True,capture_sequence='AllReduce -> synchronize -> exp20 -> MegaMoE30',
        validation=validation)
    (directory/'capture-metadata.json').write_text(json.dumps(metadata,indent=2))
    _keepalive.extend((case,timer_storage,timers,padding,exp_output,sync_value,context))
    print(json.dumps(dict(rank=rank,capture_complete=True,arm=options.arm,block=options.block)),flush=True)


_keepalive=[]
if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--arm',choices=('historical','patched'),required=True)
    parser.add_argument('--block',type=int,required=True)
    parser.add_argument('--low-latency',type=int,choices=(0,),required=True)
    parser.add_argument('--output-dir',type=Path,required=True)
    parser.add_argument('--reference-dir',type=Path,required=True)
    options=parser.parse_args()
    mp.spawn(worker,args=(options,),nprocs=8)
    print('QUEUED_METAOPT_CAPTURE_OK',flush=True)
