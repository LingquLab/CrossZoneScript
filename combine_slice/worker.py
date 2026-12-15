"""One communicator per revision session; reuse weights, buffers and inputs across variants."""
import argparse
import copy
import csv
import faulthandler
import json
import math
import os
import re
import signal
from pathlib import Path
import sys
import time

from plan import DEFAULT, MAIN, REV, SIZES, aggregate, choose_combination, matrix


def retry_clock_deadline(operation, align, callback, on_retry):
    """Retry a rejected timing attempt collectively; never suppress operator failures."""
    original_lead = align.lead_us
    try:
        for attempt, lead in enumerate([original_lead, max(original_lead * 2, 500000), max(original_lead * 4, 1000000)], 1):
            align.lead_us = lead
            try:
                return callback()
            except RuntimeError as error:
                match = re.fullmatch(re.escape(operation)+r': missed clock-align deadline on ranks \[([0-9]+(?:, [0-9]+)*)\]', str(error))
                if not match or any(not 0 <= int(rank) < 64 for rank in match.group(1).split(', ')) or attempt == 3:
                    raise
                on_retry(dict(operation=operation, attempt=attempt, lead_us=lead, error=str(error), discarded=True))
    finally:
        align.lead_us = original_lead


def worker(local_rank, cfg):
    source = Path(cfg['source'])
    os.chdir(source)
    sys.path[:0] = [str(source), str(source / 'tests')]
    import torch
    import torch_npu
    import torch.distributed as dist
    import deep_gemm
    from deep_gemm.testing import bench_msprof
    from deep_gemm.testing.envs import init_dist
    from deep_gemm.mega.clock_align import ClockAlign
    from deep_gemm.mega.timer import allocate_timer, export_trace, _decode
    from test_mega_moe import MegaMoECase, sync_before_forward

    started = time.monotonic()
    torch.set_num_threads(1)
    rank, world, group = init_dist(local_rank, 8)
    assert world == 64 and rank == cfg['node'] * 8 + local_rank
    expected_revision = REV if cfg['session'] == 'candidate' else MAIN
    assert cfg['revision'] == expected_revision
    assert (source.parent / 'revision.txt').read_text().strip() == expected_revision
    assert Path(deep_gemm.__file__).resolve().parent == source / 'deep_gemm'
    out = Path(cfg['data']) / cfg['label']
    out.mkdir(parents=True, exist_ok=True)
    path = out / f'rank{rank:04d}.json'
    record = dict(rank=rank, revision=expected_revision, label=cfg['label'], session=cfg['session'],
                  cases=[], traces=[], stage='constructing', complete=False, init_dist_seconds=time.monotonic()-started)
    signal_log = (out / f'signal-rank{rank:04d}.log').open('a')
    faulthandler.register(signal.SIGTERM, file=signal_log, all_threads=True, chain=True)
    if cfg.get('carry_from'):
        carry = cfg['carry_from']
        assert cfg['session'] == 'main_before' and carry == {'run_id': 'combine-slice-e5b6781b-20261215-a2', 'label': 'main_before_a2'}
        previous_path = Path('/dev/shm') / (carry['run_id']+f'-node{rank//8}') / carry['label'] / f'rank{rank:04d}.json'
        previous = json.loads(previous_path.read_text())
        assert previous['rank'] == rank and previous['revision'] == MAIN
        assert [(c['group'], c['bs']) for c in previous['cases']] == [('G0', 32), ('G0', 64)]
        assert all(c['correctness'] and c['bitwise_reference'] and c['max_diff'] == 0 and
                   c['urma_rows'] == c['expected_urma_rows'] and len(c['samples_us']) == 30 for c in previous['cases'])
        record['cases'] = [dict(c, recovered_from=str(previous_path)) for c in previous['cases']]

    def save(stage):
        record['stage'] = stage
        record['elapsed_seconds'] = time.monotonic() - started
        target = path if record['cases'] or record['complete'] else out / f'progress-rank{rank:04d}.json'
        temporary = target.with_suffix('.partial')
        temporary.write_text(json.dumps(record))
        temporary.replace(target)

    save('constructing')
    # Separate persistent geometries preserve the historical capacity512/capacity1024 layouts.
    small = MegaMoECase(group, 5120, 2304, 384, 6, 512, num_shared_experts=1,
                       activation_clamp=7., with_baseline=False, routing='balanced')
    large = copy.copy(small)
    large.buffer = None
    try:
        large.buffer = deep_gemm.SymmBuffer(group, 384, 1024, 6, 5120, 2304, num_shared_experts=1)
        cases = {512: small, 1024: large}
        record['buffers_ready_seconds'] = time.monotonic() - started
        record['communicator_initializations'] = 1
        record['urma_root_initializations'] = 2
        record['weight_transform_sets'] = 1
        golden = Path('/dev/shm') / f'startup-opt-e5b6781b-20261214-1-node{rank//8}' / 'golden-main'
        groups = matrix(cfg['session'])
        sizes = sorted({bs for _, _, values in groups for bs in values})
        inputs, references, expected_rows = {}, {}, {}
        outputs = {}

        for bs in sizes:
            case = cases[1024 if bs > 512 else 512]
            for seed in [0, 1]:
                case.create_inputs(bs, seed_offset=seed)
                inputs[bs, seed] = (case.x, case.topk_idx, case.topk_weights)
                references[bs, seed] = torch.load(golden / f'bs{bs}_rank{rank:04d}_seed{seed}.pt', map_location='cpu', weights_only=True)
                # Independently count physical remote routes from source inputs, not kernel metadata.
                counts = torch.bincount((case.topk_idx.reshape(-1) // 6), minlength=64)
                counts[rank//8*8:rank//8*8+8] = 0
                dist.all_reduce(counts, group=group)
                expected_rows[bs, seed] = int(counts[rank].item())
            outputs[bs] = torch.empty((bs, 5120), dtype=torch.bfloat16, device='npu')

        def set_env(env):
            for key in DEFAULT:
                os.environ.pop(key, None)
            os.environ.update(env)

        def bind(bs, seed=0):
            case = cases[1024 if bs > 512 else 512]
            x, idx, weights = inputs[bs, seed]
            case.x, case.topk_idx, case.topk_weights = x, idx, weights
            case.buffer.x[:bs].copy_(x[0])
            case.buffer.x_sf[:bs].copy_(x[1])
            case.buffer.topk_idx[:bs].copy_(idx)
            case.buffer.topk_weights[:bs].copy_(weights)
            case.y = outputs[bs]
            return case

        timer = allocate_timer(small.buffer.buffer.device) if cfg['session'] == 'candidate' else None

        def warm(tasks):
            # One writer per specialization per node; eight local ranks share the on-disk JIT cache.
            unique = {}
            for env, bs, with_timer in tasks:
                key = (tuple(sorted(env.items())), 1024 if bs > 512 else 512,
                       bs <= int(env.get('DG_INTERLEAVE_NZ_MAX_TOKENS', '32')), with_timer)
                unique.setdefault(key, (env, bs, with_timer))
            torch.npu.synchronize()
            deep_gemm._C.set_dry_run(True)
            try:
                for env, bs, with_timer in list(unique.values())[local_rank::8]:
                    set_env(env)
                    case = bind(bs)
                    case.run_fused(low_latency=True, timer=timer if with_timer else None)
            finally:
                deep_gemm._C.set_dry_run(False)
            dist.barrier(group)

        tasks = [(env, bs, False) for _, env, values in groups for bs in values]
        if timer is not None:
            tasks += [(dict(DEFAULT, DG_COMBINE_SLICE=str(slice_on)), bs, True)
                      for slice_on in [0, 1] for bs in [32, 64]]
        save('jit_warmup')
        warm(tasks)
        align = ClockAlign(group, 500000)
        record['timing_protocol'] = dict(clock_align_lead_us=500000, aligned_warmups=False, warmups=10, measured=30)
        record['ready_seconds'] = time.monotonic() - started

        def timing_retry(event):
            record.setdefault('timing_retries', []).append(event)
            save('retry_clock_deadline')
            torch.npu.synchronize()
            dist.barrier(group)

        def verify(case, bs, seed):
            actual = case.y.cpu()
            assert torch.isfinite(actual).all().item(), 'NONFINITE_OUTPUT'
            assert torch.equal(actual.view(torch.int16), references[bs, seed].view(torch.int16)), 'REFERENCE_NOT_BITWISE_EQUAL'
            issued = case.buffer._combine_urma_rows.cpu()
            assert issued.numel() == 32 and bool((issued >= 0).all()), 'URMA_ROW_COUNTER_INVALID'
            total = int(issued.sum().item())
            assert total == expected_rows[bs, seed], 'URMA_ROWS_LOGICAL_CONTRACT_MISMATCH'
            return total

        def measure(name, env, bs):
            set_env(env)
            for seed in [1, 0]:
                save(f'{name}/bs{bs}/check_seed{seed}')
                case = bind(bs, seed)
                case.y.fill_(float('nan'))
                case.buffer._combine_urma_rows.fill_(-1)
                case.run_fused(low_latency=True)
                verify(case, bs, seed)
            clocks = []
            forward_calls = 0

            def forward():
                nonlocal forward_calls
                forward_calls += 1
                sync_before_forward(group)
                if forward_calls <= 10:
                    case.run_fused(low_latency=True)
                    return
                with align.launch(f'{name}/bs{bs}') as (info, release):
                    case.run_fused(low_latency=True, before_launch=release)
                info['launch_lead_us'] = align.lead_us
                clocks.append(info)

            samples = out / f'{name}-bs{bs}-rank{rank:04d}.csv'
            save(f'{name}/bs{bs}/timer0_measurement')
            def profile_attempt():
                nonlocal forward_calls
                forward_calls = 0
                clocks.clear()
                samples.unlink(missing_ok=True)
                old_work_path = os.environ.get('ASCEND_WORK_PATH')
                try:
                    return bench_msprof(forward, kernel_names='mega_moe_impl', num_warmups=10, num_tests=30,
                                        backend='fast', barrier_comm_profiling=True, sample_csv=samples)
                finally:
                    if old_work_path is None:
                        os.environ.pop('ASCEND_WORK_PATH', None)
                    else:
                        os.environ['ASCEND_WORK_PATH'] = old_work_path

            retry_clock_deadline(f'{name}/bs{bs}', align, profile_attempt, timing_retry)
            with samples.open(newline='') as stream:
                values = list(csv.DictReader(stream))
            assert [int(v['iteration']) for v in values] == list(range(1, 31))
            durations = [float(v['duration_us']) for v in values]
            assert all(math.isfinite(v) and v > 0 for v in durations) and len(clocks) >= 30
            verify(case, bs, 0)
            for repeat in range(8):
                seed = repeat % 2
                case = bind(bs, seed)
                case.y.fill_(float('nan'))
                case.buffer._combine_urma_rows.fill_(-1)
                case.run_fused(low_latency=True)
                verify(case, bs, seed)
            case = bind(bs)
            save(f'{name}/bs{bs}/batch20')
            torch.npu.synchronize()
            dist.barrier(group)
            start, end = torch.npu.Event(enable_timing=True), torch.npu.Event(enable_timing=True)
            start.record()
            for _ in range(20):
                case.run_fused(low_latency=True)
            end.record()
            torch.npu.synchronize()
            mean = start.elapsed_time(end) * 1000 / 20
            assert math.isfinite(mean) and mean > 0
            rows = verify(case, bs, 0)
            result = dict(group=name, bs=bs, capacity=1024 if bs > 512 else 512,
                          env=dict(env), samples_us=durations, references=[i['reference_cycle'] for i in clocks[-30:]],
                          correctness=True, bitwise_reference=True, max_diff=0, continuous_checks=8, batch_calls=20,
                          batch_mean_us=mean, urma_rows=rows, expected_urma_rows=expected_rows[bs, 0], urma_rows_correct=True)
            result['timing_retries'] = [event for event in record.get('timing_retries', []) if event['operation'] == f'{name}/bs{bs}']
            result['clock_align_lead_us'] = clocks[-1]['launch_lead_us']
            result['aligned_warmups'] = False
            record['cases'].append(result)
            save(f'{name}/bs{bs}/complete')
            dist.barrier(group)

        for name, env, values in groups:
            for bs in values:
                if any(c['group'] == name and c['bs'] == bs for c in record['cases']):
                    continue
                measure(name, env, bs)

        if cfg['session'] == 'candidate':
            gathered = [None] * 64
            dist.all_gather_object(gathered, dict(rank=rank, cases=record['cases']), group=group)
            summaries = [aggregate(gathered, name, bs) for name, _, values in groups for bs in values]
            selection = choose_combination(summaries)
            record['selection'] = selection
            save('G5_selection')
            if selection['run']:
                warm([(selection['env'], bs, False) for bs in SIZES])
                for bs in SIZES:
                    measure('G5', selection['env'], bs)
            # Isolated timer=1 diagnostics after formal timer=0 measurement; no new communicator.
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            from trace_summary import summarize
            for slice_on in [0, 1]:
                name = 'G4' if slice_on else 'G1'
                set_env(dict(DEFAULT, DG_COMBINE_SLICE=str(slice_on)))
                for bs in [32, 64]:
                    case = bind(bs)
                    for _ in range(10):
                        case.run_fused(low_latency=True, timer=timer)
                    torch.npu.synchronize()
                    dist.barrier(group)
                    case.y.fill_(float('nan'))
                    case.buffer._combine_urma_rows.fill_(-1)
                    def capture_attempt():
                        with align.launch(f'{name}/bs{bs}/timer1') as (capture_info, release):
                            case.run_fused(low_latency=True, timer=timer, before_launch=release)
                        return capture_info
                    info = retry_clock_deadline(f'{name}/bs{bs}/timer1', align, capture_attempt, timing_retry)
                    rows = verify(case, bs, 0)
                    raw = timer.cpu().numpy()
                    protocol, events = _decode(raw, rank)
                    directory = out / f'{name}-bs{bs}-timer1'
                    directory.mkdir(exist_ok=True)
                    export_trace(raw, directory, rank=rank, clock_alignment=info)
                    capture = summarize(events, info, bs, rank)
                    capture.update(group=name, protocol=protocol, capacity=512, correctness=True,
                                   timer_output_bitwise_equal=True, urma_rows=rows,
                                   expected_urma_rows=expected_rows[bs, 0], trace_dir=str(directory))
                    record['traces'].append(capture)
                    save(f'{name}/bs{bs}/timer1_complete')
                    del raw, events
                    dist.barrier(group)
        record['complete'] = True
        save('COMPLETE')
    finally:
        if large.buffer is not None:
            large.destroy()
        small.destroy()
        dist.destroy_process_group()
        faulthandler.unregister(signal.SIGTERM)
        signal_log.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('config')
    cfg = json.loads(Path(parser.parse_args().config).read_text())
    import torch.multiprocessing
    torch.multiprocessing.spawn(worker, args=(cfg,), nprocs=8)


if __name__ == '__main__':
    main()
