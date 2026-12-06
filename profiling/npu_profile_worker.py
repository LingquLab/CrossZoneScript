"""16-rank clock-aligned NPUGraph + torch_npu.profiler pure kernel benchmark for combine_ep16_jit (V0/V1/V2)."""

import argparse
import importlib.util
import json
import os
import sys
import statistics
from profile_analysis import rank_record, case_summary, pipe_metrics
from pathlib import Path

WORLD = 16
HIDDEN = 3584
TOPK = 8
EXPERTS = 384
ITERS = 50


def load_st(path):
    spec = importlib.util.spec_from_file_location("st_ll", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def worker(rank, args):
    import torch
    import torch_npu
    import deep_ep
    from deep_ep._store import StoreGroup

    st = load_st(args.st_path)
    torch.npu.set_device(rank)
    torch.set_num_threads(1)
    os.environ["RANK"] = str(rank)
    os.environ["WORLD_SIZE"] = str(WORLD)
    os.environ["MASTER_ADDR"] = args.master_addr
    os.environ["MASTER_PORT"] = str(args.master_port)
    os.environ["DEEPEP_SHMEM_ENDPOINT"] = args.shmem_endpoint
    os.environ["DEEPEP_LL_BACKEND"] = "rdma"
    os.environ["DEEPEP_UBX_EP16_COMBINE_META"] = "1"

    control = StoreGroup.from_env(timeout=120, standalone=True, namespace="ubx_combine_stage_profile")
    buf = None
    try:
        buf = deep_ep.ElasticBuffer(
            group=control,
            num_bytes=8 << 30,
            num_max_tokens_per_rank=128,
            hidden=0,
            num_topk=0,
            explicitly_destroy=True,
            num_cpu_timeout_secs=120,
            use_1g_huge_pages=False,
        )
        # Minimal args namespace compatible with st.calibrate_clock_model / st.clock_window / st.reference_base
        st_args = argparse.Namespace(
            case_id=0,
            group_backend="tcpstore",
            control_group=control,
            trace_rank=rank,
            trace_ops=False,
            clock_align=True,
            clock_align_mode="graph",
            clock_align_samples=64,
            clock_align_warmup_samples=8,
            clock_align_calibration_windows=3,
            clock_align_calibration_gap_secs=1.0,
            clock_align_model_max_age_secs=120.0,
            clock_align_lead_us=1000000,
            clock_align_interval_us=1000,
            clock_align_timeout_secs=10,
            clock_align_max_pair_error_ns=None,
        )
        # Initialize runtime.low_latency_comm_args via one quick dispatch before clock_alignment_state().
        init_routes = st.make_routes(WORLD, 32, TOPK, EXPERTS, seed=1, route="normal")
        init_x = (
            st.payload([rank] * 32, range(32), HIDDEN, torch.bfloat16).to(torch.float8_e4m3fn).npu(),
            st.fp8_scales([rank] * 32, range(32), HIDDEN, "int32").npu(),
        )
        init_idx = torch.tensor(init_routes[rank], dtype=torch.int64, device=f"npu:{rank}")
        init_w = (torch.arange(1, TOPK + 1, dtype=torch.float32) / 32).repeat(32, 1).contiguous().npu()
        _, _, _, _, init_ev = buf.dispatch(
            init_x, topk_idx=init_idx, topk_weights=init_w,
            num_experts=EXPERTS, num_max_tokens_per_rank=32,
            do_expand=True, do_cpu_sync=False, do_handle_copy=True,
        )
        init_ev.current_stream_wait()
        torch.npu.synchronize()

        state = st.clock_alignment_state(buf)
        native, runtime = state["native"], state["runtime"]
        words, stride_words = st.clock_wait_table_contract(native)
        cores = int(native.low_latency_core_config()["active_aiv"])
        device = f"npu:{runtime.device}"
        stream = runtime.stream
        deadlines = torch.zeros((ITERS,), dtype=torch.int64, device=device)
        records = torch.full((ITERS, cores, stride_words), -1, dtype=torch.int64, device=device)
        batch_tag = 1

        # Warmup clock_wait_table once
        with torch.npu.stream(stream):
            native.low_latency_clock_wait_table(runtime.native, deadlines, ITERS, 0, records, batch_tag, False, stream.npu_stream)
        torch.npu.synchronize()

        # Calibrate clock model once (re-anchored per mode/bs!)
        model, models, _ = st.calibrate_clock_model(state, st_args, "combine")
        interval = int(st_args.clock_align_interval_us) * 1000
        work_dir = Path(args.work_dir)
        out_summary = {}

        for bs in (32, 64, 128):
            routes = st.make_routes(WORLD, bs, TOPK, EXPERTS, seed=1, route="normal")
            entries = st.expert_entries(routes, EXPERTS, WORLD, rank)
            counts = [len(rows) for rows in entries]
            x_bf16 = st.payload([rank] * bs, range(bs), HIDDEN, torch.bfloat16)
            x_npu = (
                x_bf16.to(torch.float8_e4m3fn).npu(),
                st.fp8_scales([rank] * bs, range(bs), HIDDEN, "int32").npu(),
            )
            idx_npu = torch.tensor(routes[rank], dtype=torch.int64, device=device)
            w_npu = (torch.arange(1, TOPK + 1, dtype=torch.float32) / 32).repeat(bs, 1).contiguous().npu()

            control.barrier(f"disp_bs{bs}")
            recv, _, _, handle, ev = buf.dispatch(
                x_npu, topk_idx=idx_npu, topk_weights=w_npu,
                num_experts=EXPERTS, num_max_tokens_per_rank=bs,
                do_expand=True, do_cpu_sync=False, do_handle_copy=True,
            )
            ev.current_stream_wait()
            torch.npu.synchronize()
            expert_out = st.prepare_experts(recv, counts, rank, EXPERTS, WORLD, torch.bfloat16)

            for mode in ("v1", "v2"):
                os.environ["DEEPEP_UBX_EP16_COMBINE_MODE"] = mode
                for instrument in (False, True):
                    diagnostics=torch.zeros((64,56,128),dtype=torch.int64,device=device) if instrument else None
                    handle._ubx_combine_profile=diagnostics
                    control.barrier(f"warm_{mode}_bs{bs}_{instrument}")
                    for _ in range(4):
                        warm_out, _, ev = buf.combine(expert_out, handle, topk_weights=None)
                        ev.current_stream_wait()
                    torch.npu.synchronize()
                    warm_golden=st.expected_combine(routes,rank,HIDDEN,torch.bfloat16)
                    torch.testing.assert_close(warm_out.cpu(),warm_golden,rtol=0,atol=0 if mode=="v1" else 0.015625)

                    graph = torch.npu.NPUGraph()
                    kept = []
                    with torch.npu.graph(graph, stream=stream):
                        for idx in range(ITERS):
                            native.low_latency_clock_wait_table(
                                runtime.native, deadlines, ITERS, idx, records, batch_tag, True, stream.npu_stream
                            )
                            kept.append(buf.combine(expert_out, handle, topk_weights=None))
                    torch.npu.synchronize()

                    # Re-anchor clock model right before profiled replay
                    win = st.clock_window(state, st_args, f"comb_{mode}_bs{bs}_{instrument}", 3)
                    model = st.ll_clock_model.reanchor(model, win)
                    models = st.host_gather(st_args, model, f"reanchor_{mode}_bs{bs}_{instrument}")
                    base = st.reference_base(models, st_args.clock_align_lead_us)
                    targets = [base + i * interval for i in range(ITERS)]
                    table = [st.ll_clock_model.local_deadline(model, t) for t in targets]

                    with torch.npu.stream(stream):
                        records.fill_(-1)
                        deadlines.copy_(torch.tensor(table, dtype=torch.int64, device=device))
                    stream.synchronize()

                    pdir = work_dir / f"{mode}_bs{bs}_{instrument}" / f"rank_{rank:03d}"
                    pdir.mkdir(parents=True, exist_ok=True)
                    with torch_npu.profiler.profile(
                        schedule=torch_npu.profiler.schedule(wait=0, warmup=0, active=1, repeat=1, skip_first=0),
                        on_trace_ready=torch_npu.profiler.tensorboard_trace_handler(str(pdir)),
                        experimental_config=torch_npu.profiler._ExperimentalConfig(
                            aic_metrics=torch_npu.profiler.AiCMetrics.PipeUtilization,
                            profiler_level=torch_npu.profiler.ProfilerLevel.Level1,
                            export_type=torch_npu.profiler.ExportType.Text,
                            l2_cache=False, data_simplification=False,
                        ),
                        profile_memory=True, with_stack=False, with_flops=False, with_modules=False,
                    ) as prof:
                        with torch.npu.stream(stream):
                            graph.replay()
                        torch.npu.synchronize()
                        prof.step()

                    rows = st.profiler_kernel_records(
                        pdir,
                        (st.WAIT_PROFILER_ENTRY, "combine_ep16_jit"),
                        logical={st.WAIT_PROFILER_ENTRY: st.WAIT_PROFILER_ENTRY, "combine_ep16_jit": "combine_ep16_jit"},
                    )
                    combs = [r["duration"] for r in rows if r["logical"] == "combine_ep16_jit"]
                    if len(combs) != ITERS:
                        raise RuntimeError(f"rank {rank} {mode} bs{bs}: expected {ITERS} combine_ep16_jit tasks, got {len(combs)}")
                    actual = kept[-1][0].cpu()
                    golden = st.expected_combine(routes, rank, HIDDEN, torch.bfloat16)
                    torch.testing.assert_close(actual, golden, rtol=0, atol=0 if mode=="v1" else 0.015625)
                    raw_path=pdir / "stage-records.pt"
                    if instrument:
                        cpu_records=diagnostics.cpu()
                        torch.save(dict(records=cpu_records,clock_model=model,kernel_durations_us=combs),raw_path)
                        local=rank_record(cpu_records.tolist(),rank,bs,mode,combs,pdir,model)
                    else:
                        local=dict(rank=rank,kernel50_us=statistics.mean(combs),
                                   kernel10_us=statistics.mean(combs[40:50]),pipes=pipe_metrics(pdir))
                    (pdir/"rank-analysis.json").write_text(json.dumps(local,indent=2))
                    gathered=st.host_gather(st_args,local,f"profile_{mode}_bs{bs}_{instrument}")
                    if not instrument:
                        plain_ranks=gathered
                    elif rank==0:
                        out_summary[f"{mode}_bs{bs}"]=case_summary(gathered,plain_ranks)
                        Path(args.out).write_text(json.dumps(out_summary,indent=2)+"\n")
                    del graph, kept

        if rank == 0:
            Path(args.out).write_text(json.dumps(out_summary, indent=2) + "\n", encoding="utf-8")
        control.barrier("done")
    except Exception as exc:
        control.abort(exc)
        raise
    finally:
        if buf is not None:
            try:
                buf.destroy()
            except Exception:
                pass
        try:
            control.close()
        except Exception:
            pass


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--st-path", required=True)
    p.add_argument("--work-dir", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--master-addr", default="127.0.0.1")
    p.add_argument("--master-port", type=int, default=29631)
    p.add_argument("--shmem-endpoint", default="tcp://127.0.0.1:29632")
    args = p.parse_args()
    import torch.multiprocessing as mp
    mp.spawn(worker, args=(args,), nprocs=WORLD, join=True)


if __name__ == "__main__":
    main()
