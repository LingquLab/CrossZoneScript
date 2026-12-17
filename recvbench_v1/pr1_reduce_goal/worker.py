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
import time


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--tilexr-port', type=int, required=True)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--tilexr-source', type=Path, required=True)
    parser.add_argument('--tilexr-install', type=Path, required=True)
    parser.add_argument('--timer', type=int, choices=(0, 1), required=True)
    parser.add_argument('--host-compatibility-file', type=Path, required=True)
    parser.add_argument('--num-tokens', type=int, default=256)
    parser.add_argument('--variant', choices=('candidate',), required=True)
    parser.add_argument('--reference-root', type=Path, required=True)
    args = parser.parse_args()
    assert args.num_tokens == 256 and args.timer == 1
    assert os.environ.get('HCCL_NPU_SOCKET_PORT_RANGE') == 'auto'
    tokens = args.num_tokens
    source, tilexr, prefix = args.source.resolve(), args.tilexr_source.resolve(), args.tilexr_install.resolve()
    compatibility = json.loads(args.host_compatibility_file.read_text())
    assert compatibility['base_revision'] == 'd7a9c0e0bb9272b58fe77649b59d9cbf31d5d64f'
    expected_headers = {'baseline': 'f0080e2af5fab28d7611256f8d6da5c3d034247071fd87385ca0abaf8f684ea9',
        'candidate': '62251001b3d1981440be688a09ec0e073af8c3260dabf4cbd540645fcde17e79'}[args.variant]
    def headers_digest(include):
        digest = hashlib.sha256()
        for path in sorted(include.rglob('*.hpp')):
            digest.update(path.relative_to(include).as_posix().encode() + bytes([0]))
            digest.update(path.read_bytes())
        return digest.hexdigest()
    assert headers_digest(source / 'deep_gemm/include') == expected_headers
    policy_proof = json.loads((source.parent / 'build/read-policy-probe.json').read_text())
    assert policy_proof['commit'] == '0d6a3da5497d6090e32cad34795255a4de16cd3c'
    policies = {row['load_policy']: row for row in policy_proof['configurations']}
    assert all(policies[mode]['failures'] == 0 and policies[mode]['published_round'] == 32 for mode in (1, 2))
    assert hashlib.sha256((source / 'csrc/apis/aclnn.hpp').read_bytes()).hexdigest() == compatibility['compatible_sha256']
    assert compatibility['compatible_sha256'] == 'b1e24c2c31e67887dba4adc274bd8298ce25384c3ee35bfbb973058f8b161825'
    rank, world = int(os.environ['RANK']), int(os.environ['WORLD_SIZE'])
    local_rank = int(os.environ['LOCAL_RANK'])
    assert world == 64
    directory = args.output / f'rank{rank:04d}'
    directory.mkdir(parents=True, exist_ok=False)

    def stage(name):
        # 仅在采集窗口外记录阶段，不在连续提交期间写文件或打印。
        record = dict(rank=rank, stage=name, utc=time.time())
        (directory / 'progress.json').write_text(json.dumps(record))
        with (directory / 'phases.jsonl').open('a') as log:
            log.write(json.dumps(record) + '\n')

    stage('imports')
    sys.path.insert(0, str(source))
    sys.path.insert(0, str(source / 'tests'))
    os.environ['ASCEND_LAUNCH_BLOCKING'] = '0'
    import torch
    import torch.distributed as dist
    import torch_npu
    import deep_gemm
    assert Path(deep_gemm._C.__file__).resolve().parent == source / 'deep_gemm'
    from megamoe_tilexr_control import RankInfo
    from megamoe_tilexr_urma_dispatch import DispatchDomain
    from test_mega_moe import make_npu_fp4, make_npu_fp8, make_topk

    assert getattr(deep_gemm._C, '_tilexr_fast_wqe_version', 0) == 1
    assert getattr(deep_gemm._C, '_tilexr_combine_protocol_version', 0) == 2
    workspace_bytes, _ = deep_gemm._C.get_symm_buffer_size_for_mega_moe(
        64, 384, 256, 6, 5120, 2304, 'fp8xfp4', 'swiglu', 1, 0, True, fast_wqe=True)
    sector = deep_gemm._C._clock_align_mailbox_bytes
    workspace_with_clock = (workspace_bytes + sector - 1) // sector * sector + 64 * sector
    sdk_payload_bytes = 2044 * 1024 * 1024
    assert workspace_with_clock == 931143680 and workspace_with_clock <= sdk_payload_bytes
    stage('process-group-initialization')
    torch.npu.set_device(local_rank)
    dist.init_process_group('hccl', timeout=timedelta(seconds=300))
    # HCCL 首次 collective 才创建 RA；在 TileXR 域前完成初始化，由 HCCL 持有 RA。
    collective = torch.ones(1, dtype=torch.float32, device='npu')
    dist.all_reduce(collective, op=dist.ReduceOp.SUM)
    torch.npu.synchronize()
    os.environ['TILEXR_UDMA_ATTACH_EXISTING_RA'] = '1'
    os.environ['TILEXR_COMM_ID'] = f"{os.environ['MASTER_ADDR']}:{args.tilexr_port}"
    stage('weights-and-inputs')
    e, capacity, k, h, intermediate, shared = 384, 256, 6, 5120, 2304, 1
    weights = deep_gemm.transform_weights_for_mega_moe(
        make_npu_fp4((e // world, 2 * intermediate, h), 20000 + rank),
        make_npu_fp4((e // world, h, intermediate), 21000 + rank))
    shared_weights = deep_gemm.transform_weights_for_mega_moe(
        make_npu_fp8((2 * intermediate, h), 24000),
        make_npu_fp8((h, intermediate), 25000))
    x, sf = make_npu_fp8((tokens, h), 22000 + rank)
    routes, scores = make_topk(tokens, k, e, 23000 + rank,
        routing='balanced', routing_seed=0, num_ranks=world, rank_idx=rank)
    output = torch.empty((tokens, h), dtype=torch.bfloat16, device='npu')
    reference_output = torch.empty_like(output)
    stats = torch.zeros(e // world, dtype=torch.int32, device='npu')
    from deep_gemm.mega.dispatch_timer import allocate_timer, export_trace
    from deep_gemm.mega.dispatch_timer import TIMER_PROTOCOL_VERSION, TOTAL_BUFFER_SIZE
    assert TIMER_PROTOCOL_VERSION == 5 and TOTAL_BUFFER_SIZE == 30011904
    assert hashlib.sha256(Path(deep_gemm._C.__file__).read_bytes()).hexdigest() == '64d401bc786698522df81f6ecb95d21eae98daa87c9bec6f42da906233349f73'
    build_identity = json.loads((source.parent / 'build/result.json').read_text())
    assert build_identity['commit'] == 'f14e5a51c58805e8cc6af0d3cf2cc99847a5e5bc'
    assert build_identity['host_extension_sha256'] == hashlib.sha256(Path(deep_gemm._C.__file__).read_bytes()).hexdigest()
    from deep_gemm.mega import timer as native_timer_api
    assert native_timer_api.TIMER_PROTOCOL_VERSION == 11
    timer = allocate_timer('npu') if args.timer else None
    native_timer = native_timer_api.allocate_timer('npu')
    reference_stats = torch.zeros_like(stats)
    padding = torch.full((20000, 30000), .125, dtype=torch.bfloat16, device='npu')
    padding_output = torch.empty_like(padding)
    # Native MTE Dispatch is prepared and checked before the TileXR domain/performance window.
    stage('native-mte-correctness')
    native_bytes, native_slice = deep_gemm._C.get_symm_buffer_size_for_mega_moe(
        world, e, capacity, k, h, intermediate, 'fp8xfp4', 'swiglu', shared, 0)
    native_handle = deep_gemm._C.SymmBuffer(rank, world,
        dist.group.WORLD._get_backend(torch.device('npu')).get_hccl_comm_name(rank), native_bytes)
    native_views = native_slice(native_handle)
    native_stats = torch.zeros_like(stats)
    native_records = []
    for case_index, (case_tokens, seed) in enumerate(((256,0),(256,1),(256,0),(128,0),(128,0))):
        native_inputs = (*make_npu_fp8((case_tokens,h),22000+seed+rank),
            *make_topk(case_tokens,k,e,23000+seed+rank,routing='balanced',routing_seed=seed,num_ranks=world,rank_idx=rank))
        signature = hashlib.sha256()
        for value in native_inputs:signature.update(value.contiguous().view(torch.uint8).cpu().numpy().tobytes())
        for target,value in zip(native_views[:4],native_inputs):target[:case_tokens].copy_(value)
        native_output = torch.empty((case_tokens,h),dtype=torch.bfloat16,device='npu')
        native_stats.zero_();native_timer.zero_()
        deep_gemm._C.fp8_fp4_mega_moe(native_output,*weights,*shared_weights,native_stats,
            native_handle,native_handle.buffer_ptrs,rank,capacity,e,k,h,intermediate,shared,
            (1,1,32),'swiglu',10.,True,None,None,True,native_timer,False,0,None,False,'full')
        torch.npu.synchronize()
        fixture = torch.load(args.reference_root/f'rank{rank:04d}'/f'case-{case_index:02d}.pt',map_location='cpu',weights_only=True)
        identity=dict(tokens=case_tokens,routing='balanced',seed=seed,input_sha256=signature.hexdigest(),rank=rank)
        assert fixture['identity']==identity
        torch.testing.assert_close(native_output.cpu(),fixture['output'],rtol=0,atol=0)
        torch.testing.assert_close(native_stats.cpu(),fixture['stats'],rtol=0,atol=0)
        native_records.append(dict(identity,status='PASS',comparison='saved macro0 reference',timer_protocol=11))
    native_timer_api.export_trace(native_timer.cpu().numpy(),directory/'native-mte-timer',rank=rank)
    (directory/'native-mte-correctness.json').write_text(json.dumps(native_records,indent=2))
    dist.barrier()
    try:
        stage('tilexr-domain-initialization')
        with DispatchDomain(RankInfo(rank, world), prefix, tilexr / 'include',
                (e, capacity, k, h, intermediate, shared), 40, True,
                clock_align=True, dispatch_urma=True, urma_ports='6') as domain:
            views = domain.slice_inputs(domain.handle)
            for destination, value in zip(views[:4], (x, sf, routes, scores)):
                destination[:tokens].copy_(value)
            destination = None
            pointers = domain.handle.buffer_ptrs

            def launch(urma=True, out=output, counters=None):
                deep_gemm._C.fp8_fp4_mega_moe(out, *weights, *shared_weights,
                    counters, domain.handle, pointers, rank, capacity, e, k,
                    h, intermediate, shared, (1, 1, 32), 'swiglu', 10.,
                    True, None, None, True, timer, urma, 0, None, False, 'full')

            # 两种 Combine 的 JIT、加载和结果核对都在 profiler 与连续窗口之前。
            stage('jit-and-reference')
            import fcntl
            with (Path(os.environ['DG_JIT_CACHE_DIR']) / 'compile.lock').open('a') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                deep_gemm._C.set_dry_run(True)
                try:
                    launch(counters=stats)
                    launch(False, reference_output, reference_stats)
                finally:
                    deep_gemm._C.set_dry_run(False)
                    fcntl.flock(lock, fcntl.LOCK_UN)
            domain.control.barrier()
            launch(counters=stats)
            torch.npu.synchronize()
            launch(False, reference_output, reference_stats)
            torch.npu.synchronize()
            reference = reference_output.cpu()
            torch.testing.assert_close(output.cpu(), reference, rtol=0, atol=0)
            assert torch.isfinite(reference.float()).all().item()
            routed_per_expert = world * tokens * k // e
            torch.testing.assert_close(stats.cpu(), torch.full((e // world,), routed_per_expert,
                dtype=torch.int32), rtol=0, atol=0)
            torch.testing.assert_close(reference_stats.cpu(), stats.cpu(), rtol=0, atol=0)
            stage('cross-version-correctness')
            reference_dir = args.reference_root / f'rank{rank:04d}'
            if args.variant == 'baseline':
                reference_dir.mkdir(parents=True, exist_ok=False)
            else:
                assert (reference_dir / 'complete.json').is_file(), 'Baseline cases incomplete'
            cases = [(256, 'balanced', 0), (256, 'balanced', 1), (256, 'balanced', 0),
                     (128, 'balanced', 0), (128, 'balanced', 0)]
            correctness_records = []
            for case_index, (case_tokens, routing, seed) in enumerate(cases):
                case_x, case_sf = make_npu_fp8((case_tokens, h), 22000 + seed + rank)
                case_routes, case_scores = make_topk(case_tokens, k, e, 23000 + seed + rank,
                    routing=routing, routing_seed=seed, num_ranks=world, rank_idx=rank)
                signature = hashlib.sha256()
                for value in (case_x, case_sf, case_routes, case_scores):
                    signature.update(value.contiguous().view(torch.uint8).cpu().numpy().tobytes())
                for destination, value in zip(views[:4], (case_x, case_sf, case_routes, case_scores)):
                    destination[:case_tokens].copy_(value)
                case_output = torch.empty((case_tokens, h), dtype=torch.bfloat16, device='npu')
                stage('balanced-case-' + str(case_index) + '-launch')
                stats.zero_()
                timer.zero_()
                launch(out=case_output, counters=stats)
                torch.npu.synchronize()
                actual_case, actual_stats = case_output.cpu(), stats.cpu()
                assert torch.isfinite(actual_case.float()).all().item()
                global_counts = torch.bincount(case_routes.cpu().flatten(), minlength=e).to(torch.int32)
                domain.control.all_reduce(global_counts)
                expected_stats = global_counts.reshape(world, -1)[rank].contiguous()
                torch.testing.assert_close(actual_stats, expected_stats, rtol=0, atol=0)
                identity = dict(tokens=case_tokens, routing=routing, seed=seed,
                    input_sha256=signature.hexdigest(), rank=rank)
                fixture = reference_dir / f'case-{case_index:02d}.pt'
                if args.variant == 'baseline':
                    assert not fixture.exists()
                    torch.save(dict(identity=identity, output=actual_case, stats=actual_stats), fixture)
                else:
                    saved_case = torch.load(fixture, map_location='cpu', weights_only=True)
                    assert saved_case['identity'] == identity
                    torch.testing.assert_close(actual_case, saved_case['output'], rtol=0, atol=0)
                    torch.testing.assert_close(actual_stats, saved_case['stats'], rtol=0, atol=0)
                correctness_records.append(dict(identity, status='PASS',
                    comparison='saved macro0 receiver' if args.variant == 'candidate' else 'reference creation'))
            if args.variant == 'baseline':
                (reference_dir / 'complete.json').write_text(json.dumps(correctness_records, indent=2))
            (directory / 'correctness.json').write_text(json.dumps(correctness_records, indent=2))
            stage('restoring-performance-inputs')
            for destination, value in zip(views[:4], (x, sf, routes, scores)):
                destination[:tokens].copy_(value)
            destination = None
            stats.zero_()
            timer.zero_()
            launch(counters=stats)
            torch.npu.synchronize()
            torch.testing.assert_close(output.cpu(), reference, rtol=0, atol=0)
            del case_x, case_sf, case_routes, case_scores, case_output, actual_case, actual_stats
            for _ in range(10):
                launch()
            torch.npu.synchronize()
            alignment_records = []
            stage('aligned-timer-traces')
            deep_gemm._C._clock_align_sleep_until(0, domain.clock.release)
            torch.npu.synchronize()
            for sample in range(3):
                timer.zero_()
                with domain.clock.launch('EP64 full timer capture') as (alignment, before):
                    before()
                    launch()
                torch.npu.synchronize()
                events = export_trace(timer.cpu().numpy(), directory / f'timer-trace-{sample}', rank=rank,
                                      clock_alignment=alignment)
                assert events > 0, 'Missing fine-grained timer events'
                alignment_records.append(dict(alignment))
            timer.zero_()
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
            # 对齐只在AllReduce/exp窗口之前进行，连续30次调用不加等待。
            stage('profiler-preparation')
            with domain.clock.launch('EP64 continuous window pre-release') as (alignment, before):
                before()
            alignment_records.append(dict(alignment))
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
            stage('post-capture-validation')
            torch.testing.assert_close(actual, reference, rtol=0, atol=0)
            package_headers = headers_digest(Path(deep_gemm.__file__).resolve().parent / 'include')
            source_headers = headers_digest(source / 'deep_gemm/include')
            assert package_headers == source_headers, '安装包与源码头文件不一致'
            assert source_headers == expected_headers
            extension = Path(deep_gemm._C.__file__)
            metadata = dict(rank=rank, local_rank=local_rank, world_size=world,
                worker_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                chunk_payload_dma=True, static_full_route_reduce=True, chunk_payload_rows=4, merged_pr1_revision='1a33e56f7f8ac4f681458bc978d9107e78fc0543',native_mte_correctness=native_records,
                host_build=build_identity,resource_locks_used=False,goal_deadline_utc='2026-12-17T19:01:49Z',
                hccl_npu_socket_port_range=os.environ['HCCL_NPU_SOCKET_PORT_RANGE'],
                hidden=h, intermediate_hidden=intermediate, experts=e, shared_experts=shared,
                topk=k, batch_size=tokens, allocation_capacity=capacity, op_mode='full', routing='balanced',
                activation='swiglu', activation_clamp=10., output_dtype='bfloat16',
                activation_dtype='float8_e4m3fn', input_scale_dtype=str(sf.dtype),
                routing_index_dtype=str(routes.dtype), routing_score_dtype=str(scores.dtype), routed_weight_dtype='packed_fp4',
                shared_weight_dtype='float8_e4m3fn', recipe=[1, 1, 32],
                dispatch='tilexr-urma', combine='tilexr-urma-v0', low_latency=True,
                timer=bool(args.timer), clock_align=True, clock_alignment=alignment_records, clock_scope='before AllReduce/exp window; no per-call waits', urma_ports='6', transport_info=domain.transport_info, padding_shape=[20000, 30000],
                task_queue_enable=os.environ.get('TASK_QUEUE_ENABLE'),
                padding_dtype='bfloat16', padding_calls=20, submitted_calls=30,
                padding_prepare_warmup_calls=1, allreduce_prepare_calls=1,
                allreduce_prepare_synchronizations=1, ra_owner='HCCL; TileXR explicit attach',
                performance_expert_statistics=False, preparation_expert_counts=stats.cpu().tolist(),
                discarded_calls=5, retained_calls=25,
                sequence='AllReduce -> torch.npu.synchronize -> 20 exp -> 30 full',
                measurement='profiler raw kernel/task records; no per-call event',
                synchronization='one explicit synchronize after AllReduce; profiler stop after final submission',
                correctness='MTE Combine exact; five balanced receiver cases and expert counts; candidate exact against saved macro0 outputs; final capture exact',
                correctness_cases=correctness_records, variant=args.variant,
                macro0_reference_revision='cace93c23b49dd91d9cdec49e59d297d7ab6abc2',
                readiness_probe_origin_revision='a7bd0da602334cb98a2873b79493addd44039d98',
                timeout_diagnostics=False,
                metadata_load_policy="NORMAL_LAST_VICTIM",epoch_load_policy="NOTALLOC_KEEP",
                metadata_policy_probe_origin="0d6a3da5497d6090e32cad34795255a4de16cd3c",
                metadata_policy_probe_kernel_sha256=policy_proof['probe_kernel_sha256'],
                consumed_metadata_clear="baseline Scalar stores",
                macro0_reference_header_sha256='f0080e2af5fab28d7611256f8d6da5c3d034247071fd87385ca0abaf8f684ea9',
                validation_scope='balanced 256/128 only; uniform256 macro0 timeout remains unresolved in separate run-baseline-01',
                excluded_failure_receipt='recvbench-v1-ep64-control/baseline-failure-receipts.json',
                workspace_with_clock_bytes=workspace_with_clock, sdk_payload_bytes=sdk_payload_bytes,
                timer_protocol=5,
                receive_block_boundary='successful cursor query through initialization, flags, copies, reorder, progress publication and MTE3 drain',
                deepgemm_revision='f14e5a51c58805e8cc6af0d3cf2cc99847a5e5bc',
                checkpoint_revision='5acbd76447fd6e7380fe79923ab28ee60c6e89c0',
                base_revision='d7a9c0e0bb9272b58fe77649b59d9cbf31d5d64f',
                source_adjustments='CANN9.2 host SYRK guard only; reused byte-identical b9d29c2 Host extension',
                whole_source_unmodified=False, host_compatibility=compatibility,
                tilexr_revision='365cb557d05ffa9d94e5d04b41596d08a3df0385',
                timer_diagnostic_samples=3, timer_in_performance=True, tilexr_fast_wqe_version=1,
                dispatch_implementation='PR3 TileXR fast-WQE v1; vector checks and three-slot pipeline macro' + str(int(args.variant == 'candidate')),
                torch_version=torch.__version__, torch_npu_version=importlib.metadata.version('torch_npu'),
                cann_root=os.environ.get('ASCEND_HOME_PATH'),
                header_sha256=package_headers, source_header_sha256=source_headers,
                extension_path=str(extension),
                extension_sha256=hashlib.sha256(extension.read_bytes()).hexdigest(),
                tilexr_library_sha256=hashlib.sha256((prefix / 'lib64/libtile-comm.so').read_bytes()).hexdigest(),
                end_to_end_latency='not measured', aiv_metadata_time='separate timer trace; not task duration')
            (directory / 'capture.json').write_text(json.dumps(metadata, indent=2))
            views = None
        stage('destroying-process-group')
        dist.destroy_process_group()
        stage('complete')
    except BaseException:
        stage('failed')
        import traceback
        traceback.print_exc()
        raise


if __name__ == '__main__':
    main()
