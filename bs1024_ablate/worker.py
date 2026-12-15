"""Pinned MegaMoE benchmark worker; called only after the controller's idle gate."""
import argparse
import json
import os
from pathlib import Path
import sys


def worker(local_rank, cfg):
    source = Path(cfg['source'])
    os.chdir(source)
    sys.path[:0] = [str(source), str(source / 'tests')]
    import csv
    import math
    import torch
    import torch_npu
    import torch.distributed as dist
    import deep_gemm
    from deep_gemm.testing import bench_msprof
    from deep_gemm.testing.envs import init_dist
    from deep_gemm.mega.clock_align import ClockAlign
    from test_mega_moe import MegaMoECase, check_correctness, check_output, sync_before_forward

    torch.set_num_threads(1)
    rank, world, group = init_dist(local_rank, 8)
    assert world == 64
    assert Path(deep_gemm.__file__).resolve().parent == source / 'deep_gemm'
    assert (source.parent/'revision.txt').read_text().strip()==cfg['revision']
    out = Path(cfg['data']) / cfg['label']
    out.mkdir(parents=True, exist_ok=True)
    golden = Path('/dev/shm') / ('startup-opt-e5b6781b-20261214-1-node'+str(rank//8)) / 'golden-main'
    assert golden.is_dir(), 'REFERENCE_DIRECTORY_MISSING'
    record = dict(rank=rank, label=cfg['label'], revision=cfg['revision'], timer=0,
                  source=str(source), package=deep_gemm.__file__, cases=[])
    path = out / f'rank{rank:04d}.json'
    make_reference = False
    case_capacity = 1024 if min(cfg['sizes']) > 512 else 512
    case = MegaMoECase(group, 5120, 2304, 384, 6, case_capacity,
                      num_shared_experts=1, activation_clamp=7.0,
                      with_baseline=False, routing='balanced')
    try:
        # Compile before ranks enter the first collective kernel. This still owns NPU resources.
        deep_gemm._C.set_dry_run(True)
        try:
            for bs in cfg['sizes']:
                if bs > case_capacity:
                    continue
                case.create_inputs(bs)
                case.run_fused(low_latency=True)
        finally:
            deep_gemm._C.set_dry_run(False)
        dist.barrier(group)
        align = ClockAlign(group, 200000)
        for bs in cfg['sizes']:
            if bs > case_capacity:
                case.destroy()
                case = None
                torch.npu.empty_cache()
                case_capacity = 1024
                case = MegaMoECase(group, 5120, 2304, 384, 6, case_capacity,
                                  num_shared_experts=1, activation_clamp=7.0,
                                  with_baseline=False, routing='balanced')
                case.create_inputs(bs)
                deep_gemm._C.set_dry_run(True)
                try:
                    case.run_fused(low_latency=True)
                finally:
                    deep_gemm._C.set_dry_run(False)
                dist.barrier(group)
            case.create_inputs(bs)
            check_correctness(case, 2, low_latency=True)
            differences = []
            for seed in (1, 0):
                case.create_inputs(bs, seed_offset=seed)
                case.y.fill_(float('nan'))
                case.run_fused(low_latency=True)
                actual = case.y.cpu()
                assert torch.isfinite(actual).all().item(), 'nonfinite output'
                target = golden / f'bs{bs}_rank{rank:04d}_seed{seed}.pt'
                if make_reference:
                    assert not target.exists(), 'golden output already exists; inspect previous run'
                    torch.save(actual, target)
                    if bs == 128 and seed == 0:
                        drain_expected = torch.load(golden / f'drain128_rank{rank:04d}_seed0.pt', map_location='cpu', weights_only=True)
                        assert torch.equal(actual.view(torch.int16), drain_expected.view(torch.int16)), 'DRAIN_REFERENCE_MISMATCH'
                else:
                    reference = torch.load(target, map_location='cpu', weights_only=True)
                    check_output(actual, reference)
                    assert torch.equal(actual.view(torch.int16), reference.view(torch.int16)), 'REFERENCE_NOT_BITWISE_EQUAL'
                    a, b = actual.float(), reference.float()
                    differences.append(float(((a-b).square().sum() / (a.square().sum()+b.square().sum()).clamp_min(1e-30)).item()))
            # Seed 0 is restored by the last correctness forward; all groups time identical inputs.
            clocks = []

            def forward():
                sync_before_forward(group)
                with align.launch(f'{cfg["label"]}/bs{bs}') as (info, release):
                    case.run_fused(low_latency=True, before_launch=release)
                clocks.append(info)

            samples = out / f'bs{bs}' / f'rank{rank:04d}_msprof.csv'
            samples.parent.mkdir(exist_ok=True)
            bench_msprof(forward, kernel_names='mega_moe_impl', num_warmups=10,
                         num_tests=30, backend='fast', barrier_comm_profiling=True,
                         sample_csv=samples)
            with samples.open(newline='') as stream:
                rows = list(csv.DictReader(stream))
            assert [int(row['iteration']) for row in rows] == list(range(1, 31))
            durations = [float(row['duration_us']) for row in rows]
            assert all(math.isfinite(x) and x > 0 for x in durations)
            assert len(clocks) >= 30

            # Alternating-input checks exercise carried CQEs and detect stale reads between calls.
            for repeat in range(32):
                seed = repeat % 2
                case.create_inputs(bs, seed_offset=seed)
                case.y.fill_(float('nan'))
                case.run_fused(low_latency=True)
                actual = case.y.cpu()
                reference_path = golden / f'bs{bs}_rank{rank:04d}_seed{seed}.pt'
                expected = torch.load(reference_path, map_location='cpu', weights_only=True)
                assert torch.equal(actual.view(torch.int16), expected.view(torch.int16)), 'CONTINUOUS_OUTPUT_MISMATCH'
            # Batched stream timing retains the next-call retirement work within the block.
            case.create_inputs(bs, seed_offset=0)
            torch.npu.synchronize(); dist.barrier(group)
            start, end = torch.npu.Event(enable_timing=True), torch.npu.Event(enable_timing=True)
            start.record()
            for repeat in range(20):
                case.run_fused(low_latency=True)
            end.record(); torch.npu.synchronize()
            batch_us = start.elapsed_time(end) * 1000
            assert batch_us > 0
            last_output = case.y.cpu()
            expected = torch.load(golden / f'bs{bs}_rank{rank:04d}_seed0.pt', map_location='cpu', weights_only=True)
            assert torch.equal(last_output.view(torch.int16), expected.view(torch.int16)), 'LAST_BATCH_OUTPUT_MISMATCH'
            final_drain_us = None
            trace_summary = None

            record['cases'].append(dict(bs=bs, correctness=True, repeats=4,
                                        compared_to_main=not make_reference, capacity=case_capacity, bitwise_reference=True, continuous_checks=32, batch_calls=20, batch_device_us=batch_us, batch_mean_us=batch_us/20, final_drain_call_us=final_drain_us,
                                        timer_capture=trace_summary, max_diff=max(differences, default=0),
                                        samples_us=durations,
                                        references=[x['reference_cycle'] for x in clocks[-30:]]))
            temp = path.with_suffix('.partial')
            temp.write_text(json.dumps(record))
            temp.replace(path)
            dist.barrier(group)
    finally:
        if case is not None:
            case.destroy()
        dist.destroy_process_group()


def meta_worker(local_rank,cfg):
    source=Path(cfg['source']);os.chdir(source);sys.path[:0]=[str(source),str(source/'tests')]
    import torch
    import torch_npu
    import torch.distributed as dist
    import deep_gemm
    from deep_gemm.testing.envs import init_dist
    from test_mega_moe import MegaMoECase,check_output
    torch.set_num_threads(1)
    rank,world,group=init_dist(local_rank,8);assert world==64
    assert (source.parent/'revision.txt').read_text().strip()=='13ccc51c8fb31af7ab0adc795d4da1cee82969bd'
    assert os.environ['DG_META_SUBTIMER']=='2' and cfg['sizes']==[32,64]
    out=Path(cfg['data'])/cfg['label'];out.mkdir(parents=True,exist_ok=True)
    golden=Path('/dev/shm')/('startup-opt-e5b6781b-20261214-1-node'+str(rank//8))/'golden-main'
    case=MegaMoECase(group,5120,2304,384,6,512,num_shared_experts=1,activation_clamp=7.,with_baseline=False,routing='balanced')
    record={'rank':rank,'revision':cfg['revision'],'label':cfg['label'],'meta_only':True,'cases':[]}
    try:
        deep_gemm._C.set_dry_run(True)
        try:
            for bs in [32,64]:case.create_inputs(bs);case.run_fused(low_latency=True)
        finally:deep_gemm._C.set_dry_run(False)
        dist.barrier(group)
        for bs in [32,64]:
            case.create_inputs(bs,seed_offset=0)
            expected=torch.load(golden/f'bs{bs}_rank{rank:04d}_seed0.pt',map_location='cpu',weights_only=True)
            for repeat in range(2):
                case.y.fill_(float('nan'));torch.npu.synchronize();dist.barrier(group)
                case.run_fused(low_latency=True);actual=case.y.cpu();check_output(actual,expected)
                assert torch.equal(actual.view(torch.int16),expected.view(torch.int16)),'META_DIAGNOSTIC_OUTPUT_CHANGED'
                dist.barrier(group)
            record['cases'].append({'bs':bs,'capacity':512,'correctness':True,'bitwise_reference':True,'meta_calls':2})
        (out/f'rank{rank:04d}.json').write_text(json.dumps(record))
    finally:case.destroy();dist.destroy_process_group()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('config')
    cfg = json.loads(Path(parser.parse_args().config).read_text())
    # Clear inherited experiment switches for main/parent/default; only ablation groups set them.
    for name in ('DG_SMALL_BS_HYBRID', 'DG_SMALL_BS_CROSS_MEM_N19', 'DG_LL_PULL_STAGES', 'DG_PRE_REDUCE_BEFORE_SHARED', 'DG_SMALL_BS_SPEC_MAX_TOKENS', 'DG_INPLACE_HYBRID_CROSS_MEM_N19', 'DG_META_UB_STAGE', 'DG_EARLY_PULL_WIDE', 'DG_LAST_BLOCK_URMA_FIRST', 'DG_SENTINEL_CHUNK_PROBE', 'DG_DEFER_FINAL_CQE', 'DG_EARLY_SHARED_L2', 'DG_L1_LOOKAHEAD', 'DG_INTERLEAVE_NZ_MAX_TOKENS', 'DG_META_SUBTIMER', 'DG_DISPATCH_STAGGER', 'DG_PUSH_EARLY_SUBMIT', 'DG_PUSH_MODE'):
        os.environ.pop(name, None)
    os.environ.update(cfg.get('experiment_env', {}))
    import torch.multiprocessing
    target = meta_worker if cfg['label'].startswith('meta_subtimer') else worker
    torch.multiprocessing.spawn(target, args=(cfg,), nprocs=8)


if __name__ == '__main__':
    main()
