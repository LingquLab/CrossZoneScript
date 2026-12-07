"""FM16 pair2_strict plain/diagnostic paired clock-aligned profile, seed1."""

import argparse
import importlib.util
import json
import os

import sys
import statistics
from pair2_strict_profile_analysis import record,pipes
from pathlib import Path
from reference import make_fp8_input,make_weights,run_expert_gemm_from_entries
from npu_pair2_strict_verify import ordered_golden,fp32_golden,model_error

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
    os.environ["DEEPEP_UBX_EP16_PAIR2_STRICT_FM_CORES"] = "16"
    torch.npu.set_device(rank)
    torch.set_num_threads(1)
    os.environ["RANK"] = str(rank)
    os.environ["WORLD_SIZE"] = str(WORLD)
    os.environ["MASTER_ADDR"] = args.master_addr
    os.environ["MASTER_PORT"] = str(args.master_port)
    os.environ["DEEPEP_SHMEM_ENDPOINT"] = args.shmem_endpoint
    os.environ["DEEPEP_LL_BACKEND"] = "rdma"
    os.environ["DEEPEP_UBX_EP16_COMBINE_META"] = "1"
    os.environ["DEEPEP_UBX_EP16_COMBINE_PATH"] = "pair2_strict"
    os.environ["DEEPEP_UBX_EP16_COMBINE_MODE"] = "v2"

    control = StoreGroup.from_env(timeout=120, standalone=True, namespace="pair2_strict_combine_clock")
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
            clock_align_lead_us=args.clock_align_lead_us,
            clock_align_interval_us=1000,
            clock_align_timeout_secs=10,
            clock_align_max_pair_error_ns=None,
        )
        # Initialize runtime.low_latency_comm_args via one quick dispatch before clock_alignment_state().
        init_routes = st.make_routes(WORLD, 32, TOPK, EXPERTS, seed=args.seed, route="normal")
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

        for bs in args.batches:
            routes = st.make_routes(WORLD, bs, TOPK, EXPERTS, seed=args.seed, route="normal")
            entries = st.expert_entries(routes, EXPERTS, WORLD, rank)
            counts = [len(rows) for rows in entries]
            x_cpu,sc_cpu=make_fp8_input(rank,bs)
            x_npu=(x_cpu.npu(),sc_cpu.npu())
            idx_npu = torch.tensor(routes[rank], dtype=torch.int64, device=device)
            weights=make_weights(bs,1,signed=True)
            w_npu=weights[rank].contiguous().npu()

            control.barrier(f"disp_bs{bs}")
            recv, _, _, handle, ev = buf.dispatch(
                x_npu, topk_idx=idx_npu, topk_weights=w_npu,
                num_experts=EXPERTS, num_max_tokens_per_rank=bs,
                do_expand=True, do_cpu_sync=False, do_handle_copy=True,
            )
            ev.current_stream_wait()
            torch.npu.synchronize()
            expert_out,_=run_expert_gemm_from_entries(recv[0],routes,rank,bs)

            for mode in ("plain","diag"):
                if mode=="diag":
                    backing=torch.zeros(64*56*64+64,dtype=torch.int64,device=device)
                    offset=((-backing.data_ptr())%512)//8
                    diagnostics=backing[offset:offset+64*56*64].view(64,56,64)
                    assert diagnostics.data_ptr()%512==0
                    diagnostics.record_stream(stream)
                else:diagnostics=None
                handle._ubx_pair2_strict_profile=diagnostics
                os.environ["DEEPEP_UBX_EP16_COMBINE_MODE"] = "v2"
                control.barrier(f"warm_{mode}_bs{bs}")
                for _ in range(4):
                    _, _, ev = buf.combine(expert_out, handle, topk_weights=None)
                    ev.current_stream_wait()
                torch.npu.synchronize()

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
                win = st.clock_window(state, st_args, f"comb_{mode}_bs{bs}", 3)
                model = st.ll_clock_model.reanchor(model, win)
                models = st.host_gather(st_args, model, f"reanchor_{mode}_bs{bs}")
                base = st.reference_base(models, st_args.clock_align_lead_us)
                targets = [base + i * interval for i in range(ITERS)]
                table = [st.ll_clock_model.local_deadline(model, t) for t in targets]

                with torch.npu.stream(stream):
                    records.fill_(-1)
                    deadlines.copy_(torch.tensor(table, dtype=torch.int64, device=device))
                stream.synchronize()

                pdir = work_dir / f"{mode}_bs{bs}" / f"rank_{rank:03d}"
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

                wait_rows=records.cpu().tolist()
                evidence=st.validate_wait_records(wait_rows,iterations=ITERS,cores=cores,words=words,
                    stride_words=stride_words,batch_tag=batch_tag,table=table,rank=rank,label=f'pair2_strict_{mode}_{bs}')
                actual=kept[-1][0].cpu()
                golden=ordered_golden(routes,weights,x_cpu,rank,bs)
                assert torch.equal(actual,golden),(rank,bs,'ordered BF16 reference')
                (pdir/'clock-records.json').write_text(json.dumps(dict(model=model,table=table,records=wait_rows),default=lambda x:x.tolist()))
                rows = st.profiler_kernel_records(
                    pdir,
                    (st.WAIT_PROFILER_ENTRY, "combine_ep16_pair2_strict_jit"),
                    logical={st.WAIT_PROFILER_ENTRY: st.WAIT_PROFILER_ENTRY, "combine_ep16_pair2_strict_jit": "combine_ep16_pair2_strict_jit"},
                )
                combs = [r["duration"] for r in rows if r["logical"] == "combine_ep16_pair2_strict_jit"]
                if len(combs) != ITERS:
                    raise RuntimeError(f"rank {rank} {mode} bs{bs}: expected {ITERS} combine_ep16_pair2_strict_jit tasks, got {len(combs)}")
                gathered = st.host_gather(st_args, combs, f"perf_{mode}_bs{bs}")
                errors=model_error(actual,fp32_golden(routes,weights,x_cpu,rank,bs))
                all_errors=st.host_gather(st_args,errors,f"errors_{mode}_{bs}")
                stage_data=dict(pipes=pipes(pdir))
                if diagnostics is not None:
                    cpu_cube=diagnostics.cpu()
                    torch.save(cpu_cube,pdir/'stage-cube.pt')
                    stage_data=record(cpu_cube.tolist(),rank,bs,combs,float(native.low_latency_clock_cycles_per_second),16)
                    stage_data['pipes']=pipes(pdir)
                (pdir/'rank-samples.json').write_text(json.dumps(combs))
                (pdir/'rank-stages.json').write_text(json.dumps(stage_data))
                all_stages=st.host_gather(st_args,stage_data,f'stages_{mode}_{bs}')
                if rank == 0:
                    stats = [st.sample_stats(vals) for vals in gathered]
                    means = [x["mean_us"] for x in stats]
                    p50s = [x["p50_us"] for x in stats]
                    p99s = [x["p99_us"] for x in stats]
                    out_summary[f"{mode}_bs{bs}"] = {
                        "slow_mean": round(max(means), 2),
                        "tail10_slow_mean": round(max(sum(vals[40:50])/10 for vals in gathered),2),
                        "slow_rank": means.index(max(means)),
                        "rank_samples": gathered,
                        "rank_stages": all_stages,
                        "correctness_reference": "ordered_bf16_pair2_strict",
                        "model_accuracy_status": "UNASSESSED",
                        "seed": args.seed,
                        "model_error_ranks": all_errors,
                        "clock_align_lead_us":args.clock_align_lead_us,
                        "control_mask":int(os.environ.get("DEEPEP_UBX_EP16_PAIR2_STRICT_CONTROL_MASK","0")),
                        "fm_cores":int(os.environ.get('DEEPEP_UBX_EP16_PAIR2_STRICT_FM_CORES','16')),
                        "clock_records_verified": ITERS*cores*WORLD,
                        "max_abs": 0.0,
                        "med_mean": round(statistics.median(means), 2),
                        "slow_p50": round(max(p50s), 2),
                        "slow_p99": round(max(p99s), 2),
                    }
                if rank==0:Path(args.out).write_text(json.dumps(out_summary,indent=2)+"\n")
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
    p.add_argument("--clock-align-lead-us",type=int,default=1000000,choices=[1000000,2000000,3000000])
    p.add_argument("--seed",type=int,default=1,choices=[1])
    p.add_argument("--batches",type=int,nargs="+",default=[32,64,128],choices=[32,64,128])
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
