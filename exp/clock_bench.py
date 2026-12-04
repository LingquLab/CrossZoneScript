"""用 PR 原始 ClockAlign 测量 EP64 校准与放行开销；不运行 MoE。"""
import argparse
import datetime
import gc
import json
import os
from pathlib import Path
import signal
import time
import traceback


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-id', required=True, help='本轮唯一 ID，无默认值')
    parser.add_argument('--output', type=Path, required=True, help='本机原始结果目录')
    parser.add_argument('--warmup', type=int, default=3, help='正式阶段预热次数，默认 3')
    parser.add_argument('--iterations', type=int, default=20, help='正式次数，默认 20')
    parser.add_argument('--lead-us', type=int, default=200000, help='原始 API 的放行提前量，默认 200000 us')
    parser.add_argument('--device-cxx-standard', choices=('c++20', 'c++17'), default='c++20',
                        help='设备 JIT 标准，默认 c++20；c++17 用于已验证的 CANN 9.2 编译兼容配置')
    args = parser.parse_args()
    assert args.warmup >= 0 and args.iterations > 0 and 1000 <= args.lead_us <= 10000000
    rank, local = int(os.environ['RANK']), int(os.environ['LOCAL_RANK'])
    world = int(os.environ['WORLD_SIZE'])
    assert world == 64 and 0 <= local < 8
    args.output.mkdir(parents=True, exist_ok=True)
    path = args.output / ('rank-' + str(rank) + '.json')
    assert not path.exists(), 'existing_rank_result_no_replay'
    result = dict(status='failed', rank=rank, local_rank=local, world=world, run_id=args.run_id,
                  stage='import', samples=[], cleanup={},
                  context=dict(total_bs=256, tokens_per_rank=4, hidden=5120, experts=384, topk=6,
                               dtype='bfloat16', moe_executed=False, input_used_by_clock=False))
    torch = dist = align = x = routing = None
    initialized = False
    device_selected = False

    def checkpoint():
        path.write_text(json.dumps(result), encoding='utf-8')

    def interrupted(signum, frame):
        raise InterruptedError('owned_benchmark_signal_' + str(signum))

    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGINT, interrupted)
    try:
        import torch
        import torch_npu
        import torch.distributed as dist
        from exp_clock_pr1 import _C
        from exp_clock_pr1.mega.clock_align import ClockAlign, estimate_offset
        torch.npu.set_device(local)
        device_selected = True
        result['stage'] = 'init_process_group'
        checkpoint()
        dist.init_process_group(backend='hccl', timeout=datetime.timedelta(seconds=120),
                                device_id=torch.device('npu', local))
        initialized = True
        group = dist.distributed_c10d._get_default_group()
        device = torch.device('npu', local)
        # BF16 case 输入驻留在设备上，但时钟算子不读取它，也不执行专家计算。
        x = torch.full((4, 5120), rank + 1, dtype=torch.bfloat16, device=device)
        routing = ((torch.arange(24, device=device, dtype=torch.int64) + rank * 24) % 384).view(4, 6)
        result['stage'] = 'construct_clock_align_and_jit'
        checkpoint()
        start = time.perf_counter_ns()
        if args.device_cxx_standard == 'c++17':
            _C._clock_benchmark_device_cxx17()
        result['device_cxx_standard'] = args.device_cxx_standard
        align = ClockAlign(group, args.lead_us)
        torch.npu.synchronize()
        result['cold_setup_host_us'] = (time.perf_counter_ns() - start) / 1000
        result.update(mailbox_bytes=int(_C._clock_align_mailbox_bytes), samples_per_calibration=int(_C._clock_align_samples),
                      input_bytes=int(x.numel() * x.element_size()), mailbox_allocation_bytes=int(align.mailboxes.buffer.numel()))
        checkpoint()

        def iteration(mode, phase, index):
            row = dict(mode=mode, phase=phase, iteration=index)
            result['stage'] = mode + ':' + phase + ':' + str(index)
            checkpoint()
            if mode == 'complete_api':
                start = time.perf_counter_ns()
                with align.launch('clock-microbenchmark-' + phase) as info:
                    pass
                row['host_complete_us'] = (time.perf_counter_ns() - start) / 1000
                row['alignment'] = dict(info)
            else:
                align.mailboxes.buffer.zero_()
                align.samples.zero_()
                torch.npu.synchronize()
                dist.barrier(group)
                torch.npu.synchronize()
                begin = torch.npu.Event(enable_timing=True)
                end = torch.npu.Event(enable_timing=True)
                begin.record()
                start = time.perf_counter_ns()
                if mode == 'calibration':
                    _C._clock_align_sample(align.mailboxes, rank, align.samples)
                else:
                    _C._clock_align_sleep_until(0, align.release)
                submitted = time.perf_counter_ns()
                end.record()
                end.synchronize()
                row.update(device_event_us=float(begin.elapsed_time(end)) * 1000,
                           host_submit_us=(submitted - start) / 1000,
                           host_until_complete_us=(time.perf_counter_ns() - start) / 1000)
                if mode == 'calibration':
                    raw = align.samples.cpu().tolist()
                    model = estimate_offset(raw)
                    valid = align._gather((int(model is not None),))
                    assert all(item[0] == 1 for item in valid), 'invalid_clock_calibration'
                    row.update(raw_clock_samples=raw, offset_cycles=int(model[0]), error_bound_cycles=int(model[1]))
                else:
                    entered, released = align.release.cpu().tolist()
                    assert entered > 0 and released == entered, 'invalid_zero_deadline_baseline'
                    row.update(entered_cycle=entered, released_cycle=released)
            result['samples'].append(row)
            checkpoint()

        # 小样本验证包括默认 lead 的完整 API；通过后才进入正式采样。
        for mode in ('zero_deadline', 'calibration', 'complete_api'):
            iteration(mode, 'smoke', 0)
        for mode in ('zero_deadline', 'calibration', 'complete_api'):
            for index in range(args.warmup):
                iteration(mode, 'warmup', index)
            for index in range(args.iterations):
                iteration(mode, 'measured', index)
        assert bool(torch.all(x == rank + 1).item()), 'bf16_context_input_modified'
        result.update(status='passed', stage='completed', warmup=args.warmup, iterations=args.iterations,
                      lead_us=args.lead_us, bf16_context_unchanged=True)
    except BaseException as exc:
        result.update(status='failed', error_type=type(exc).__name__, error=str(exc)[:420])
        traceback.print_exc()
    finally:
        # PR 的 HCCL 注册池为进程生命周期；这里只归还 lease，再销毁通信组并退出进程。
        if torch is not None and device_selected:
            try:
                torch.npu.synchronize()
                result['cleanup']['device_synchronized'] = True
            except BaseException as exc:
                result['cleanup']['synchronize_error'] = type(exc).__name__
            try:
                align = x = routing = None
                gc.collect()
                result['cleanup']['python_owners_released'] = True
            except BaseException as exc:
                result['cleanup']['release_error'] = type(exc).__name__
        if initialized:
            try:
                dist.destroy_process_group()
                result['cleanup']['process_group_destroyed'] = True
            except BaseException as exc:
                result['cleanup']['group_destroy_error'] = type(exc).__name__
        result['cleanup']['registration_pool_lifetime'] = 'process'
        required = ('device_synchronized', 'python_owners_released', 'process_group_destroyed')
        result['cleanup_completed'] = all(result['cleanup'].get(k) is True for k in required)
        if not result['cleanup_completed']:
            result['status'] = 'failed'
        checkpoint()
    print('CLOCK_BENCH_RESULT ' + json.dumps({k: result[k] for k in ('rank', 'status', 'stage', 'cleanup_completed')}), flush=True)
    return 0 if result['status'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
