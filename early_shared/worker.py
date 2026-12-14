"""Pinned MegaMoE benchmark worker; called only after the controller's idle gate."""
import argparse
import json
import os
from pathlib import Path
import sys


def summarize(events, alignment, bs, rank):
 from collections import defaultdict
 offset=alignment['offset_cycles'];origin=alignment['reference_cycle']
 families=defaultdict(list);lanes=defaultdict(lambda:defaultdict(list))
 for event in events:
  _,core,lane,family,index,start,end,*_=event
  interval=((start+offset-origin)/1000,(end+offset-origin)/1000)
  families[family].append(interval);lanes[(core,lane)][family].append(interval)
 def union(rows):
  total=0;last=None
  for start,end in sorted(rows):
   total+=max(0,end-max(start,last if last is not None else start));last=max(end,last if last is not None else end)
  return total
 result={}
 for family,rows in families.items():
  result[family]={'count':len(rows),'first_us':min(a for a,b in rows),'last_us':max(b for a,b in rows),
       'span_us':max(b for a,b in rows)-min(a for a,b in rows),'union_us':union(rows),
       'max_event_us':max(b-a for a,b in rows),'max_lane_sum_us':max(sum(b-a for a,b in record.get(family,[])) for record in lanes.values())}
 waits=[]
 for (core,lane),record in lanes.items():
  if lane=='AIC':waits.append({'core':core,'metadata_us':union(record.get('AIC_METADATA_WAIT',[])),
    'gmm1_us':union(record.get('AIC_GMM1_WAIT',[])),'both_us':union(record.get('AIC_METADATA_WAIT',[])+record.get('AIC_GMM1_WAIT',[]))})
 required=['KERNEL_TIMING','AIV_METADATA','AIC_METADATA_WAIT','AIC_GMM1_WAIT','AIC_GMM1_ISSUE','AIC_GMM2_ISSUE',
           'AIV_GMM1_PROLOGUE_ISSUE','AIV_GMM2_PROLOGUE_ISSUE','AIV_COMBINE_WAIT','AIV_COMBINE_URMA_SEND',
           'AIV_REDUCE_ISSUE','AIC_END_SYNC','AIV_OUTPUT_SYNC']
 assert all(f in result for f in required),'MISSING_TRACE_FAMILY'
 return {'bs':bs,'rank':rank,'timer':1,'capacity':512,'clock_reference':origin,'offset_cycles':offset,
         'clock_error_bound_us':alignment['error_bound_cycles']/1000,'release_skew_us':alignment['release_skew_cycles']/1000,
         'families':result,'worst_aic_wait':max(waits,key=lambda row:row['both_us'])}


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
    from deep_gemm.mega.timer import allocate_timer,export_trace,_decode
    from test_mega_moe import MegaMoECase, check_correctness, check_output, sync_before_forward

    torch.set_num_threads(1)
    rank, world, group = init_dist(local_rank, 8)
    assert world == 64
    assert Path(deep_gemm.__file__).resolve().parent == source / 'deep_gemm'
    out = Path(cfg['data']) / cfg['label']
    out.mkdir(parents=True, exist_ok=True)
    golden = Path('/dev/shm') / ('startup-opt-e5b6781b-20261214-1-node'+str(rank//8)) / 'golden-main'
    assert golden.is_dir(), 'REFERENCE_DIRECTORY_MISSING'
    record = dict(rank=rank, label=cfg['label'], revision=cfg['revision'], timer=0,
                  source=str(source), package=deep_gemm.__file__, cases=[])
    path = out / f'rank{rank:04d}.json'
    make_reference = False
    capture_timer = cfg['label'].startswith('early_default')
    case_capacity = 1024 if min(cfg['sizes']) > 512 else 512
    case = MegaMoECase(group, 5120, 2304, 384, 6, case_capacity,
                      num_shared_experts=1, activation_clamp=7.0,
                      with_baseline=False, routing='balanced')
    timer = allocate_timer(case.buffer.buffer.device)
    try:
        # Compile before ranks enter the first collective kernel. This still owns NPU resources.
        deep_gemm._C.set_dry_run(True)
        try:
            for bs in cfg['sizes']:
                if bs > case_capacity:
                    continue
                case.create_inputs(bs)
                case.run_fused(low_latency=True)
                if capture_timer and bs in [32,64,128]:case.run_fused(low_latency=True,timer=timer)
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
            # For a deferred <=64 call, a >=128 call under the same macro retires inherited CQEs
            # and itself waits for final retirement. Measure and check this explicit final drain boundary.
            final_drain_us = None
            if bs <= 64:
                case.create_inputs(128, seed_offset=0)
                deep_gemm._C.set_dry_run(True)
                try:
                    case.run_fused(low_latency=True)
                finally:
                    deep_gemm._C.set_dry_run(False)
                torch.npu.synchronize(); dist.barrier(group)
                a, b = torch.npu.Event(enable_timing=True), torch.npu.Event(enable_timing=True)
                a.record(); case.run_fused(low_latency=True); b.record(); torch.npu.synchronize()
                final_drain_us = a.elapsed_time(b) * 1000
                got = case.y.cpu()
                drain_reference = golden / f'drain128_rank{rank:04d}_seed0.pt'
                if make_reference and bs == 32:
                    assert not drain_reference.exists(), 'drain reference already exists'
                    torch.save(got, drain_reference)
                else:
                    expected = torch.load(drain_reference, map_location='cpu', weights_only=True)
                    assert torch.equal(got.view(torch.int16), expected.view(torch.int16)), 'DRAIN_CALL_OUTPUT_MISMATCH'

            trace_summary = None
            if capture_timer and bs in [32,64,128]:
                case.create_inputs(bs,seed_offset=0)
                for _ in range(10):case.run_fused(low_latency=True,timer=timer)
                torch.npu.synchronize();dist.barrier(group)
                with align.launch(cfg['label']+'/timer1/bs'+str(bs)) as (trace_alignment,release):
                    case.run_fused(low_latency=True,timer=timer,before_launch=release)
                traced=case.y.cpu()
                expected=torch.load(golden/f'bs{bs}_rank{rank:04d}_seed0.pt',map_location='cpu',weights_only=True)
                assert torch.equal(traced.view(torch.int16),expected.view(torch.int16)), 'TIMER_OUTPUT_CHANGED'
                raw=timer.cpu().numpy();protocol,events=_decode(raw,rank)
                directory=out/'timer1'/f'bs{bs}';directory.mkdir(parents=True,exist_ok=True)
                export_trace(raw,directory,rank=rank,clock_alignment=trace_alignment)
                trace_summary=summarize(events,trace_alignment,bs,rank)
                trace_summary.update(protocol=protocol,correctness=True,timer_output_bitwise_equal=True,event_count=len(events))
                del raw,events
                dist.barrier(group)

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
    assert (source.parent/'revision.txt').read_text().strip()=='524098d74c98d18084fd71edb0d665190b5e0f45'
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
    for name in ('DG_SMALL_BS_HYBRID', 'DG_SMALL_BS_CROSS_MEM_N19', 'DG_LL_PULL_STAGES', 'DG_PRE_REDUCE_BEFORE_SHARED', 'DG_SMALL_BS_SPEC_MAX_TOKENS', 'DG_INPLACE_HYBRID_CROSS_MEM_N19', 'DG_META_UB_STAGE', 'DG_EARLY_PULL_WIDE', 'DG_LAST_BLOCK_URMA_FIRST', 'DG_SENTINEL_CHUNK_PROBE', 'DG_DEFER_FINAL_CQE', 'DG_EARLY_SHARED_L2', 'DG_L1_LOOKAHEAD', 'DG_INTERLEAVE_NZ_MAX_TOKENS', 'DG_META_SUBTIMER'):
        os.environ.pop(name, None)
    os.environ.update(cfg.get('experiment_env', {}))
    import torch.multiprocessing
    target = meta_worker if cfg['label'].startswith('meta_subtimer') else worker
    torch.multiprocessing.spawn(target, args=(cfg,), nprocs=8)


if __name__ == '__main__':
    main()
