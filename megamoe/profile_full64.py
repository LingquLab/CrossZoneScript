#!/usr/bin/env python3
# 功能：在 EP64 full 正确性通过后独立采集连续提交窗口；不在窗口内校验或同步。
# 调用关系：由八机 torchrun 启动，复用 PR3 的输入构造、TileXR owner 和原生入口。
# 生命周期：输入、输出、权重、padding 和通信 owner 保活到 profiler 完成之后。
import argparse
from datetime import timedelta
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import sys


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--tilexr-port', type=int, required=True)
    args = parser.parse_args()
    work = Path(__file__).resolve().parents[1]
    source = work / 'DeepGEMM-Ascend-pr3'
    tilexr = work / 'TileXR-pr-268'
    prefix = work / 'output/install'
    tilexr_candidate = json.loads((work / 'runtime/workspace-capacity-deployment.json').read_text())
    assert tilexr_candidate['source_patches'] == {
        'TileXR-pr-268': '2c2c062b3cc9c903ce3717f16725e13a59480cf626f02862972885abdf5b889f',
        'DeepGEMM-Ascend-pr3': '7a0509df6fe5f273e1c5be77d48002937152d8f3804294e9ee8aa6770359bf7b'}
    assert hashlib.sha256((prefix / 'lib64/libtile-comm.so').read_bytes()).hexdigest() == tilexr_candidate['library_sha256']
    sys.path.insert(0, str(source / 'tests'))
    os.environ['ASCEND_LAUNCH_BLOCKING'] = '0'
    import torch
    import torch.distributed as dist
    import torch_npu
    import deep_gemm
    assert hashlib.sha256(Path(deep_gemm._C.__file__).read_bytes()).hexdigest() == tilexr_candidate['extension_sha256']
    from megamoe_tilexr_control import RankInfo
    from megamoe_tilexr_dispatch import DispatchDomain
    from test_mega_moe import make_npu_fp4, make_npu_fp8, make_topk

    rank, world = int(os.environ['RANK']), int(os.environ['WORLD_SIZE'])
    local_rank = int(os.environ['LOCAL_RANK'])
    assert world == 64
    torch.npu.set_device(local_rank)
    dist.init_process_group('hccl', timeout=timedelta(seconds=300))
    # HCCL 首次 collective 才创建 RA；在 TileXR 域前完成初始化，由 HCCL 持有 RA。
    collective = torch.ones(128, dtype=torch.float32, device='npu')
    dist.all_reduce(collective, op=dist.ReduceOp.SUM)
    torch.npu.synchronize()
    os.environ['TILEXR_UDMA_ATTACH_EXISTING_RA'] = '1'
    os.environ['TILEXR_COMM_ID'] = f"{os.environ['MASTER_ADDR']}:{args.tilexr_port}"
    directory = args.output / f'rank{rank:04d}'
    directory.mkdir(parents=True, exist_ok=False)
    e, capacity, k, h, intermediate, shared = 384, 1024, 6, 5120, 2304, 1
    weights = deep_gemm.transform_weights_for_mega_moe(
        make_npu_fp4((e // world, 2 * intermediate, h), 20000 + rank),
        make_npu_fp4((e // world, h, intermediate), 21000 + rank))
    shared_weights = deep_gemm.transform_weights_for_mega_moe(
        make_npu_fp8((2 * intermediate, h), 24000),
        make_npu_fp8((h, intermediate), 25000))
    x, sf = make_npu_fp8((capacity, h), 22000 + rank)
    routes, scores = make_topk(capacity, k, e, 23000 + rank,
        routing='balanced', routing_seed=0, num_ranks=world, rank_idx=rank)
    output = torch.empty((capacity, h), dtype=torch.bfloat16, device='npu')
    reference_output = torch.empty_like(output)
    stats = torch.zeros(e // world, dtype=torch.int32, device='npu')
    reference_stats = torch.zeros_like(stats)
    padding = torch.full((20000, 30000), .125, dtype=torch.float32, device='npu')
    padding_output = torch.empty_like(padding)
    try:
        with DispatchDomain(RankInfo(rank, world), prefix, tilexr / 'include',
                (e, capacity, k, h, intermediate, shared), 7420, True,
                clock_align=False) as domain:
            views = domain.slice_inputs(domain.handle)
            for destination, value in zip(views[:4], (x, sf, routes, scores)):
                destination[:capacity].copy_(value)
            destination = None
            pointers = domain.handle.buffer_ptrs

            def launch(urma=True, out=output, counters=stats):
                deep_gemm._C.fp8_fp4_mega_moe(out, *weights, *shared_weights,
                    counters, domain.handle, pointers, rank, capacity, e, k,
                    h, intermediate, shared, (1, 1, 32), 'swiglu', 7.,
                    True, None, None, True, None, urma, 0, None, False, None, 'full')

            # 两种 Combine 的 JIT、加载和结果核对都在 profiler 与连续窗口之前。
            launch()
            torch.npu.synchronize()
            launch(False, reference_output, reference_stats)
            torch.npu.synchronize()
            reference = reference_output.cpu()
            torch.testing.assert_close(output.cpu(), reference, rtol=0, atol=0)
            assert torch.isfinite(reference.float()).all().item()
            # 提前加载同形状的 exp，避免首次算子准备进入连续提交窗口。
            torch.exp(padding, out=padding_output)
            launch()
            torch.npu.synchronize()
            domain.control.barrier()
            profiler = torch_npu.profiler.profile(
                activities=[torch_npu.profiler.ProfilerActivity.CPU,
                            torch_npu.profiler.ProfilerActivity.NPU],
                schedule=torch_npu.profiler.schedule(wait=0, warmup=0, active=1,
                                                    repeat=1, skip_first=0),
                on_trace_ready=torch_npu.profiler.tensorboard_trace_handler(str(directory)),
                record_shapes=False, profile_memory=False, with_stack=False,
                experimental_config=torch_npu.profiler._ExperimentalConfig(
                    profiler_level=torch_npu.profiler.ProfilerLevel.Level1,
                    l2_cache=False, data_simplification=False))
            with profiler:
                dist.all_reduce(collective, op=dist.ReduceOp.SUM)
                torch.npu.synchronize()
                # 连续窗口开始：不插入同步、计时 event、读回、buffer 创建或清零。
                for _ in range(20):
                    torch.exp(padding, out=padding_output)
                for _ in range(30):
                    launch()
                # 连续窗口结束；退出 profiler 后才停止/导出、读回和校验。
            actual = output.cpu()
            torch.testing.assert_close(actual, reference, rtol=0, atol=0)
            routed_per_expert = world * capacity * k // e
            final_stats = stats.cpu()
            torch.testing.assert_close(final_stats, torch.full((e // world,),
                routed_per_expert * 32, dtype=torch.int32, device='cpu'), rtol=0, atol=0)
            def headers_digest(include):
                digest = hashlib.sha256()
                for path in sorted(include.rglob('*.hpp')):
                    digest.update(path.relative_to(include).as_posix().encode() + b'\0')
                    digest.update(path.read_bytes())
                return digest.hexdigest()

            package_headers = headers_digest(Path(deep_gemm.__file__).resolve().parent / 'include')
            source_headers = headers_digest(source / 'deep_gemm/include')
            assert package_headers == source_headers, '安装包与源码头文件不一致'
            extension = Path(deep_gemm._C.__file__)
            metadata = dict(rank=rank, local_rank=local_rank, world_size=world,
                hidden=h, intermediate_hidden=intermediate, experts=e, shared_experts=shared,
                topk=k, batch_size=capacity, op_mode='full', routing='balanced',
                activation='swiglu', activation_clamp=7., output_dtype='bfloat16',
                activation_dtype='float8_e4m3fn', routed_weight_dtype='packed_fp4',
                shared_weight_dtype='float8_e4m3fn', recipe=[1, 1, 32],
                dispatch='tilexr-urma', combine='tilexr-urma-v0', low_latency=True,
                timer=False, clock_align=False, padding_shape=[20000, 30000],
                padding_dtype='float32', padding_calls=20, submitted_calls=30,
                padding_prepare_warmup_calls=1, allreduce_prepare_calls=1,
                allreduce_prepare_synchronizations=1, ra_owner='HCCL; TileXR explicit attach',
                routed_calls_including_preparation=32, final_expert_counts=final_stats.tolist(),
                discarded_calls=5, retained_calls=25,
                sequence='AllReduce -> torch.npu.synchronize -> 20 exp -> 30 full',
                measurement='profiler raw kernel/task records; no per-call event',
                synchronization='one explicit synchronize after AllReduce; profiler stop after final submission',
                correctness='MTE Combine reference, exact; final captured output exact',
                deepgemm_revision='979aa1f51663b56ead489d59e2debe163c9c0515',
                tilexr_revision='365cb557d05ffa9d94e5d04b41596d08a3df0385',
                tilexr_patch_sha256=tilexr_candidate['source_patches']['TileXR-pr-268'],
                deepgemm_patch_sha256=tilexr_candidate['source_patches']['DeepGEMM-Ascend-pr3'],
                tilexr_candidate='PR268 + RM loader and explicit capacity',
                deepgemm_candidate='PR3 + workspace capacity and 64-bit registration bounds',
                torch_version=torch.__version__, torch_npu_version=importlib.metadata.version('torch_npu'),
                cann_root=os.environ.get('ASCEND_HOME_PATH'),
                header_sha256=package_headers, source_header_sha256=source_headers,
                extension_path=str(extension),
                extension_sha256=hashlib.sha256(extension.read_bytes()).hexdigest(),
                tilexr_library_sha256=hashlib.sha256((prefix / 'lib64/libtile-comm.so').read_bytes()).hexdigest(),
                end_to_end_latency='not measured', aiv_metadata_time='not measured')
            (directory / 'capture.json').write_text(json.dumps(metadata, indent=2))
            views = None
        dist.destroy_process_group()
    except BaseException:
        import traceback
        traceback.print_exc()
        raise


if __name__ == '__main__':
    main()
