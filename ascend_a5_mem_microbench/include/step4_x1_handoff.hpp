#pragma once

// Copyright (c) 2026, MegaMoE Single-NPU Memory Contention Microbenchmark Suite.
// Step 4: Core Data-Plane Producer (AIV X1/SF1 copy) & Consumer (AIC GMM1 left-matrix read).
//   - 4a / 4b (kStep4a_X1Copy):
//       1:1 mirror of commit 8c5164f mte_copy_routed_block_payload:
//       128 rows x 5280 B (H=5120, sf=160), 3-stage UB ring (COPY_ROWS=4 -> 3 x 21120 B = 63.36 KiB),
//       MTE2 NOTALLOC_DROP read -> two strided asc_copy_ub2gm_align writes to X1 and SF1 using StoreMode
//       (M0=WTShare, M1=NORMAL_LAST_VICTIM, M2=NOTALLOC_CLEAN, M3=NORMAL_FIRST_VICTIM).
//       Supports K = 1,2,4,8 helpers/block, num_blocks = 1..6 concurrent blocks, and Probes A/B/C/D/N.
//   - 4c (kStep4c_X1HandoffGmm):
//       True cross-domain AIV Producer -> optional gap (0 or 25 us + Probe D flush) -> K_aic AIC Consumer.
//       AIC reads the 128 x 5120 X1 (640 KiB) + SF1 (20 KiB) via 20 K-steps of copy_gm_to_l1 (128x256)
//       + copy_gm_to_l1_mx, matching gmm_kernel.hpp:499!
//       sub_mode == 0: All K_aic AICs read concurrently.
//       sub_mode == 1: AIC 0 prefetches X1/SF1 once (HBM -> L2), then AICs 1..K_aic-1 read concurrently.

#ifdef __CCE__

#include <cstdint>
#include <deep_gemm/ascend.hpp>

#include "bench_common.hpp"
#include "device_primitives.hpp"
#include "interferers.hpp"

