#pragma once

// Copyright (c) 2026, MegaMoE Single-NPU Memory Contention Microbenchmark Suite.
// Step 0:
//   - 0a (kStep0a_ProbeCalib): Calibrate exact GB/s of Probes A, B, C, D, N across core counts.
//   - 0b (kStep0b_L2CapSweep): Measure Ascend A5 L2 effective write-allocate capacity cliff
//     (NORMAL_FIRST_VICTIM writes from 16 MiB to 80 MiB, matching Pool W W1[0]+W1[1]).

#ifdef __CCE__

#include <cstdint>
#include <deep_gemm/ascend.hpp>

#include "bench_common.hpp"
#include "device_primitives.hpp"
#include "interferers.hpp"

namespace a5_mem_bench::dev {

__aicore__ inline void run_step0a_probe_calib(const BenchArgs& args, uint32_t aiv_idx) {
    if (aiv_idx >= args.int_cores) return;
    auto* out = reinterpret_cast<__gm__ WorkerOutSlot*>(static_cast<uintptr_t>(args.aiv_out_gm)) + aiv_idx;
    const uint32_t iters = (args.iters >= 4u) ? args.iters : 64u;
    run_interferer_aiv(args, aiv_idx, args.int_cores, 0u, iters, out);
}

// Step 0b: N_dut AIVs (default 16) write args.sweep_bytes total using NORMAL_FIRST_VICTIM
// into a fresh, cold address space with 2-stage 64 KiB ping-pong MTE3 writes.
// When sweep_bytes exceeds A5's effective L2 write-allocate capacity, dirty writeback to HBM
// triggers and effective write bandwidth drops sharply (~30%+).
__aicore__ inline void run_step0b_l2_cap_sweep(const BenchArgs& args, uint32_t aiv_idx) {
    const uint32_t n_dut = args.dut_cores;
    if (aiv_idx >= n_dut || n_dut == 0u) return;

    auto* ctrl = reinterpret_cast<__gm__ BenchSyncCtrl*>(static_cast<uintptr_t>(args.sync_ctrl_gm));
    auto* out = reinterpret_cast<__gm__ WorkerOutSlot*>(static_cast<uintptr_t>(args.aiv_out_gm)) + aiv_idx;

    constexpr uint32_t kChunk = kProbeChunkBytes;  // 64 KiB
    auto* ub0 = reinterpret_cast<__ubuf__ uint8_t*>(0u);
    auto* ub1 = reinterpret_cast<__ubuf__ uint8_t*>(kChunk);

    // Seed UB once before synchronization
    deep_gemm::copy_gm_to_ub(ub0, reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(args.int_hot_l2_gm)),
                             1u, kChunk, kChunk, asc_load_l2_cache_mode::NOTALLOC_DROP);
    deep_gemm::copy_gm_to_ub(ub1, reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(args.int_hot_l2_gm)),
                             1u, kChunk, kChunk, asc_load_l2_cache_mode::NOTALLOC_DROP);
    pipe_fence<PIPE_MTE2, PIPE_MTE3>(5u);

    const uint64_t total_chunks = args.sweep_bytes / kChunk;
    const uint64_t my_chunks = (total_chunks + n_dut - 1ull - aiv_idx) / n_dut;
    if (my_chunks == 0ull) {
        (void)dut_sync_start(ctrl, n_dut, 0u, 15000ull);
        write_out_slot(out, 0ull, 0ull, 0ull, 0ull, 0ull, 0ull, 1u);
        return;
    }

    const asc_store_l2_cache_mode st_mode = decode_store_mode(args.store_mode);
    const uint64_t base_dst = args.int_buf_b_gm;

    constexpr PipeEvent<PIPE_MTE3, PIPE_S> ev_done{0u};
    constexpr PipeEvent<PIPE_S, PIPE_MTE3> ev_free{2u};
    notify<PIPE_S, PIPE_MTE3>(ev_free, 0u);
    notify<PIPE_S, PIPE_MTE3>(ev_free, 1u);

    const uint64_t t_start = dut_sync_start(ctrl, n_dut, 0u, 15000ull);

    auto issue_w = [&](uint64_t k, uint32_t st) __aicore__ {
        // Interleave chunks across cores by core index so L2 banks are spread evenly
        const uint64_t g_chunk = k * n_dut + aiv_idx;
        auto* dst = reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(base_dst + g_chunk * kChunk));
        auto* src = (st == 0u) ? ub0 : ub1;
        wait<PIPE_S, PIPE_MTE3>(ev_free, st);
        deep_gemm::copy_ub_to_gm(dst, src, 1u, kChunk, kChunk, st_mode);
        notify<PIPE_MTE3, PIPE_S>(ev_done, st);
    };

    issue_w(0ull, 0u);
    if (my_chunks >= 2ull) {
        issue_w(1ull, 1u);
        for (uint64_t k = 2ull; k < my_chunks; ++k) {
            const uint32_t st = static_cast<uint32_t>(k & 1u);
            wait<PIPE_MTE3, PIPE_S>(ev_done, st);
            notify<PIPE_S, PIPE_MTE3>(ev_free, st);
            issue_w(k, st);
        }
        wait<PIPE_MTE3, PIPE_S>(ev_done, 0u);
        notify<PIPE_S, PIPE_MTE3>(ev_free, 0u);
        wait<PIPE_MTE3, PIPE_S>(ev_done, 1u);
        notify<PIPE_S, PIPE_MTE3>(ev_free, 1u);
    } else {
        wait<PIPE_MTE3, PIPE_S>(ev_done, 0u);
        notify<PIPE_S, PIPE_MTE3>(ev_free, 0u);
    }
    wait<PIPE_S, PIPE_MTE3>(ev_free, 0u);
    wait<PIPE_S, PIPE_MTE3>(ev_free, 1u);

    asc_sync_pipe(PIPE_ALL);
    dsb_ddr();
    const uint64_t t_end = now_cycle();

    write_out_slot(out, t_start, t_end, my_chunks * kChunk, 0ull, 0ull, my_chunks, 1u);
}

}  // namespace a5_mem_bench::dev

#endif  // __CCE__