namespace a5_mem_bench::dev {

inline constexpr uint32_t kS4StageBytes = kCopyRowsPerStage * kRowStrideBytes;  // 4 * 5280 = 21120 B (32B aligned)

// Shared 3-stage COPY_ROWS=4 helper copying [row_begin, row_begin + num_rows) of block blk_id
// from interleaved inbox (5280 B/row, NOTALLOC_DROP) to split X1 (5120 B/row) + SF1 (160 B/row).
__aicore__ inline void copy_routed_slice_3stage(
    uint64_t inbox_blk_base,
    uint64_t x1_blk_base,
    uint64_t sf1_blk_base,
    uint32_t row_begin,
    uint32_t num_rows,
    asc_store_l2_cache_mode st_mode
) {
    if (num_rows == 0u) return;

    constexpr PipeEvent<PIPE_MTE2, PIPE_MTE3> ev_full{0u};   // stages 0, 1, 2
    constexpr PipeEvent<PIPE_MTE3, PIPE_MTE2> ev_empty{3u};  // stages 3, 4, 5
    for (uint32_t s = 0u; s < kCopyStages; ++s) {
        notify<PIPE_MTE3, PIPE_MTE2>(ev_empty, s);
    }

    uint32_t st = 0u;
    uint32_t m = 0u;
    while (m < num_rows) {
        const uint32_t pack = (num_rows - m < kCopyRowsPerStage) ? (num_rows - m) : kCopyRowsPerStage;
        const uint32_t r0 = row_begin + m;
        auto* ub_st = reinterpret_cast<__ubuf__ uint8_t*>(static_cast<uintptr_t>(st * kS4StageBytes));

        wait<PIPE_MTE3, PIPE_MTE2>(ev_empty, st);
        const uint32_t in_bytes = pack * kRowStrideBytes;
        deep_gemm::copy_gm_to_ub(
            ub_st,
            reinterpret_cast<__gm__ uint8_t*>(
                static_cast<uintptr_t>(inbox_blk_base + static_cast<uint64_t>(r0) * kRowStrideBytes)),
            1u, in_bytes, in_bytes, asc_load_l2_cache_mode::NOTALLOC_DROP);
        notify<PIPE_MTE2, PIPE_MTE3>(ev_full, st);

        wait<PIPE_MTE2, PIPE_MTE3>(ev_full, st);
        asc_copy_ub2gm_align(
            reinterpret_cast<__gm__ uint8_t*>(
                static_cast<uintptr_t>(x1_blk_base + static_cast<uint64_t>(r0) * kHidden)),
            ub_st, pack, kHidden, st_mode, kHidden, kRowStrideBytes);
        asc_copy_ub2gm_align(
            reinterpret_cast<__gm__ uint8_t*>(
                static_cast<uintptr_t>(sf1_blk_base + static_cast<uint64_t>(r0) * kSfBytes)),
            ub_st + kHidden, pack, kSfBytes, st_mode, kSfBytes, kRowStrideBytes);
        notify<PIPE_MTE3, PIPE_MTE2>(ev_empty, st);

        st = (st + 1u == kCopyStages) ? 0u : (st + 1u);
        m += pack;
    }

    // Consume all 3 trailing ev_empty tokens (exact 1:1 balance, drains all MTE3 writes)
    for (uint32_t s = 0u; s < kCopyStages; ++s) {
        wait<PIPE_MTE3, PIPE_MTE2>(ev_empty, s);
    }
    pipe_fence<PIPE_MTE3, PIPE_S>(6u);
    dsb_ddr();
}

// Step 4a / 4b: Pure Producer AIV copy under self-scaling (K=1..8, num_blocks=1..6) & Probes A/B/C/D/N.
__aicore__ inline void run_step4a_x1_copy_aiv(const BenchArgs& args, uint32_t aiv_idx) {
    const uint32_t n_dut = args.dut_cores;
    const uint32_t n_int = args.int_cores;

    if (aiv_idx >= 32u) {
        const uint32_t int_rank = aiv_idx - 32u;
        if (int_rank < n_int) {
            auto* out = reinterpret_cast<__gm__ WorkerOutSlot*>(static_cast<uintptr_t>(args.aiv_out_gm)) + aiv_idx;
            run_interferer_aiv(args, int_rank, n_int, n_dut, 0u, out);
        }
        return;
    }

    if (aiv_idx >= n_dut || n_dut == 0u) return;

    auto* ctrl = reinterpret_cast<__gm__ BenchSyncCtrl*>(static_cast<uintptr_t>(args.sync_ctrl_gm));
    auto* out = reinterpret_cast<__gm__ WorkerOutSlot*>(static_cast<uintptr_t>(args.aiv_out_gm)) + aiv_idx;

    const uint32_t n_blks = (args.num_blocks >= 1u) ? args.num_blocks : 1u;
    const uint32_t k_per_blk = (n_dut >= n_blks) ? (n_dut / n_blks) : 1u;
    const uint32_t blk_id = aiv_idx / k_per_blk;
    const uint32_t sub_id = aiv_idx % k_per_blk;

    const uint32_t rows_per_core = kBlockM / k_per_blk;
    const uint32_t row_begin = sub_id * rows_per_core;
    const uint32_t num_rows = (sub_id + 1u == k_per_blk) ? (kBlockM - row_begin) : rows_per_core;

    const uint64_t inbox_blk = args.dut_src_gm + static_cast<uint64_t>(blk_id) * kBlockPayloadBytes;
    const uint64_t x1_blk = args.dut_dst_gm + static_cast<uint64_t>(blk_id) * kBlockXBytes;
    const uint64_t sf1_blk = args.dut_aux_gm + static_cast<uint64_t>(blk_id) * kBlockSfBytes;
    const asc_store_l2_cache_mode st_mode = decode_store_mode(args.store_mode);

    const uint64_t t_start = dut_sync_start(ctrl, n_dut, n_int, 15000ull);
    copy_routed_slice_3stage(inbox_blk, x1_blk, sf1_blk, row_begin, num_rows, st_mode);
    const uint64_t t_end = now_cycle();

    dut_signal_done(ctrl);
    // Bidirectional bytes: read (num_rows * 5280) + write (num_rows * 5280)
    const uint64_t bidir_bytes = static_cast<uint64_t>(num_rows) * kRowStrideBytes * 2ull;
    write_out_slot(out, t_start, t_end, bidir_bytes, 0ull, 0ull, blk_id, 1u);
}

// Step 4c (AIV side): 4 Producer AIVs (aiv 0..3) write 1 block (660 KiB) into X1/SF1,
// then optionally run Probe D L2 eviction on aiv [32..32+n_int) during args.delay_us before AICs read.
__aicore__ inline void run_step4c_handoff_aiv(const BenchArgs& args, uint32_t aiv_idx) {
    auto* ctrl = reinterpret_cast<__gm__ BenchSyncCtrl*>(static_cast<uintptr_t>(args.sync_ctrl_gm));
    const uint32_t n_prod = (args.dut_aux_cores >= 1u) ? args.dut_aux_cores : 4u;
    const uint32_t n_aic = args.dut_cores;
    const uint32_t n_int = args.int_cores;

    // Optional interferer / gap-flusher AIVs on [32, 32 + n_int)
    if (aiv_idx >= 32u) {
        const uint32_t int_rank = aiv_idx - 32u;
        if (int_rank < n_int) {
            auto* out = reinterpret_cast<__gm__ WorkerOutSlot*>(static_cast<uintptr_t>(args.aiv_out_gm)) + aiv_idx;
            if (args.flush_during_gap != 0u) {
                // Wait until Producer AIVs finish writing X1/SF1, then blast Probe D writes during the gap
                while (load32(&ctrl->producer_done_cnt) < n_prod) {
                    spin_cycles(32u);
                }
                // Stop when all AIC consumers finish (dut_done_cnt == n_aic)
                run_interferer_aiv(args, int_rank, n_int, n_aic, 0u, out);
            } else {
                // Continuous background interferer throughout both Producer & Consumer
                run_interferer_aiv(args, int_rank, n_int, n_aic, 0u, out);
            }
        }
        return;
    }

    if (aiv_idx >= n_prod) return;

    auto* out = reinterpret_cast<__gm__ WorkerOutSlot*>(static_cast<uintptr_t>(args.aiv_out_gm)) + aiv_idx;
    const uint32_t rows_per_core = kBlockM / n_prod;
    const uint32_t row_begin = aiv_idx * rows_per_core;
    const uint32_t num_rows = (aiv_idx + 1u == n_prod) ? (kBlockM - row_begin) : rows_per_core;
    const asc_store_l2_cache_mode st_mode = decode_store_mode(args.store_mode);

    // Wait for continuous interferer only if flush_during_gap == 0
    const uint32_t wait_int = (args.flush_during_gap == 0u) ? n_int : 0u;
    const uint64_t t_start = dut_sync_start(ctrl, n_prod, wait_int, 15000ull);

    copy_routed_slice_3stage(args.dut_src_gm, args.dut_dst_gm, args.dut_aux_gm,
                             row_begin, num_rows, st_mode);
    const uint64_t t_end = now_cycle();

    const uint32_t prev = atomic_add32(&ctrl->producer_done_cnt, 1u);
    if (prev + 1u == n_prod) {
        const uint64_t gap_cyc = static_cast<uint64_t>(args.delay_us) * kCyclesPerUs + 2000ull;
        store64(&ctrl->t_consumer_go_cycle, now_cycle() + gap_cyc);
        dsb_ddr();
    }

    const uint64_t bidir_bytes = static_cast<uint64_t>(num_rows) * kRowStrideBytes * 2ull;
    write_out_slot(out, t_start, t_end, bidir_bytes, t_end - t_start, 0ull, 0ull, 1u);
}

// Helper: AIC reads full 128 x 5120 X1 (640 KiB) + 128 x 160 SF1 (20 KiB) into L1 via
// 20 K-steps of kBlockM=128, kBlockK=256 (2-stage L1 double-buffered, matches gmm_kernel.hpp:499!).
__aicore__ inline void aic_read_x1_block_l1(
    uint64_t x1_gm,
    uint64_t sf1_gm,
    asc_load_l2_cache_mode ld_mode
) {
    using namespace deep_gemm;
    constexpr uint32_t kStages = 2u;
    constexpr l1_ptr<float8_e4m3_t, Major::K> kL1A{kBlockM, kGmmBlockK, 0u};
    constexpr l1_ptr<int16_t> kL1SFA{kBlockM, 4u, kL1A.offset(kStages)};  // 256/64 = 4 SF pairs/chunk

    constexpr PipeEvent<PIPE_MTE2, PIPE_S> ev_done{0u};  // 0, 1
    constexpr PipeEvent<PIPE_S, PIPE_MTE2> ev_free{2u};  // 2, 3
    notify<PIPE_S, PIPE_MTE2>(ev_free, 0u);
    notify<PIPE_S, PIPE_MTE2>(ev_free, 1u);

    for (uint32_t k_step = 0u; k_step < kGmmKSteps; ++k_step) {
        const uint32_t st = k_step & 1u;
        const uint32_t k_idx = k_step * kGmmBlockK;
        const uint32_t sf_pair_idx = k_idx / 64u;

        wait<PIPE_S, PIPE_MTE2>(ev_free, st);
        copy_gm_to_l1(
            kL1A[st],
            gm_ptr<float8_e4m3_t, Major::K>(kHidden, static_cast<uintptr_t>(x1_gm + k_idx)),
            kBlockM, kGmmBlockK, ld_mode);
        copy_gm_to_l1_mx(
            kL1SFA[st],
            gm_ptr<int16_t, Major::K>(kSfBytes / 2u, static_cast<uintptr_t>(sf1_gm + sf_pair_idx * 2u)),
            kBlockM, 4u, ld_mode);
        notify<PIPE_MTE2, PIPE_S>(ev_done, st);

        if (k_step >= 1u) {
            const uint32_t prev_st = (k_step - 1u) & 1u;
            wait<PIPE_MTE2, PIPE_S>(ev_done, prev_st);
            notify<PIPE_S, PIPE_MTE2>(ev_free, prev_st);
        }
    }
    // Drain final in-flight stage and consume both ev_free tokens
    const uint32_t last_st = (kGmmKSteps - 1u) & 1u;
    wait<PIPE_MTE2, PIPE_S>(ev_done, last_st);
    notify<PIPE_S, PIPE_MTE2>(ev_free, last_st);
    wait<PIPE_S, PIPE_MTE2>(ev_free, 0u);
    wait<PIPE_S, PIPE_MTE2>(ev_free, 1u);
    asc_sync_pipe(PIPE_ALL);
}

// Step 4c (AIC side): K_aic AIC cores read the left-matrix X1/SF1 block after Producer AIV finishes.
__aicore__ inline void run_step4c_handoff_aic(const BenchArgs& args, uint32_t aic_idx) {
    const uint32_t n_aic = args.dut_cores;
    if (aic_idx >= n_aic || n_aic == 0u) return;

    auto* ctrl = reinterpret_cast<__gm__ BenchSyncCtrl*>(static_cast<uintptr_t>(args.sync_ctrl_gm));
    auto* out = reinterpret_cast<__gm__ WorkerOutSlot*>(static_cast<uintptr_t>(args.aic_out_gm)) + aic_idx;
    const asc_load_l2_cache_mode ld_mode = decode_load_mode(args.l2_read_mode);

    // Wait for Producer AIVs to publish t_consumer_go_cycle, then spin ONLY on local clock
    uint64_t t_go = 0ull;
    while ((t_go = load64(&ctrl->t_consumer_go_cycle)) == 0ull) {
        spin_cycles(32u);
    }
    while (now_cycle() < t_go) {}

    uint64_t t_start = 0ull;
    uint64_t t_end = 0ull;
    uint64_t aux_a = 0ull;
    uint64_t aux_b = 0ull;

    if (args.sub_mode == 1u && n_aic > 1u) {
        // Prefetch-once then concurrent reuse:
        //   AIC 0 reads X1/SF1 first (pulling HBM -> L2), then wakes AICs 1..n_aic-1!
        if (aic_idx == 0u) {
            t_start = now_cycle();
            aic_read_x1_block_l1(args.dut_dst_gm, args.dut_aux_gm, ld_mode);
            t_end = now_cycle();
            aux_a = t_end - t_start;
            store32(&ctrl->consumer_ready_cnt, 1u);
            dsb_ddr();
        } else {
            while (load32(&ctrl->consumer_ready_cnt) == 0u) {
                spin_cycles(16u);
            }
            t_start = now_cycle();
            aic_read_x1_block_l1(args.dut_dst_gm, args.dut_aux_gm, ld_mode);
            t_end = now_cycle();
            aux_b = t_end - t_start;
        }
    } else {
        // Concurrent launch: all K_aic AIC cores read the same 660 KiB X1/SF1 block simultaneously
        t_start = now_cycle();
        aic_read_x1_block_l1(args.dut_dst_gm, args.dut_aux_gm, ld_mode);
        t_end = now_cycle();
        aux_b = t_end - t_start;
    }

    dut_signal_done(ctrl);
    write_out_slot(out, t_start, t_end, kBlockPayloadBytes, aux_a, aux_b, aic_idx, 3u);
}

}  // namespace a5_mem_bench::dev

#endif  // __CCE__
