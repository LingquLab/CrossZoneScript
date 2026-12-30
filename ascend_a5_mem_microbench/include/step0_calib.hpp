#pragma once

// Copyright (c) 2026, MegaMoE Single-NPU Memory Contention Microbenchmark Suite.
// Step 0:
//   - 0a (kStep0a_ProbeCalib): Calibrate exact GB/s of Probes A, B, C, D, N across core counts.
//   - 0b (kStep0b_L2CapSweep): 16 AIV NORMAL_FIRST_VICTIM write sweep (16..80 MiB).
//   - 0c (kStep0c_L2CapReadback): TRUE L2 capacity cliff measurement!
//       Phase 1: 16 AIVs write S MiB (8..128 MiB) using NORMAL_LAST_VICTIM into fresh GM.
//       Phase 2: Immediately, ALL 32 AICs stream-read back all S MiB via copy_gm_to_l1
//                (128 x 256, NORMAL_LAST_VICTIM). Because 32 AICs pull ~4+ TB/s from L2 vs
//                ~2.5 TB/s from HBM (no 82 GB/s AIV cap!), the exact S where readback BW drops
//                sharply pinpoints Ascend A5's true physical L2 effective capacity!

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

__aicore__ inline void run_step0b_l2_cap_sweep(const BenchArgs& args, uint32_t aiv_idx) {
    const uint32_t n_dut = args.dut_cores;
    if (aiv_idx >= n_dut || n_dut == 0u) return;

    auto* ctrl = reinterpret_cast<__gm__ BenchSyncCtrl*>(static_cast<uintptr_t>(args.sync_ctrl_gm));
    auto* out = reinterpret_cast<__gm__ WorkerOutSlot*>(static_cast<uintptr_t>(args.aiv_out_gm)) + aiv_idx;

    constexpr uint32_t kChunk = kProbeChunkBytes;  // 64 KiB
    auto* ub0 = reinterpret_cast<__ubuf__ uint8_t*>(0u);
    auto* ub1 = reinterpret_cast<__ubuf__ uint8_t*>(kChunk);

    deep_gemm::copy_gm_to_ub(ub0, reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(args.int_hot_l2_gm)),
                             1u, kChunk, kChunk, asc_load_l2_cache_mode::NOTALLOC_DROP);
    deep_gemm::copy_gm_to_ub(ub1, reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(args.int_hot_l2_gm)),
                             1u, kChunk, kChunk, asc_load_l2_cache_mode::NOTALLOC_DROP);
    pipe_fence<PIPE_MTE2, PIPE_MTE3>(5u);

    // sub_mode == 4u: Step 0z cross-die read Normal vs NotAlloc 3-phase verification
    //   32 AIV0 (kSpreadSub0): c0..15 in DDie 0, c16..31 in DDie 1.
    //   Region A = [0, S) MiB (40 MiB), Region B = [64, 64+S) MiB (aligned to same mod-16M sets!).
    //   Phase 1: DDie 0 warms A (clean read); DDie 1 warms B (store_mode==0: clean read, ==1: dirty write).
    //   Phase 2: DDie 0 cross-die reads B using decode_load_mode(l2_read_mode), timed -> aux_a!
    //   Phase 3 (verify_mode = delay_us):
    //     0 = DDie 0 re-reads its own A (checks if A was evicted from L2_0)
    //     1 = DDie 1 re-reads its own B (checks if B was invalidated/evicted from L2_1)
    //     2 = DDie 0 re-reads B a 2nd time (checks if B was cached into L2_0)
    if (args.sub_mode == 4u) {
        const uint64_t s_chunks = args.sweep_bytes / kChunk;  // e.g., 40 MiB = 640 chunks
        const uint64_t my_chunks = s_chunks / 16ull;          // 40 chunks = 2.5 MiB / core
        const uint32_t lane = aiv_idx & 15u;
        const bool is_die0 = (aiv_idx < 16u);
        const uint64_t base_a = args.int_buf_b_gm;
        const uint64_t base_b = args.int_buf_b_gm + (64ull * 1024ull * 1024ull);

        auto stream_read = [&](uint64_t region_base, asc_load_l2_cache_mode mode) __aicore__ -> uint64_t {
            constexpr PipeEvent<PIPE_MTE2, PIPE_S> ev_done{0u};
            constexpr PipeEvent<PIPE_S, PIPE_MTE2> ev_free{2u};
            notify<PIPE_S, PIPE_MTE2>(ev_free, 0u);
            notify<PIPE_S, PIPE_MTE2>(ev_free, 1u);
            const uint64_t ts = now_cycle();
            auto issue = [&](uint64_t k, uint32_t st) __aicore__ {
                const uint64_t off = (static_cast<uint64_t>(lane) * my_chunks + k) * kChunk;
                auto* src = reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(region_base + off));
                auto* dst = (st == 0u) ? ub0 : ub1;
                wait<PIPE_S, PIPE_MTE2>(ev_free, st);
                deep_gemm::copy_gm_to_ub(dst, src, 1u, kChunk, kChunk, mode);
                notify<PIPE_MTE2, PIPE_S>(ev_done, st);
            };
            issue(0ull, 0u);
            issue(1ull, 1u);
            for (uint64_t k = 2ull; k < my_chunks; ++k) {
                const uint32_t st = static_cast<uint32_t>(k & 1u);
                wait<PIPE_MTE2, PIPE_S>(ev_done, st);
                notify<PIPE_S, PIPE_MTE2>(ev_free, st);
                issue(k, st);
            }
            wait<PIPE_MTE2, PIPE_S>(ev_done, 0u);
            notify<PIPE_S, PIPE_MTE2>(ev_free, 0u);
            wait<PIPE_MTE2, PIPE_S>(ev_done, 1u);
            notify<PIPE_S, PIPE_MTE2>(ev_free, 1u);
            wait<PIPE_S, PIPE_MTE2>(ev_free, 0u);
            wait<PIPE_S, PIPE_MTE2>(ev_free, 1u);
            asc_sync_pipe(PIPE_ALL);
            return now_cycle() - ts;
        };

        auto stream_write = [&](uint64_t region_base, asc_store_l2_cache_mode mode) __aicore__ -> uint64_t {
            constexpr PipeEvent<PIPE_MTE3, PIPE_S> ev_done{0u};
            constexpr PipeEvent<PIPE_S, PIPE_MTE3> ev_free{2u};
            notify<PIPE_S, PIPE_MTE3>(ev_free, 0u);
            notify<PIPE_S, PIPE_MTE3>(ev_free, 1u);
            const uint64_t ts = now_cycle();
            auto issue = [&](uint64_t k, uint32_t st) __aicore__ {
                const uint64_t off = (static_cast<uint64_t>(lane) * my_chunks + k) * kChunk;
                auto* dst = reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(region_base + off));
                auto* src = (st == 0u) ? ub0 : ub1;
                wait<PIPE_S, PIPE_MTE3>(ev_free, st);
                deep_gemm::copy_ub_to_gm(dst, src, 1u, kChunk, kChunk, mode);
                notify<PIPE_MTE3, PIPE_S>(ev_done, st);
            };
            issue(0ull, 0u);
            issue(1ull, 1u);
            for (uint64_t k = 2ull; k < my_chunks; ++k) {
                const uint32_t st = static_cast<uint32_t>(k & 1u);
                wait<PIPE_MTE3, PIPE_S>(ev_done, st);
                notify<PIPE_S, PIPE_MTE3>(ev_free, st);
                issue(k, st);
            }
            wait<PIPE_MTE3, PIPE_S>(ev_done, 0u);
            notify<PIPE_S, PIPE_MTE3>(ev_free, 0u);
            wait<PIPE_MTE3, PIPE_S>(ev_done, 1u);
            notify<PIPE_S, PIPE_MTE3>(ev_free, 1u);
            wait<PIPE_S, PIPE_MTE3>(ev_free, 0u);
            wait<PIPE_S, PIPE_MTE3>(ev_free, 1u);
            asc_sync_pipe(PIPE_ALL);
            return now_cycle() - ts;
        };

        // Phase 1: 32 cores warm A (DDie 0) and B (DDie 1)
        (void)dut_sync_start(ctrl, 32u, 0u, 15000ull);
        if (is_die0) {
            (void)stream_read(base_a, asc_load_l2_cache_mode::NORMAL_LAST_VICTIM);
        } else {
            if (args.store_mode == 1u) {
                (void)stream_write(base_b, asc_store_l2_cache_mode::NORMAL_LAST_VICTIM);
            } else {
                (void)stream_read(base_b, asc_load_l2_cache_mode::NORMAL_LAST_VICTIM);
            }
        }
        dsb_ddr();
        if (atomic_add32(&ctrl->producer_done_cnt, 1u) + 1u == 32u) {
            store64(&ctrl->t_consumer_go_cycle, now_cycle() + 4000ull);
            dsb_ddr();
        }
        uint64_t t_p2 = 0ull;
        while ((t_p2 = load64(&ctrl->t_consumer_go_cycle)) == 0ull) spin_cycles(32u);
        while (now_cycle() < t_p2) {}

        // Phase 2: DDie 0 cross-die reads B with target cache hint
        uint64_t p2_dur = 0ull;
        if (is_die0) {
            p2_dur = stream_read(base_b, decode_load_mode(args.l2_read_mode));
            dsb_ddr();
            if (atomic_add32(&ctrl->int_ready_cnt, 1u) + 1u == 16u) {
                store64(&ctrl->t_int_end_cycle, now_cycle() + 4000ull);
                dsb_ddr();
            }
        }
        uint64_t t_p3 = 0ull;
        while ((t_p3 = load64(&ctrl->t_int_end_cycle)) == 0ull) spin_cycles(32u);
        while (now_cycle() < t_p3) {}

        // Phase 3: Verify impact on A (DDie 0), B (DDie 1), or 2nd read of B (DDie 0)
        const uint32_t vmode = args.delay_us;
        if (vmode == 0u) {
            if (!is_die0) return;
            const uint64_t ts = now_cycle();
            const uint64_t p3_dur = stream_read(base_a, asc_load_l2_cache_mode::NORMAL_LAST_VICTIM);
            write_out_slot(out, ts, ts + p3_dur, my_chunks * kChunk, p2_dur, p3_dur, my_chunks, 1u);
        } else if (vmode == 1u) {
            if (is_die0) {
                // Report p2_dur via role=0? Better: write p2_dur to aiv_out_gm[aiv_idx] with role=6u?
                // Even simpler: store max p2_dur in ctrl->reserved or use role=4? We'll record p2_dur in out with role=6u.
                write_out_slot(out, 0ull, 0ull, my_chunks * kChunk, p2_dur, 0ull, my_chunks, 6u);
                return;
            }
            const uint64_t ts = now_cycle();
            const uint64_t p3_dur = stream_read(base_b, asc_load_l2_cache_mode::NORMAL_LAST_VICTIM);
            write_out_slot(out, ts, ts + p3_dur, my_chunks * kChunk, 0ull, p3_dur, my_chunks, 1u);
        } else {
            if (!is_die0) return;
            const uint64_t ts = now_cycle();
            const uint64_t p3_dur = stream_read(base_b, asc_load_l2_cache_mode::NORMAL_LAST_VICTIM);
            write_out_slot(out, ts, ts + p3_dur, my_chunks * kChunk, p2_dur, p3_dur, my_chunks, 1u);
        }
        return;
    }

    // sub_mode == 2u: 100% steady-state prewarmed L2 hot-write (2 full prewarm rounds -> sync -> timed overwrite)
    // sub_mode == 3u: 100% steady-state prewarmed L2 concurrent R+W (even aiv_idx = L2 read, odd aiv_idx = L2 write)
    if (args.sub_mode == 2u || args.sub_mode == 3u) {
        const bool is_writer = (args.sub_mode == 2u) ? true : ((aiv_idx & 1u) != 0u);
        const uint64_t total_chunks = args.sweep_bytes / kChunk;
        const uint64_t slice_chunks = (total_chunks >= n_dut) ? (total_chunks / n_dut) : 1ull;
        const uint64_t my_base_chunk = static_cast<uint64_t>(aiv_idx) * slice_chunks;
        const uint64_t timed_iters = (args.iters >= 4u) ? static_cast<uint64_t>(args.iters) : 64ull;
        const asc_store_l2_cache_mode st_mode = decode_store_mode(args.store_mode);
        const asc_load_l2_cache_mode ld_mode = asc_load_l2_cache_mode::NORMAL_LAST_VICTIM;
        const uint64_t base_gm = args.int_buf_b_gm;

        // 2 full prewarm passes over each core's entire hot slice to ensure 100% L2 hit
        for (uint32_t pass = 0u; pass < 2u; ++pass) {
            for (uint64_t c = 0ull; c < slice_chunks; ++c) {
                auto* ptr = reinterpret_cast<__gm__ uint8_t*>(
                    static_cast<uintptr_t>(base_gm + (my_base_chunk + c) * kChunk));
                if (is_writer) {
                    deep_gemm::copy_ub_to_gm(ptr, ub0, 1u, kChunk, kChunk, st_mode);
                    pipe_fence<PIPE_MTE3, PIPE_MTE3>(5u);
                } else {
                    deep_gemm::copy_gm_to_ub(ub0, ptr, 1u, kChunk, kChunk, ld_mode);
                    pipe_fence<PIPE_MTE2, PIPE_MTE2>(5u);
                }
            }
        }
        asc_sync_pipe(PIPE_ALL);

        const uint64_t t_start = dut_sync_start(ctrl, n_dut, 0u, 15000ull);
        if (is_writer) {
            constexpr PipeEvent<PIPE_MTE3, PIPE_S> ev_done{0u};
            constexpr PipeEvent<PIPE_S, PIPE_MTE3> ev_free{2u};
            notify<PIPE_S, PIPE_MTE3>(ev_free, 0u);
            notify<PIPE_S, PIPE_MTE3>(ev_free, 1u);
            auto issue_w2 = [&](uint64_t k, uint32_t st) __aicore__ {
                const uint64_t c = k % slice_chunks;
                auto* dst = reinterpret_cast<__gm__ uint8_t*>(
                    static_cast<uintptr_t>(base_gm + (my_base_chunk + c) * kChunk));
                auto* src = (st == 0u) ? ub0 : ub1;
                wait<PIPE_S, PIPE_MTE3>(ev_free, st);
                deep_gemm::copy_ub_to_gm(dst, src, 1u, kChunk, kChunk, st_mode);
                notify<PIPE_MTE3, PIPE_S>(ev_done, st);
            };
            issue_w2(0ull, 0u);
            issue_w2(1ull, 1u);
            for (uint64_t k = 2ull; k < timed_iters; ++k) {
                const uint32_t st = static_cast<uint32_t>(k & 1u);
                wait<PIPE_MTE3, PIPE_S>(ev_done, st);
                notify<PIPE_S, PIPE_MTE3>(ev_free, st);
                issue_w2(k, st);
            }
            wait<PIPE_MTE3, PIPE_S>(ev_done, 0u);
            notify<PIPE_S, PIPE_MTE3>(ev_free, 0u);
            wait<PIPE_MTE3, PIPE_S>(ev_done, 1u);
            notify<PIPE_S, PIPE_MTE3>(ev_free, 1u);
            wait<PIPE_S, PIPE_MTE3>(ev_free, 0u);
            wait<PIPE_S, PIPE_MTE3>(ev_free, 1u);
        } else {
            constexpr PipeEvent<PIPE_MTE2, PIPE_S> ev_done{0u};
            constexpr PipeEvent<PIPE_S, PIPE_MTE2> ev_free{2u};
            notify<PIPE_S, PIPE_MTE2>(ev_free, 0u);
            notify<PIPE_S, PIPE_MTE2>(ev_free, 1u);
            auto issue_r2 = [&](uint64_t k, uint32_t st) __aicore__ {
                const uint64_t c = k % slice_chunks;
                auto* src = reinterpret_cast<__gm__ uint8_t*>(
                    static_cast<uintptr_t>(base_gm + (my_base_chunk + c) * kChunk));
                auto* dst = (st == 0u) ? ub0 : ub1;
                wait<PIPE_S, PIPE_MTE2>(ev_free, st);
                deep_gemm::copy_gm_to_ub(dst, src, 1u, kChunk, kChunk, ld_mode);
                notify<PIPE_MTE2, PIPE_S>(ev_done, st);
            };
            issue_r2(0ull, 0u);
            issue_r2(1ull, 1u);
            for (uint64_t k = 2ull; k < timed_iters; ++k) {
                const uint32_t st = static_cast<uint32_t>(k & 1u);
                wait<PIPE_MTE2, PIPE_S>(ev_done, st);
                notify<PIPE_S, PIPE_MTE2>(ev_free, st);
                issue_r2(k, st);
            }
            wait<PIPE_MTE2, PIPE_S>(ev_done, 0u);
            notify<PIPE_S, PIPE_MTE2>(ev_free, 0u);
            wait<PIPE_MTE2, PIPE_S>(ev_done, 1u);
            notify<PIPE_S, PIPE_MTE2>(ev_free, 1u);
            wait<PIPE_S, PIPE_MTE2>(ev_free, 0u);
            wait<PIPE_S, PIPE_MTE2>(ev_free, 1u);
        }
        asc_sync_pipe(PIPE_ALL);
        const uint64_t t_end = now_cycle();
        write_out_slot(out, t_start, t_end, timed_iters * kChunk, is_writer ? 1ull : 0ull, 0ull, timed_iters, 1u);
        return;
    }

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
    const bool contig_w = (args.same_addr != 0u);
    const uint64_t w_q = total_chunks / n_dut;
    const uint64_t w_r = total_chunks % n_dut;
    const uint64_t w_slice_base = static_cast<uint64_t>(aiv_idx) * w_q + ((aiv_idx < w_r) ? static_cast<uint64_t>(aiv_idx) : w_r);

    auto issue_w = [&](uint64_t k, uint32_t st) __aicore__ {
        const uint64_t g_chunk = contig_w ? (w_slice_base + k) : (k * n_dut + aiv_idx);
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
    const uint64_t t_pipe = now_cycle();
    dsb_ddr();
    const uint64_t t_ddr = now_cycle();

    if (args.sub_mode == 1u) {
        write_out_slot(out, t_start, t_pipe, my_chunks * kChunk, t_ddr - t_start, t_ddr - t_pipe, my_chunks, 1u);
    } else {
        write_out_slot(out, t_start, t_ddr, my_chunks * kChunk, 0ull, 0ull, my_chunks, 1u);
    }
}

// Step 0r helper: compute (is_active, is_writer, slice_id, total_active) identically on AIC & AIV
__aicore__ inline void step0r_role(
    const BenchArgs& args, bool is_aic, uint32_t idx,
    bool& is_active, bool& is_writer, uint32_t& slice_id, uint32_t& total_active
) {
    is_active = false;
    is_writer = false;
    slice_id = 0u;
    const uint32_t layout = args.delay_us;
    if (layout == 1u) {
        total_active = 32u;
        if (is_aic) return;
        const uint32_t sub = idx >> 5u;
        const uint32_t blk = idx & 31u;
        const uint32_t r_blk = (blk < 16u) ? (2u * blk) : (2u * (blk - 16u) + 1u);
        if (r_blk < 16u) {
            is_active = true;
            is_writer = (sub == 1u);
            slice_id = 32u + r_blk;
        }
        return;
    }
    if (layout == 2u) {
        const uint32_t m = args.store_mode;
        total_active = (m >= 4u) ? 64u : 96u;
        if (is_aic) {
            is_active = true;
            is_writer = (m == 2u || m == 3u || m == 5u);
            slice_id = idx;
        } else {
            const uint32_t sub = idx >> 5u;
            const uint32_t blk = idx & 31u;
            if (m >= 4u && sub == 1u) return;
            is_active = true;
            if (m == 0u)      is_writer = (sub == 1u);
            else if (m == 1u) is_writer = true;
            else if (m == 2u) is_writer = false;
            else if (m == 3u) is_writer = (sub == 1u);
            else if (m == 4u) is_writer = false;
            else              is_writer = true;
            slice_id = (sub == 0u) ? (32u + blk) : (64u + blk);
        }
        return;
    }
    // layout == 0u: Die-balanced spread across independent BIUs
    const uint32_t n_aic_r = args.dut_cores;
    const uint32_t n_aic_w = args.dut_aux_cores;
    const uint32_t n_aiv_r = args.int_cores;
    const uint32_t n_aiv_w = args.iters;
    total_active = n_aic_r + n_aic_w + n_aiv_r + n_aiv_w;
    if (is_aic) {
        const uint32_t r_blk = (idx < 16u) ? (2u * idx) : (2u * (idx - 16u) + 1u);
        if (r_blk < n_aic_r) {
            is_active = true;
            is_writer = false;
            slice_id = r_blk;
        } else if (r_blk < n_aic_r + n_aic_w) {
            is_active = true;
            is_writer = true;
            slice_id = r_blk;
        }
    } else {
        const uint32_t sub = idx >> 5u;
        const uint32_t blk = idx & 31u;
        const uint32_t r_blk = (blk < 16u) ? (2u * blk) : (2u * (blk - 16u) + 1u);
        if (n_aiv_r + n_aiv_w <= 32u) {
            if (sub != 0u) return;
            if (r_blk < n_aiv_r) {
                is_active = true;
                is_writer = false;
                slice_id = 32u + r_blk;
            } else if (r_blk < n_aiv_r + n_aiv_w) {
                is_active = true;
                is_writer = true;
                slice_id = 32u + r_blk;
            }
        } else {
            if (sub == 0u && r_blk < n_aiv_r) {
                is_active = true;
                is_writer = false;
                slice_id = 32u + r_blk;
            } else if (sub == 1u && r_blk < n_aiv_w) {
                is_active = true;
                is_writer = true;
                slice_id = 64u + r_blk;
            }
        }
    }
}

// Step 0v helper: map chunk index for contiguous or 16 MiB-strided 4 MiB packing
__aicore__ inline uint64_t step0v_chunk_off(uint64_t g_chunk, bool stride_16m) {
    constexpr uint64_t kChunk = kProbeChunkBytes;  // 64 KiB
    if (!stride_16m) return g_chunk * kChunk;
    const uint64_t grp = g_chunk >> 6u;     // 64 * 64 KiB = 4 MiB per group
    const uint64_t in_grp = g_chunk & 63ull;
    return grp * (16ull * 1024ull * 1024ull) + in_grp * kChunk;
}

// Step 0c (AIV phase): 16 or 32 AIVs write args.sweep_bytes into int_buf_b_gm via NORMAL_LAST_VICTIM,
// then release all 32 AICs to read back the ENTIRE written region at ~4+ TB/s L2 vs ~2.5 TB/s HBM.
// When args.sub_mode == 1u (pure clean-read L2 total capacity test, ZERO dirty lines), AIVs exit immediately.
__aicore__ inline void run_step0c_l2_readback_aiv(const BenchArgs& args, uint32_t aiv_idx) {
    if (args.sub_mode == 21u) {
        // Step 0f: 2x2 Factorial Decoupling (Engine: AIV vs AIC) x (Access Pattern: 1D Linear vs 2D Burst vs ColStrip/Fractal)
        //   delay_us: bits[3:0]=prod_pat, bits[7:4]=cons_pat, bit8=two_pass_warm
        //   patterns: 0=AIV_1D_64K_R, 1=AIV_2D_256x256B_R, 2=AIV_ColStrip_8x128x64B_R, 3=AIV_ColStrip_8x128x64B_W,
        //             4=AIC_1D_64K_R, 5=AIC_2D_256x256B_R, 6=AIC_ND2NZ_128x512_R, 7=AIC_ND2NZ_2x128x256_R,
        //             8=AIC_Fixpipe_128x128_W, 9=AIC_ColStrip_8x128x64B_R
        const uint32_t n_c = args.dut_cores;
        if (aiv_idx >= n_c || n_c == 0u) return;
        const uint32_t prod_pat = args.delay_us & 0xFu;
        const uint32_t cons_pat = (args.delay_us >> 4u) & 0xFu;
        const bool two_pass     = ((args.delay_us >> 8u) & 1u) != 0u;
        const bool prod_is_aic  = (prod_pat >= 4u);
        const bool cons_is_aic  = (cons_pat >= 4u);
        if (prod_is_aic && cons_is_aic) return;

        auto* ctrl = reinterpret_cast<__gm__ BenchSyncCtrl*>(static_cast<uintptr_t>(args.sync_ctrl_gm));
        auto* out  = reinterpret_cast<__gm__ WorkerOutSlot*>(static_cast<uintptr_t>(args.aiv_out_gm)) + aiv_idx;
        constexpr uint32_t kChunk = kProbeChunkBytes;  // 64 KiB
        const uint64_t total_chunks = args.sweep_bytes / kChunk;
        const uint64_t my_chunks = total_chunks / n_c;
        const uint64_t s_base = static_cast<uint64_t>(aiv_idx) * my_chunks;
        const uint64_t base_gm = args.int_buf_b_gm;
        auto* ub0 = reinterpret_cast<__ubuf__ uint8_t*>(0u);
        auto* ub1 = reinterpret_cast<__ubuf__ uint8_t*>(kChunk);

        if (prod_pat == 3u) {
            deep_gemm::copy_gm_to_ub(ub0, reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(args.int_hot_l2_gm)),
                                     1u, kChunk, kChunk, asc_load_l2_cache_mode::NOTALLOC_DROP);
            deep_gemm::copy_gm_to_ub(ub1, reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(args.int_hot_l2_gm)),
                                     1u, kChunk, kChunk, asc_load_l2_cache_mode::NOTALLOC_DROP);
            pipe_fence<PIPE_MTE2, PIPE_MTE3>(5u);
        }

        auto run_aiv_pat = [&](uint32_t pat, asc_load_l2_cache_mode ld_mode, asc_store_l2_cache_mode st_mode) __aicore__ -> uint64_t {
            if (pat == 3u) {
                constexpr PipeEvent<PIPE_MTE3, PIPE_S> ev_done{0u};
                constexpr PipeEvent<PIPE_S, PIPE_MTE3> ev_free{2u};
                notify<PIPE_S, PIPE_MTE3>(ev_free, 0u);
                notify<PIPE_S, PIPE_MTE3>(ev_free, 1u);
                const uint64_t ts = now_cycle();
                auto issue_w = [&](uint64_t k, uint32_t st) __aicore__ {
                    auto* gm = reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(base_gm + (s_base + k) * kChunk));
                    auto* ub = (st == 0u) ? ub0 : ub1;
                    wait<PIPE_S, PIPE_MTE3>(ev_free, st);
                    for (uint32_t col = 0u; col < 8u; ++col) {
                        asc_copy_ub2gm_align(gm + col * 64u, ub + col * 8192u, 128u, 64u, st_mode, 512u, 64u);
                    }
                    notify<PIPE_MTE3, PIPE_S>(ev_done, st);
                };
                issue_w(0ull, 0u);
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
                wait<PIPE_S, PIPE_MTE3>(ev_free, 0u);
                wait<PIPE_S, PIPE_MTE3>(ev_free, 1u);
                asc_sync_pipe(PIPE_ALL);
                dsb_ddr();
                return now_cycle() - ts;
            }
            constexpr PipeEvent<PIPE_MTE2, PIPE_S> ev_done{0u};
            constexpr PipeEvent<PIPE_S, PIPE_MTE2> ev_free{2u};
            notify<PIPE_S, PIPE_MTE2>(ev_free, 0u);
            notify<PIPE_S, PIPE_MTE2>(ev_free, 1u);
            const uint64_t ts = now_cycle();
            auto issue_r = [&](uint64_t k, uint32_t st) __aicore__ {
                auto* gm = reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(base_gm + (s_base + k) * kChunk));
                auto* ub = (st == 0u) ? ub0 : ub1;
                wait<PIPE_S, PIPE_MTE2>(ev_free, st);
                if (pat == 0u) {
                    deep_gemm::copy_gm_to_ub(ub, gm, 1u, kChunk, kChunk, ld_mode);
                } else if (pat == 1u) {
                    deep_gemm::copy_gm_to_ub(ub, gm, 256u, 256u, 256u, ld_mode);
                } else {
                    for (uint32_t col = 0u; col < 8u; ++col) {
                        asc_copy_gm2ub_align(ub + col * 8192u, gm + col * 64u, 128u, 64u, 0, 0, false, ld_mode, 512u, 64u);
                    }
                }
                notify<PIPE_MTE2, PIPE_S>(ev_done, st);
            };
            issue_r(0ull, 0u);
            issue_r(1ull, 1u);
            for (uint64_t k = 2ull; k < my_chunks; ++k) {
                const uint32_t st = static_cast<uint32_t>(k & 1u);
                wait<PIPE_MTE2, PIPE_S>(ev_done, st);
                notify<PIPE_S, PIPE_MTE2>(ev_free, st);
                issue_r(k, st);
            }
            wait<PIPE_MTE2, PIPE_S>(ev_done, 0u);
            notify<PIPE_S, PIPE_MTE2>(ev_free, 0u);
            wait<PIPE_MTE2, PIPE_S>(ev_done, 1u);
            notify<PIPE_S, PIPE_MTE2>(ev_free, 1u);
            wait<PIPE_S, PIPE_MTE2>(ev_free, 0u);
            wait<PIPE_S, PIPE_MTE2>(ev_free, 1u);
            asc_sync_pipe(PIPE_ALL);
            return now_cycle() - ts;
        };

        uint64_t p1_dur = 0ull;
        if (!prod_is_aic) {
            (void)dut_sync_start(ctrl, n_c, 0u, 15000ull);
            const uint32_t passes = two_pass ? 2u : 1u;
            for (uint32_t p = 0u; p < passes; ++p) {
                p1_dur = run_aiv_pat(prod_pat, decode_load_mode(args.l2_read_mode), decode_store_mode(args.store_mode));
            }
            if (atomic_add32(&ctrl->producer_done_cnt, 1u) + 1u == n_c) {
                store64(&ctrl->t_consumer_go_cycle, now_cycle() + 4000ull);
                dsb_ddr();
            }
            if (cons_is_aic) return;
        }
        uint64_t t_go = 0ull;
        while ((t_go = load64(&ctrl->t_consumer_go_cycle)) == 0ull) spin_cycles(32u);
        while (now_cycle() < t_go) {}
        const uint64_t t_s = now_cycle();
        const uint64_t p2_dur = run_aiv_pat(cons_pat, decode_load_mode(args.l2_read_mode), decode_store_mode(args.store_mode));
        write_out_slot(out, t_s, t_s + p2_dur, my_chunks * kChunk, p1_dur, p2_dur, my_chunks, 1u);
        return;
    }

    if (args.sub_mode == 19u) {
        // Step 0v: Decouple Clean Read vs Dirty Write x AIC vs AIV x Victim Hint x Stride 16 MiB (DDie 0 only)
        //   delay_us bits: b0=prod_is_aic, b1=prod_is_write, b2=cons_is_aic, b3=stride_16m, b4=two_pass_warm
        const uint32_t n_c = args.dut_cores;
        if (aiv_idx >= n_c || n_c == 0u) return;
        const bool prod_is_aic   = ((args.delay_us & 1u) != 0u);
        const bool prod_is_write = ((args.delay_us & 2u) != 0u);
        const bool cons_is_aic   = ((args.delay_us & 4u) != 0u);
        const bool stride_16m    = ((args.delay_us & 8u) != 0u);
        const bool two_pass      = ((args.delay_us & 16u) != 0u);
        if (prod_is_aic && cons_is_aic) return;

        auto* ctrl = reinterpret_cast<__gm__ BenchSyncCtrl*>(static_cast<uintptr_t>(args.sync_ctrl_gm));
        auto* out  = reinterpret_cast<__gm__ WorkerOutSlot*>(static_cast<uintptr_t>(args.aiv_out_gm)) + aiv_idx;
        constexpr uint32_t kChunk = kProbeChunkBytes;  // 64 KiB
        const uint64_t total_chunks = args.sweep_bytes / kChunk;
        const uint64_t my_chunks = total_chunks / n_c;
        const uint64_t s_base = static_cast<uint64_t>(aiv_idx) * my_chunks;
        const uint64_t base_gm = args.int_buf_b_gm;
        auto* ub0 = reinterpret_cast<__ubuf__ uint8_t*>(0u);
        auto* ub1 = reinterpret_cast<__ubuf__ uint8_t*>(kChunk);

        if (!prod_is_aic && prod_is_write) {
            deep_gemm::copy_gm_to_ub(ub0, reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(args.int_hot_l2_gm)),
                                     1u, kChunk, kChunk, asc_load_l2_cache_mode::NOTALLOC_DROP);
            deep_gemm::copy_gm_to_ub(ub1, reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(args.int_hot_l2_gm)),
                                     1u, kChunk, kChunk, asc_load_l2_cache_mode::NOTALLOC_DROP);
            pipe_fence<PIPE_MTE2, PIPE_MTE3>(5u);
        }

        auto run_aiv_read = [&](asc_load_l2_cache_mode mode) __aicore__ -> uint64_t {
            constexpr PipeEvent<PIPE_MTE2, PIPE_S> ev_done{0u};
            constexpr PipeEvent<PIPE_S, PIPE_MTE2> ev_free{2u};
            notify<PIPE_S, PIPE_MTE2>(ev_free, 0u);
            notify<PIPE_S, PIPE_MTE2>(ev_free, 1u);
            const uint64_t ts = now_cycle();
            auto issue_r = [&](uint64_t k, uint32_t st) __aicore__ {
                const uint64_t off = step0v_chunk_off(s_base + k, stride_16m);
                wait<PIPE_S, PIPE_MTE2>(ev_free, st);
                deep_gemm::copy_gm_to_ub((st == 0u) ? ub0 : ub1,
                                         reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(base_gm + off)),
                                         1u, kChunk, kChunk, mode);
                notify<PIPE_MTE2, PIPE_S>(ev_done, st);
            };
            issue_r(0ull, 0u);
            issue_r(1ull, 1u);
            for (uint64_t k = 2ull; k < my_chunks; ++k) {
                const uint32_t st = static_cast<uint32_t>(k & 1u);
                wait<PIPE_MTE2, PIPE_S>(ev_done, st);
                notify<PIPE_S, PIPE_MTE2>(ev_free, st);
                issue_r(k, st);
            }
            wait<PIPE_MTE2, PIPE_S>(ev_done, 0u);
            notify<PIPE_S, PIPE_MTE2>(ev_free, 0u);
            wait<PIPE_MTE2, PIPE_S>(ev_done, 1u);
            notify<PIPE_S, PIPE_MTE2>(ev_free, 1u);
            wait<PIPE_S, PIPE_MTE2>(ev_free, 0u);
            wait<PIPE_S, PIPE_MTE2>(ev_free, 1u);
            asc_sync_pipe(PIPE_ALL);
            return now_cycle() - ts;
        };

        auto run_aiv_write = [&](asc_store_l2_cache_mode mode) __aicore__ -> uint64_t {
            constexpr PipeEvent<PIPE_MTE3, PIPE_S> ev_done{0u};
            constexpr PipeEvent<PIPE_S, PIPE_MTE3> ev_free{2u};
            notify<PIPE_S, PIPE_MTE3>(ev_free, 0u);
            notify<PIPE_S, PIPE_MTE3>(ev_free, 1u);
            const uint64_t ts = now_cycle();
            auto issue_w = [&](uint64_t k, uint32_t st) __aicore__ {
                const uint64_t off = step0v_chunk_off(s_base + k, stride_16m);
                wait<PIPE_S, PIPE_MTE3>(ev_free, st);
                deep_gemm::copy_ub_to_gm(reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(base_gm + off)),
                                         (st == 0u) ? ub0 : ub1,
                                         1u, kChunk, kChunk, mode);
                notify<PIPE_MTE3, PIPE_S>(ev_done, st);
            };
            issue_w(0ull, 0u);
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
            wait<PIPE_S, PIPE_MTE3>(ev_free, 0u);
            wait<PIPE_S, PIPE_MTE3>(ev_free, 1u);
            asc_sync_pipe(PIPE_ALL);
            dsb_ddr();
            return now_cycle() - ts;
        };

        uint64_t p1_dur = 0ull;
        if (!prod_is_aic) {
            (void)dut_sync_start(ctrl, n_c, 0u, 15000ull);
            const uint32_t passes = two_pass ? 2u : 1u;
            for (uint32_t p = 0u; p < passes; ++p) {
                if (prod_is_write) {
                    p1_dur = run_aiv_write(decode_store_mode(args.store_mode));
                } else {
                    p1_dur = run_aiv_read(decode_load_mode(args.l2_read_mode));
                }
            }
            if (atomic_add32(&ctrl->producer_done_cnt, 1u) + 1u == n_c) {
                store64(&ctrl->t_consumer_go_cycle, now_cycle() + 4000ull);
                dsb_ddr();
            }
            if (cons_is_aic) return;
        }
        uint64_t t_go = 0ull;
        while ((t_go = load64(&ctrl->t_consumer_go_cycle)) == 0ull) spin_cycles(32u);
        while (now_cycle() < t_go) {}
        const uint64_t t_s = now_cycle();
        const uint64_t p2_dur = run_aiv_read(decode_load_mode(args.l2_read_mode));
        write_out_slot(out, t_s, t_s + p2_dur, my_chunks * kChunk, p1_dur, p2_dur, my_chunks, 1u);
        return;
    }

    if (args.sub_mode == 20u) return;  // Step 0n AIC-only arbitrary mask hot L2 write/read
    if (args.sub_mode == 18u) {
        // Step 0m: Arbitrary 32-bit physical-core mask in args.delay_us (kSpreadSub0, aiv_idx 0..31)
        if (aiv_idx >= 32u) return;
        const uint32_t mask = args.delay_us;
        if (((mask >> aiv_idx) & 1u) == 0u) return;
        uint32_t n_act = 0u, rank = 0u;
        for (uint32_t b = 0u; b < 32u; ++b) {
            if ((mask >> b) & 1u) {
                if (b == aiv_idx) rank = n_act;
                ++n_act;
            }
        }
        if (n_act == 0u) return;

        auto* ctrl = reinterpret_cast<__gm__ BenchSyncCtrl*>(static_cast<uintptr_t>(args.sync_ctrl_gm));
        auto* out  = reinterpret_cast<__gm__ WorkerOutSlot*>(static_cast<uintptr_t>(args.aiv_out_gm)) + aiv_idx;
        constexpr uint32_t kChunk = kProbeChunkBytes;  // 64 KiB
        constexpr uint64_t kSliceChunks = 8ull;        // 512 KiB per active core (disjoint)
        auto* ub0 = reinterpret_cast<__ubuf__ uint8_t*>(0u);
        auto* ub1 = reinterpret_cast<__ubuf__ uint8_t*>(kChunk);
        deep_gemm::copy_gm_to_ub(ub0, reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(args.int_hot_l2_gm)),
                                 1u, kChunk, kChunk, asc_load_l2_cache_mode::NOTALLOC_DROP);
        deep_gemm::copy_gm_to_ub(ub1, reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(args.int_hot_l2_gm)),
                                 1u, kChunk, kChunk, asc_load_l2_cache_mode::NOTALLOC_DROP);
        pipe_fence<PIPE_MTE2, PIPE_MTE3>(5u);

        const uint64_t my_base_chunk = static_cast<uint64_t>(rank) * kSliceChunks;
        const uint64_t timed_iters = 64ull;  // 4 MiB per core timed
        const asc_store_l2_cache_mode st_mode = asc_store_l2_cache_mode::NORMAL_LAST_VICTIM;
        const uint64_t base_gm = args.int_buf_b_gm;

        for (uint32_t pass = 0u; pass < 2u; ++pass) {
            for (uint64_t c = 0ull; c < kSliceChunks; ++c) {
                auto* ptr = reinterpret_cast<__gm__ uint8_t*>(
                    static_cast<uintptr_t>(base_gm + (my_base_chunk + c) * kChunk));
                deep_gemm::copy_ub_to_gm(ptr, ub0, 1u, kChunk, kChunk, st_mode);
                pipe_fence<PIPE_MTE3, PIPE_MTE3>(5u);
            }
        }
        asc_sync_pipe(PIPE_ALL);

        const uint64_t t_start = dut_sync_start(ctrl, n_act, 0u, 15000ull);
        constexpr PipeEvent<PIPE_MTE3, PIPE_S> ev_done{0u};
        constexpr PipeEvent<PIPE_S, PIPE_MTE3> ev_free{2u};
        notify<PIPE_S, PIPE_MTE3>(ev_free, 0u);
        notify<PIPE_S, PIPE_MTE3>(ev_free, 1u);
        auto issue_w = [&](uint64_t k, uint32_t st) __aicore__ {
            const uint64_t c = k & 7ull;
            auto* dst = reinterpret_cast<__gm__ uint8_t*>(
                static_cast<uintptr_t>(base_gm + (my_base_chunk + c) * kChunk));
            wait<PIPE_S, PIPE_MTE3>(ev_free, st);
            deep_gemm::copy_ub_to_gm(dst, (st == 0u) ? ub0 : ub1, 1u, kChunk, kChunk, st_mode);
            notify<PIPE_MTE3, PIPE_S>(ev_done, st);
        };
        issue_w(0ull, 0u);
        issue_w(1ull, 1u);
        for (uint64_t k = 2ull; k < timed_iters; ++k) {
            const uint32_t st = static_cast<uint32_t>(k & 1u);
            wait<PIPE_MTE3, PIPE_S>(ev_done, st);
            notify<PIPE_S, PIPE_MTE3>(ev_free, st);
            issue_w(k, st);
        }
        wait<PIPE_MTE3, PIPE_S>(ev_done, 0u);
        notify<PIPE_S, PIPE_MTE3>(ev_free, 0u);
        wait<PIPE_MTE3, PIPE_S>(ev_done, 1u);
        notify<PIPE_S, PIPE_MTE3>(ev_free, 1u);
        wait<PIPE_S, PIPE_MTE3>(ev_free, 0u);
        wait<PIPE_S, PIPE_MTE3>(ev_free, 1u);
        asc_sync_pipe(PIPE_ALL);
        const uint64_t t_end = now_cycle();
        write_out_slot(out, t_start, t_end, timed_iters * kChunk, 0ull, rank, timed_iters, 1u);
        return;
    }

    if (args.sub_mode == 17u) {
        // Step 0k: Per-core write/read skew & launch-order attribution (kSpreadSub0, aiv_idx 0..31 = blk 0..31 sub0)
        //   delay_us (core_sel): 0 = blk 0..n-1, 1 = blk 8..15 (n=8), 2 = split 4+4 (blk 0..3 + 16..19, n=8)
        //   l2_read_mode (flags): bit0 = reverse slice order, bit1 = no sync barrier (free STARS launch), bit2 = L2 read
        //   store_mode: exact StoreMode enum (0=WT_Share, 1=L2Last, 2=NotAllocClean, 3=L2First)
        if (aiv_idx >= 32u) return;
        const uint32_t n_act = args.dut_cores;
        const uint32_t csel = args.delay_us;
        uint32_t rank = 999u;
        if (csel == 0u) {
            if (aiv_idx < n_act) rank = aiv_idx;
        } else if (csel == 1u) {
            if (aiv_idx >= 8u && aiv_idx < 16u) rank = aiv_idx - 8u;
        } else if (csel == 2u) {
            if (aiv_idx < 4u) rank = aiv_idx;
            else if (aiv_idx >= 16u && aiv_idx < 20u) rank = 4u + (aiv_idx - 16u);
        }
        if (rank >= n_act) return;

        const bool rev_slice = ((args.l2_read_mode & 1u) != 0u);
        const bool no_sync   = ((args.l2_read_mode & 2u) != 0u);
        const bool is_read   = ((args.l2_read_mode & 4u) != 0u);
        const uint32_t srank = rev_slice ? (n_act - 1u - rank) : rank;

        auto* ctrl = reinterpret_cast<__gm__ BenchSyncCtrl*>(static_cast<uintptr_t>(args.sync_ctrl_gm));
        auto* out  = reinterpret_cast<__gm__ WorkerOutSlot*>(static_cast<uintptr_t>(args.aiv_out_gm)) + aiv_idx;
        constexpr uint32_t kChunk = kProbeChunkBytes;  // 64 KiB
        auto* ub0 = reinterpret_cast<__ubuf__ uint8_t*>(0u);
        auto* ub1 = reinterpret_cast<__ubuf__ uint8_t*>(kChunk);
        if (!is_read) {
            deep_gemm::copy_gm_to_ub(ub0, reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(args.int_hot_l2_gm)),
                                     1u, kChunk, kChunk, asc_load_l2_cache_mode::NOTALLOC_DROP);
            deep_gemm::copy_gm_to_ub(ub1, reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(args.int_hot_l2_gm)),
                                     1u, kChunk, kChunk, asc_load_l2_cache_mode::NOTALLOC_DROP);
            pipe_fence<PIPE_MTE2, PIPE_MTE3>(5u);
        }

        const uint64_t total_chunks = args.sweep_bytes / kChunk;
        const uint64_t slice_chunks = (total_chunks >= n_act) ? (total_chunks / n_act) : 1ull;
        const uint64_t my_base_chunk = static_cast<uint64_t>(srank) * slice_chunks;
        const uint64_t timed_iters = (args.iters >= 4u) ? static_cast<uint64_t>(args.iters) : 64ull;
        const asc_store_l2_cache_mode st_mode = decode_store_mode(args.store_mode);
        const uint64_t base_gm = args.int_buf_b_gm;

        // 2 full prewarm passes
        for (uint32_t pass = 0u; pass < 2u; ++pass) {
            for (uint64_t c = 0ull; c < slice_chunks; ++c) {
                auto* ptr = reinterpret_cast<__gm__ uint8_t*>(
                    static_cast<uintptr_t>(base_gm + (my_base_chunk + c) * kChunk));
                if (!is_read) {
                    deep_gemm::copy_ub_to_gm(ptr, ub0, 1u, kChunk, kChunk, st_mode);
                    pipe_fence<PIPE_MTE3, PIPE_MTE3>(5u);
                } else {
                    deep_gemm::copy_gm_to_ub(ub0, ptr, 1u, kChunk, kChunk, asc_load_l2_cache_mode::NORMAL_LAST_VICTIM);
                    pipe_fence<PIPE_MTE2, PIPE_MTE2>(5u);
                }
            }
        }
        asc_sync_pipe(PIPE_ALL);

        const uint64_t t_entry = now_cycle();
        const uint64_t t_start = no_sync ? t_entry : dut_sync_start(ctrl, n_act, 0u, 15000ull);

        if (!is_read) {
            constexpr PipeEvent<PIPE_MTE3, PIPE_S> ev_done{0u};
            constexpr PipeEvent<PIPE_S, PIPE_MTE3> ev_free{2u};
            notify<PIPE_S, PIPE_MTE3>(ev_free, 0u);
            notify<PIPE_S, PIPE_MTE3>(ev_free, 1u);
            auto issue_w = [&](uint64_t k, uint32_t st) __aicore__ {
                const uint64_t c = k % slice_chunks;
                auto* dst = reinterpret_cast<__gm__ uint8_t*>(
                    static_cast<uintptr_t>(base_gm + (my_base_chunk + c) * kChunk));
                wait<PIPE_S, PIPE_MTE3>(ev_free, st);
                deep_gemm::copy_ub_to_gm(dst, (st == 0u) ? ub0 : ub1, 1u, kChunk, kChunk, st_mode);
                notify<PIPE_MTE3, PIPE_S>(ev_done, st);
            };
            issue_w(0ull, 0u);
            issue_w(1ull, 1u);
            for (uint64_t k = 2ull; k < timed_iters; ++k) {
                const uint32_t st = static_cast<uint32_t>(k & 1u);
                wait<PIPE_MTE3, PIPE_S>(ev_done, st);
                notify<PIPE_S, PIPE_MTE3>(ev_free, st);
                issue_w(k, st);
            }
            wait<PIPE_MTE3, PIPE_S>(ev_done, 0u);
            notify<PIPE_S, PIPE_MTE3>(ev_free, 0u);
            wait<PIPE_MTE3, PIPE_S>(ev_done, 1u);
            notify<PIPE_S, PIPE_MTE3>(ev_free, 1u);
            wait<PIPE_S, PIPE_MTE3>(ev_free, 0u);
            wait<PIPE_S, PIPE_MTE3>(ev_free, 1u);
        } else {
            constexpr PipeEvent<PIPE_MTE2, PIPE_S> ev_done{0u};
            constexpr PipeEvent<PIPE_S, PIPE_MTE2> ev_free{2u};
            notify<PIPE_S, PIPE_MTE2>(ev_free, 0u);
            notify<PIPE_S, PIPE_MTE2>(ev_free, 1u);
            auto issue_r = [&](uint64_t k, uint32_t st) __aicore__ {
                const uint64_t c = k % slice_chunks;
                auto* src = reinterpret_cast<__gm__ uint8_t*>(
                    static_cast<uintptr_t>(base_gm + (my_base_chunk + c) * kChunk));
                wait<PIPE_S, PIPE_MTE2>(ev_free, st);
                deep_gemm::copy_gm_to_ub((st == 0u) ? ub0 : ub1, src, 1u, kChunk, kChunk,
                                         asc_load_l2_cache_mode::NORMAL_LAST_VICTIM);
                notify<PIPE_MTE2, PIPE_S>(ev_done, st);
            };
            issue_r(0ull, 0u);
            issue_r(1ull, 1u);
            for (uint64_t k = 2ull; k < timed_iters; ++k) {
                const uint32_t st = static_cast<uint32_t>(k & 1u);
                wait<PIPE_MTE2, PIPE_S>(ev_done, st);
                notify<PIPE_S, PIPE_MTE2>(ev_free, st);
                issue_r(k, st);
            }
            wait<PIPE_MTE2, PIPE_S>(ev_done, 0u);
            notify<PIPE_S, PIPE_MTE2>(ev_free, 0u);
            wait<PIPE_MTE2, PIPE_S>(ev_done, 1u);
            notify<PIPE_S, PIPE_MTE2>(ev_free, 1u);
            wait<PIPE_S, PIPE_MTE2>(ev_free, 0u);
            wait<PIPE_S, PIPE_MTE2>(ev_free, 1u);
        }
        asc_sync_pipe(PIPE_ALL);
        const uint64_t t_end = now_cycle();
        write_out_slot(out, t_start, t_end, timed_iters * kChunk, t_entry, srank, timed_iters, 1u);
        return;
    }

    if (args.sub_mode == 16u) {
        bool is_active = false, is_writer = false;
        uint32_t slice_id = 0u, total_active = 0u;
        step0r_role(args, false, aiv_idx, is_active, is_writer, slice_id, total_active);
        if (!is_active || total_active == 0u) return;

        auto* ctrl = reinterpret_cast<__gm__ BenchSyncCtrl*>(static_cast<uintptr_t>(args.sync_ctrl_gm));
        auto* out = reinterpret_cast<__gm__ WorkerOutSlot*>(static_cast<uintptr_t>(args.aiv_out_gm)) + aiv_idx;
        constexpr uint32_t kChunk = kProbeChunkBytes;  // 64 KiB
        constexpr uint64_t kSliceChunks = 32ull;       // 2 MiB disjoint per core
        auto* ub0 = reinterpret_cast<__ubuf__ uint8_t*>(0u);
        auto* ub1 = reinterpret_cast<__ubuf__ uint8_t*>(kChunk);
        if (is_writer) {
            deep_gemm::copy_gm_to_ub(ub0, reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(args.int_hot_l2_gm)),
                                     1u, kChunk, kChunk, asc_load_l2_cache_mode::NOTALLOC_DROP);
            deep_gemm::copy_gm_to_ub(ub1, reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(args.int_hot_l2_gm)),
                                     1u, kChunk, kChunk, asc_load_l2_cache_mode::NOTALLOC_DROP);
            pipe_fence<PIPE_MTE2, PIPE_MTE3>(5u);
        }

        const uint64_t base_gm = is_writer ? args.int_buf_b_gm : args.int_buf_a_gm;
        const uint64_t slice_base = static_cast<uint64_t>(slice_id) * kSliceChunks * kChunk;
        const uint64_t t_start = dut_sync_start(ctrl, total_active, 0u, 15000ull);
        const uint64_t t_deadline = t_start + 150000ull;  // 150 us steady-state overlap window
        uint64_t k = 0ull;

        if (!is_writer) {
            constexpr PipeEvent<PIPE_MTE2, PIPE_S> ev_done{0u};
            constexpr PipeEvent<PIPE_S, PIPE_MTE2> ev_free{2u};
            notify<PIPE_S, PIPE_MTE2>(ev_free, 0u);
            notify<PIPE_S, PIPE_MTE2>(ev_free, 1u);
            auto issue_r = [&](uint64_t idx_k, uint32_t st) __aicore__ {
                const uint64_t off = slice_base + (idx_k & 31ull) * kChunk;
                wait<PIPE_S, PIPE_MTE2>(ev_free, st);
                deep_gemm::copy_gm_to_ub((st == 0u) ? ub0 : ub1,
                                         reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(base_gm + off)),
                                         1u, kChunk, kChunk, asc_load_l2_cache_mode::NOTALLOC_DROP);
                notify<PIPE_MTE2, PIPE_S>(ev_done, st);
            };
            issue_r(0ull, 0u);
            issue_r(1ull, 1u);
            k = 2ull;
            while (now_cycle() < t_deadline) {
                const uint32_t st = static_cast<uint32_t>(k & 1u);
                wait<PIPE_MTE2, PIPE_S>(ev_done, st);
                notify<PIPE_S, PIPE_MTE2>(ev_free, st);
                issue_r(k, st);
                ++k;
            }
            wait<PIPE_MTE2, PIPE_S>(ev_done, 0u);
            notify<PIPE_S, PIPE_MTE2>(ev_free, 0u);
            wait<PIPE_MTE2, PIPE_S>(ev_done, 1u);
            notify<PIPE_S, PIPE_MTE2>(ev_free, 1u);
            wait<PIPE_S, PIPE_MTE2>(ev_free, 0u);
            wait<PIPE_S, PIPE_MTE2>(ev_free, 1u);
        } else {
            constexpr PipeEvent<PIPE_MTE3, PIPE_S> ev_done{0u};
            constexpr PipeEvent<PIPE_S, PIPE_MTE3> ev_free{2u};
            notify<PIPE_S, PIPE_MTE3>(ev_free, 0u);
            notify<PIPE_S, PIPE_MTE3>(ev_free, 1u);
            auto issue_w = [&](uint64_t idx_k, uint32_t st) __aicore__ {
                const uint64_t off = slice_base + (idx_k & 31ull) * kChunk;
                wait<PIPE_S, PIPE_MTE3>(ev_free, st);
                deep_gemm::copy_ub_to_gm(reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(base_gm + off)),
                                         (st == 0u) ? ub0 : ub1,
                                         1u, kChunk, kChunk, asc_store_l2_cache_mode::NOTALLOC_CLEAN);
                notify<PIPE_MTE3, PIPE_S>(ev_done, st);
            };
            issue_w(0ull, 0u);
            issue_w(1ull, 1u);
            k = 2ull;
            while (now_cycle() < t_deadline) {
                const uint32_t st = static_cast<uint32_t>(k & 1u);
                wait<PIPE_MTE3, PIPE_S>(ev_done, st);
                notify<PIPE_S, PIPE_MTE3>(ev_free, st);
                issue_w(k, st);
                ++k;
            }
            wait<PIPE_MTE3, PIPE_S>(ev_done, 0u);
            notify<PIPE_S, PIPE_MTE3>(ev_free, 0u);
            wait<PIPE_MTE3, PIPE_S>(ev_done, 1u);
            notify<PIPE_S, PIPE_MTE3>(ev_free, 1u);
            wait<PIPE_S, PIPE_MTE3>(ev_free, 0u);
            wait<PIPE_S, PIPE_MTE3>(ev_free, 1u);
        }
        asc_sync_pipe(PIPE_ALL);
        const uint64_t t_end = now_cycle();
        write_out_slot(out, t_start, t_end, k * kChunk, is_writer ? 1ull : 0ull, 0ull, k, 1u);
        return;
    }

    if (args.sub_mode == 1u || args.sub_mode == 2u || args.sub_mode == 15u ||
        (args.sub_mode >= 5u && args.sub_mode != 10u && args.sub_mode != 12u &&
         args.sub_mode != 13u && args.sub_mode != 14u)) return;

    // sub_mode == 12u (Local Dirty L2 in Half0) / 13u (Cross-Half Dirty L2 in Half1):
    // Writer AIV (0 for Half0, 16 for Half1 under SpreadSub0) rewrites 0..sweep_bytes in-place (GM->UB->GM)
    // via NORMAL_LAST_VICTIM so the Sattolo pointer ring stays 100% intact while becoming 100% DIRTY in target L2!
    if (args.sub_mode == 12u || args.sub_mode == 13u) {
        const uint32_t writer_id = (args.sub_mode == 12u) ? 0u : 16u;
        auto* ctrl = reinterpret_cast<__gm__ BenchSyncCtrl*>(static_cast<uintptr_t>(args.sync_ctrl_gm));
        if (aiv_idx == writer_id) {
            constexpr uint32_t kChunk = kProbeChunkBytes;  // 64 KiB
            auto* ub0 = reinterpret_cast<__ubuf__ uint8_t*>(0u);
            const uint64_t total_chunks = args.sweep_bytes / kChunk;
            for (uint64_t c = 0ull; c < total_chunks; ++c) {
                auto* ptr = reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(args.int_buf_b_gm + c * kChunk));
                deep_gemm::copy_gm_to_ub(ub0, ptr, 1u, kChunk, kChunk, asc_load_l2_cache_mode::NOTALLOC_DROP);
                pipe_fence<PIPE_MTE2, PIPE_MTE3>(5u);
                deep_gemm::copy_ub_to_gm(ptr, ub0, 1u, kChunk, kChunk, asc_store_l2_cache_mode::NORMAL_LAST_VICTIM);
                pipe_fence<PIPE_MTE3, PIPE_MTE2>(6u);
            }
            asc_sync_pipe(PIPE_ALL);
            dsb_ddr();
            store64(&ctrl->t_consumer_go_cycle, now_cycle() + 4000ull);
            dsb_ddr();
            if (writer_id != 0u) return;
        }
        if (aiv_idx != 0u) return;
    }

    // sub_mode == 3u (asc_load_dev) / 4u (cached scalar) / 12u / 13u / 14u:
    // Single-core dependent pointer-chasing on aiv_idx == 0 (Half0).
    if (args.sub_mode == 3u || args.sub_mode == 4u ||
        args.sub_mode == 12u || args.sub_mode == 13u || args.sub_mode == 14u) {
        if (aiv_idx != 0u) return;
        auto* ctrl = reinterpret_cast<__gm__ BenchSyncCtrl*>(static_cast<uintptr_t>(args.sync_ctrl_gm));
        auto* out_base = reinterpret_cast<__gm__ WorkerOutSlot*>(static_cast<uintptr_t>(args.aiv_out_gm));
        auto* base = reinterpret_cast<__gm__ const uint32_t*>(static_cast<uintptr_t>(args.int_buf_b_gm));

        uint64_t t_go = 0ull;
        while ((t_go = load64(&ctrl->t_consumer_go_cycle)) == 0ull) {
            spin_cycles(32u);
        }
        while (now_cycle() < t_go) {}

        const uint32_t steps = (args.iters >= 64u) ? args.iters : 4096u;
        uint32_t idx = 0u;
        if (args.dut_aux_cores == 1u) {
            for (uint32_t w = 0u; w < 64u; ++w) {
                idx = load32(base + static_cast<uint64_t>(idx) * 16ull);
            }
        }
        const uint64_t t_start = now_cycle();
        if (args.sub_mode == 4u) {
            for (uint32_t i = 0u; i < steps; ++i) {
                idx = base[static_cast<uint64_t>(idx) * 16ull];
            }
        } else {
            for (uint32_t i = 0u; i < steps; ++i) {
                idx = load32(base + static_cast<uint64_t>(idx) * 16ull);
            }
        }
        const uint64_t t_end = now_cycle();

        write_out_slot(out_base + 0u, t_start, t_end, static_cast<uint64_t>(steps) * 64ull,
                       0ull, 0ull, static_cast<uint64_t>(idx), 1u);
        return;
    }

    const uint32_t n_prod = (args.dut_aux_cores >= 1u) ? args.dut_aux_cores : 16u;
    if (aiv_idx >= n_prod) return;

    auto* ctrl = reinterpret_cast<__gm__ BenchSyncCtrl*>(static_cast<uintptr_t>(args.sync_ctrl_gm));
    auto* out = reinterpret_cast<__gm__ WorkerOutSlot*>(static_cast<uintptr_t>(args.aiv_out_gm)) + aiv_idx;

    constexpr uint32_t kChunk = kProbeChunkBytes;  // 64 KiB
    auto* ub0 = reinterpret_cast<__ubuf__ uint8_t*>(0u);
    auto* ub1 = reinterpret_cast<__ubuf__ uint8_t*>(kChunk);

    deep_gemm::copy_gm_to_ub(ub0, reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(args.int_hot_l2_gm)),
                             1u, kChunk, kChunk, asc_load_l2_cache_mode::NOTALLOC_DROP);
    deep_gemm::copy_gm_to_ub(ub1, reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(args.int_hot_l2_gm)),
                             1u, kChunk, kChunk, asc_load_l2_cache_mode::NOTALLOC_DROP);
    pipe_fence<PIPE_MTE2, PIPE_MTE3>(5u);

    const uint64_t total_chunks = args.sweep_bytes / kChunk;
    const uint64_t my_chunks = (total_chunks + n_prod - 1ull - aiv_idx) / n_prod;
    const asc_store_l2_cache_mode st_mode = decode_store_mode(args.store_mode);
    const uint64_t base_dst = args.int_buf_b_gm;

    constexpr PipeEvent<PIPE_MTE3, PIPE_S> ev_done{0u};
    constexpr PipeEvent<PIPE_S, PIPE_MTE3> ev_free{2u};
    notify<PIPE_S, PIPE_MTE3>(ev_free, 0u);
    notify<PIPE_S, PIPE_MTE3>(ev_free, 1u);

    const uint64_t t_start = dut_sync_start(ctrl, n_prod, 0u, 15000ull);

    const bool contig_write = (args.sub_mode == 10u);
    const uint64_t w_q = total_chunks / n_prod;
    const uint64_t w_r = total_chunks % n_prod;
    const uint64_t w_slice_base = static_cast<uint64_t>(aiv_idx) * w_q + ((aiv_idx < w_r) ? static_cast<uint64_t>(aiv_idx) : w_r);

    auto issue_w = [&](uint64_t k, uint32_t st) __aicore__ {
        const uint64_t g_chunk = contig_write ? (w_slice_base + k) : (k * n_prod + aiv_idx);
        auto* dst = reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(base_dst + g_chunk * kChunk));
        auto* src = (st == 0u) ? ub0 : ub1;
        wait<PIPE_S, PIPE_MTE3>(ev_free, st);
        deep_gemm::copy_ub_to_gm(dst, src, 1u, kChunk, kChunk, st_mode);
        notify<PIPE_MTE3, PIPE_S>(ev_done, st);
    };

    if (my_chunks >= 1ull) {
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
    }
    wait<PIPE_S, PIPE_MTE3>(ev_free, 0u);
    wait<PIPE_S, PIPE_MTE3>(ev_free, 1u);
    asc_sync_pipe(PIPE_ALL);
    dsb_ddr();
    const uint64_t t_end = now_cycle();

    const uint32_t prev = atomic_add32(&ctrl->producer_done_cnt, 1u);
    if (prev + 1u == n_prod) {
        store64(&ctrl->t_consumer_go_cycle, now_cycle() + 4000ull);
        dsb_ddr();
    }
    write_out_slot(out, t_start, t_end, my_chunks * kChunk, t_end - t_start, 0ull, my_chunks, 1u);
}

// Step 0c (AIC readback phase): 32 AICs read back disjoint 32 KiB tiles (128 x 256 FP8) covering
// the ENTIRE sweep_bytes.
//   - sub_mode == 0u: dirty-write readback (wait for AIV writers, then read 0..sweep_bytes)
//   - sub_mode == 1u: clean-read-only total L2 capacity (Pass 1: 32 AIC cold-read 0..sweep_bytes into L2
//                     with ZERO dirty lines -> barrier -> Pass 2: 32 AIC timed readback of 0..sweep_bytes!)
__aicore__ inline void run_step0c_l2_readback_aic(const BenchArgs& args, uint32_t aic_idx) {
    using namespace deep_gemm;
    if (args.sub_mode == 21u) {
        // Step 0f (AIC side): 2x2 Factorial Decoupling (Engine x Access Pattern)
        const uint32_t n_c = args.dut_cores;
        if (aic_idx >= n_c || n_c == 0u) return;
        const uint32_t prod_pat = args.delay_us & 0xFu;
        const uint32_t cons_pat = (args.delay_us >> 4u) & 0xFu;
        const bool two_pass     = ((args.delay_us >> 8u) & 1u) != 0u;
        const bool prod_is_aic  = (prod_pat >= 4u);
        const bool cons_is_aic  = (cons_pat >= 4u);
        if (!prod_is_aic && !cons_is_aic) return;

        auto* ctrl = reinterpret_cast<__gm__ BenchSyncCtrl*>(static_cast<uintptr_t>(args.sync_ctrl_gm));
        auto* out  = reinterpret_cast<__gm__ WorkerOutSlot*>(static_cast<uintptr_t>(args.aic_out_gm)) + aic_idx;
        constexpr uint32_t kChunk = kProbeChunkBytes;  // 64 KiB
        const uint64_t total_chunks = args.sweep_bytes / kChunk;
        const uint64_t my_chunks = total_chunks / n_c;
        const uint64_t s_base = static_cast<uint64_t>(aic_idx) * my_chunks;
        const uint64_t base_gm = args.int_buf_b_gm;

        auto run_aic_pat = [&](uint32_t pat, asc_load_l2_cache_mode ld_mode, asc_store_l2_cache_mode st_mode) __aicore__ -> uint64_t {
            if (pat == 8u) {
                constexpr PipeEvent<PIPE_FIX, PIPE_S> ev_done{0u};
                constexpr PipeEvent<PIPE_S, PIPE_FIX> ev_free{2u};
                constexpr l0c_ptr<float> kL0C(128u, 128u, 0u);  // 64 KiB
                notify<PIPE_S, PIPE_FIX>(ev_free, 0u);
                notify<PIPE_S, PIPE_FIX>(ev_free, 1u);
                const uint64_t ts = now_cycle();
                auto issue_w = [&](uint64_t k, uint32_t st) __aicore__ {
                    const uint64_t off = (s_base + k) * kChunk;
                    wait<PIPE_S, PIPE_FIX>(ev_free, st);
                    copy_l0c_to_gm<float, float>(
                        reinterpret_cast<__gm__ float*>(static_cast<uintptr_t>(base_gm + off)),
                        kL0C, 128u, 128u, 128u, st_mode,
                        asc_quant_mode::NoQuant, false, false,
                        asc_unit_flag_mode::DISABLE);
                    notify<PIPE_FIX, PIPE_S>(ev_done, st);
                };
                issue_w(0ull, 0u);
                issue_w(1ull, 1u);
                for (uint64_t k = 2ull; k < my_chunks; ++k) {
                    const uint32_t st = static_cast<uint32_t>(k & 1u);
                    wait<PIPE_FIX, PIPE_S>(ev_done, st);
                    notify<PIPE_S, PIPE_FIX>(ev_free, st);
                    issue_w(k, st);
                }
                wait<PIPE_FIX, PIPE_S>(ev_done, 0u);
                notify<PIPE_S, PIPE_FIX>(ev_free, 0u);
                wait<PIPE_FIX, PIPE_S>(ev_done, 1u);
                notify<PIPE_S, PIPE_FIX>(ev_free, 1u);
                wait<PIPE_S, PIPE_FIX>(ev_free, 0u);
                wait<PIPE_S, PIPE_FIX>(ev_free, 1u);
                asc_sync_pipe(PIPE_ALL);
                dsb_ddr();
                return now_cycle() - ts;
            }
            if (pat == 4u || pat == 5u || pat == 9u) {
                asc_set_gm2l1_loop_size(1, 1);
                asc_set_gm2l1_loop1_stride(0, 0);
                asc_set_gm2l1_loop2_stride(0, 0);
            }
            constexpr PipeEvent<PIPE_MTE2, PIPE_S> ev_done{0u};
            constexpr PipeEvent<PIPE_S, PIPE_MTE2> ev_free{2u};
            notify<PIPE_S, PIPE_MTE2>(ev_free, 0u);
            notify<PIPE_S, PIPE_MTE2>(ev_free, 1u);
            const uint64_t ts = now_cycle();
            auto issue_r = [&](uint64_t k, uint32_t st) __aicore__ {
                const uint64_t off = (s_base + k) * kChunk;
                auto* gm_u8 = reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(base_gm + off));
                auto* l1_u8 = l1_ptr<uint8_t, Major::K>(128u, 512u, static_cast<uintptr_t>(st * kChunk)).ptr();
                wait<PIPE_S, PIPE_MTE2>(ev_free, st);
                if (pat == 4u) {
                    asc_copy_gm2l1_align(l1_u8, gm_u8, 1u, kChunk, 0, 0, false, ld_mode, kChunk, kChunk);
                } else if (pat == 5u) {
                    asc_copy_gm2l1_align(l1_u8, gm_u8, 256u, 256u, 0, 0, false, ld_mode, 256u, 256u);
                } else if (pat == 6u) {
                    l1_ptr<float8_e4m3_t, Major::K> l1_dst(128u, 512u, static_cast<uintptr_t>(st * kChunk));
                    copy_gm_to_l1(l1_dst, gm_ptr<float8_e4m3_t, Major::K>(512u, static_cast<uintptr_t>(base_gm + off)),
                                  128u, 512u, ld_mode);
                } else if (pat == 7u) {
                    for (uint32_t h = 0u; h < 2u; ++h) {
                        l1_ptr<float8_e4m3_t, Major::K> l1_dst(128u, 256u, static_cast<uintptr_t>(st * kChunk + h * 32768u));
                        copy_gm_to_l1(l1_dst, gm_ptr<float8_e4m3_t, Major::K>(256u, static_cast<uintptr_t>(base_gm + off + h * 32768ull)),
                                      128u, 256u, ld_mode);
                    }
                } else {
                    for (uint32_t col = 0u; col < 8u; ++col) {
                        asc_copy_gm2l1_align(l1_u8 + col * 8192u, gm_u8 + col * 64u, 128u, 64u, 0, 0, false, ld_mode, 512u, 64u);
                    }
                }
                notify<PIPE_MTE2, PIPE_S>(ev_done, st);
            };
            issue_r(0ull, 0u);
            issue_r(1ull, 1u);
            for (uint64_t k = 2ull; k < my_chunks; ++k) {
                const uint32_t st = static_cast<uint32_t>(k & 1u);
                wait<PIPE_MTE2, PIPE_S>(ev_done, st);
                notify<PIPE_S, PIPE_MTE2>(ev_free, st);
                issue_r(k, st);
            }
            wait<PIPE_MTE2, PIPE_S>(ev_done, 0u);
            notify<PIPE_S, PIPE_MTE2>(ev_free, 0u);
            wait<PIPE_MTE2, PIPE_S>(ev_done, 1u);
            notify<PIPE_S, PIPE_MTE2>(ev_free, 1u);
            wait<PIPE_S, PIPE_MTE2>(ev_free, 0u);
            wait<PIPE_S, PIPE_MTE2>(ev_free, 1u);
            asc_sync_pipe(PIPE_ALL);
            return now_cycle() - ts;
        };

        uint64_t p1_dur = 0ull;
        if (prod_is_aic) {
            (void)dut_sync_start(ctrl, n_c, 0u, 15000ull);
            const uint32_t passes = two_pass ? 2u : 1u;
            for (uint32_t p = 0u; p < passes; ++p) {
                p1_dur = run_aic_pat(prod_pat, decode_load_mode(args.l2_read_mode), decode_store_mode(args.store_mode));
            }
            if (atomic_add32(&ctrl->producer_done_cnt, 1u) + 1u == n_c) {
                store64(&ctrl->t_consumer_go_cycle, now_cycle() + 4000ull);
                dsb_ddr();
            }
            if (!cons_is_aic) return;
        }
        uint64_t t_go = 0ull;
        while ((t_go = load64(&ctrl->t_consumer_go_cycle)) == 0ull) spin_cycles(32u);
        while (now_cycle() < t_go) {}
        const uint64_t t_s = now_cycle();
        const uint64_t p2_dur = run_aic_pat(cons_pat, decode_load_mode(args.l2_read_mode), decode_store_mode(args.store_mode));
        write_out_slot(out, t_s, t_s + p2_dur, my_chunks * kChunk, p1_dur, p2_dur, my_chunks, 3u);
        return;
    }

    if (args.sub_mode == 19u) {
        const uint32_t n_c = args.dut_cores;
        if (aic_idx >= n_c || n_c == 0u) return;
        const bool prod_is_aic   = ((args.delay_us & 1u) != 0u);
        const bool prod_is_write = ((args.delay_us & 2u) != 0u);
        const bool cons_is_aic   = ((args.delay_us & 4u) != 0u);
        const bool stride_16m    = ((args.delay_us & 8u) != 0u);
        const bool two_pass      = ((args.delay_us & 16u) != 0u);
        if (!prod_is_aic && !cons_is_aic) return;

        auto* ctrl = reinterpret_cast<__gm__ BenchSyncCtrl*>(static_cast<uintptr_t>(args.sync_ctrl_gm));
        auto* out  = reinterpret_cast<__gm__ WorkerOutSlot*>(static_cast<uintptr_t>(args.aic_out_gm)) + aic_idx;
        constexpr uint32_t kChunk = kProbeChunkBytes;  // 64 KiB
        const uint64_t total_chunks = args.sweep_bytes / kChunk;
        const uint64_t my_chunks = total_chunks / n_c;
        const uint64_t s_base = static_cast<uint64_t>(aic_idx) * my_chunks;
        const uint64_t base_gm = args.int_buf_b_gm;

        auto run_aic_read = [&](asc_load_l2_cache_mode mode) __aicore__ -> uint64_t {
            constexpr PipeEvent<PIPE_MTE2, PIPE_S> ev_done{0u};
            constexpr PipeEvent<PIPE_S, PIPE_MTE2> ev_free{2u};
            notify<PIPE_S, PIPE_MTE2>(ev_free, 0u);
            notify<PIPE_S, PIPE_MTE2>(ev_free, 1u);
            const uint64_t ts = now_cycle();
            auto issue_r = [&](uint64_t k, uint32_t st) __aicore__ {
                const uint64_t off = step0v_chunk_off(s_base + k, stride_16m);
                wait<PIPE_S, PIPE_MTE2>(ev_free, st);
                l1_ptr<float8_e4m3_t, Major::K> l1_dst(128u, 512u, static_cast<uintptr_t>(st * kChunk));
                copy_gm_to_l1(l1_dst,
                              gm_ptr<float8_e4m3_t, Major::K>(512u, static_cast<uintptr_t>(base_gm + off)),
                              128u, 512u, mode);
                notify<PIPE_MTE2, PIPE_S>(ev_done, st);
            };
            issue_r(0ull, 0u);
            issue_r(1ull, 1u);
            for (uint64_t k = 2ull; k < my_chunks; ++k) {
                const uint32_t st = static_cast<uint32_t>(k & 1u);
                wait<PIPE_MTE2, PIPE_S>(ev_done, st);
                notify<PIPE_S, PIPE_MTE2>(ev_free, st);
                issue_r(k, st);
            }
            wait<PIPE_MTE2, PIPE_S>(ev_done, 0u);
            notify<PIPE_S, PIPE_MTE2>(ev_free, 0u);
            wait<PIPE_MTE2, PIPE_S>(ev_done, 1u);
            notify<PIPE_S, PIPE_MTE2>(ev_free, 1u);
            wait<PIPE_S, PIPE_MTE2>(ev_free, 0u);
            wait<PIPE_S, PIPE_MTE2>(ev_free, 1u);
            asc_sync_pipe(PIPE_ALL);
            return now_cycle() - ts;
        };

        auto run_aic_write = [&](asc_store_l2_cache_mode mode) __aicore__ -> uint64_t {
            constexpr PipeEvent<PIPE_FIX, PIPE_S> ev_done{0u};
            constexpr PipeEvent<PIPE_S, PIPE_FIX> ev_free{2u};
            constexpr l0c_ptr<float> kL0C(128u, 128u, 0u);  // 64 KiB
            notify<PIPE_S, PIPE_FIX>(ev_free, 0u);
            notify<PIPE_S, PIPE_FIX>(ev_free, 1u);
            const uint64_t ts = now_cycle();
            auto issue_w = [&](uint64_t k, uint32_t st) __aicore__ {
                const uint64_t off = step0v_chunk_off(s_base + k, stride_16m);
                wait<PIPE_S, PIPE_FIX>(ev_free, st);
                copy_l0c_to_gm<float, float>(
                    reinterpret_cast<__gm__ float*>(static_cast<uintptr_t>(base_gm + off)),
                    kL0C, 128u, 128u, 128u, mode,
                    asc_quant_mode::NoQuant, false, false,
                    asc_unit_flag_mode::DISABLE);
                notify<PIPE_FIX, PIPE_S>(ev_done, st);
            };
            issue_w(0ull, 0u);
            issue_w(1ull, 1u);
            for (uint64_t k = 2ull; k < my_chunks; ++k) {
                const uint32_t st = static_cast<uint32_t>(k & 1u);
                wait<PIPE_FIX, PIPE_S>(ev_done, st);
                notify<PIPE_S, PIPE_FIX>(ev_free, st);
                issue_w(k, st);
            }
            wait<PIPE_FIX, PIPE_S>(ev_done, 0u);
            notify<PIPE_S, PIPE_FIX>(ev_free, 0u);
            wait<PIPE_FIX, PIPE_S>(ev_done, 1u);
            notify<PIPE_S, PIPE_FIX>(ev_free, 1u);
            wait<PIPE_S, PIPE_FIX>(ev_free, 0u);
            wait<PIPE_S, PIPE_FIX>(ev_free, 1u);
            asc_sync_pipe(PIPE_ALL);
            dsb_ddr();
            return now_cycle() - ts;
        };

        uint64_t p1_dur = 0ull;
        if (prod_is_aic) {
            (void)dut_sync_start(ctrl, n_c, 0u, 15000ull);
            const uint32_t passes = two_pass ? 2u : 1u;
            for (uint32_t p = 0u; p < passes; ++p) {
                if (prod_is_write) {
                    p1_dur = run_aic_write(decode_store_mode(args.store_mode));
                } else {
                    p1_dur = run_aic_read(decode_load_mode(args.l2_read_mode));
                }
            }
            if (atomic_add32(&ctrl->producer_done_cnt, 1u) + 1u == n_c) {
                store64(&ctrl->t_consumer_go_cycle, now_cycle() + 4000ull);
                dsb_ddr();
            }
            if (!cons_is_aic) return;
        }
        uint64_t t_go = 0ull;
        while ((t_go = load64(&ctrl->t_consumer_go_cycle)) == 0ull) spin_cycles(32u);
        while (now_cycle() < t_go) {}
        const uint64_t t_s = now_cycle();
        const uint64_t p2_dur = run_aic_read(decode_load_mode(args.l2_read_mode));
        write_out_slot(out, t_s, t_s + p2_dur, my_chunks * kChunk, p1_dur, p2_dur, my_chunks, 3u);
        return;
    }

    if (args.sub_mode == 17u || args.sub_mode == 18u) return;  // Step 0k/0m AIV-only
    if (args.sub_mode == 20u) {
        // Step 0n: AIC arbitrary 32-bit physical-core mask in args.delay_us
        //   l2_read_mode == 0 -> AIC Fixpipe L0C->GM hot L2 write (64 KiB, NORMAL_LAST_VICTIM)
        //   l2_read_mode == 1 -> AIC MTE2 GM->L1 hot L2 read (64 KiB, NORMAL_LAST_VICTIM)
        if (aic_idx >= 32u) return;
        const uint32_t mask = args.delay_us;
        if (((mask >> aic_idx) & 1u) == 0u) return;
        uint32_t n_act = 0u, rank = 0u;
        for (uint32_t b = 0u; b < 32u; ++b) {
            if ((mask >> b) & 1u) {
                if (b == aic_idx) rank = n_act;
                ++n_act;
            }
        }
        if (n_act == 0u) return;

        auto* ctrl = reinterpret_cast<__gm__ BenchSyncCtrl*>(static_cast<uintptr_t>(args.sync_ctrl_gm));
        auto* out  = reinterpret_cast<__gm__ WorkerOutSlot*>(static_cast<uintptr_t>(args.aic_out_gm)) + aic_idx;
        constexpr uint32_t kChunk = kProbeChunkBytes;  // 64 KiB
        constexpr uint64_t kSliceChunks = 8ull;        // 512 KiB per active core (disjoint)
        const uint64_t my_base_chunk = static_cast<uint64_t>(rank) * kSliceChunks;
        const uint64_t timed_iters = 64ull;            // 4 MiB per core timed
        const uint64_t base_gm = args.int_buf_b_gm;
        const bool is_read = (args.l2_read_mode == 1u);

        if (!is_read) {
            constexpr l0c_ptr<float> kL0C(128u, 128u, 0u);  // 64 KiB
            // 2 full prewarm passes
            for (uint32_t pass = 0u; pass < 2u; ++pass) {
                for (uint64_t c = 0ull; c < kSliceChunks; ++c) {
                    copy_l0c_to_gm<float, float>(
                        reinterpret_cast<__gm__ float*>(static_cast<uintptr_t>(base_gm + (my_base_chunk + c) * kChunk)),
                        kL0C, 128u, 128u, 128u,
                        asc_store_l2_cache_mode::NORMAL_LAST_VICTIM,
                        asc_quant_mode::NoQuant, false, false,
                        asc_unit_flag_mode::DISABLE);
                    pipe_fence<PIPE_FIX, PIPE_FIX>(5u);
                }
            }
            asc_sync_pipe(PIPE_ALL);

            const uint64_t t_start = dut_sync_start(ctrl, n_act, 0u, 15000ull);
            constexpr PipeEvent<PIPE_FIX, PIPE_S> ev_done{0u};
            constexpr PipeEvent<PIPE_S, PIPE_FIX> ev_free{2u};
            notify<PIPE_S, PIPE_FIX>(ev_free, 0u);
            notify<PIPE_S, PIPE_FIX>(ev_free, 1u);
            auto issue_w = [&](uint64_t k, uint32_t st) __aicore__ {
                const uint64_t c = k & 7ull;
                wait<PIPE_S, PIPE_FIX>(ev_free, st);
                copy_l0c_to_gm<float, float>(
                    reinterpret_cast<__gm__ float*>(static_cast<uintptr_t>(base_gm + (my_base_chunk + c) * kChunk)),
                    kL0C, 128u, 128u, 128u,
                    asc_store_l2_cache_mode::NORMAL_LAST_VICTIM,
                    asc_quant_mode::NoQuant, false, false,
                    asc_unit_flag_mode::DISABLE);
                notify<PIPE_FIX, PIPE_S>(ev_done, st);
            };
            issue_w(0ull, 0u);
            issue_w(1ull, 1u);
            for (uint64_t k = 2ull; k < timed_iters; ++k) {
                const uint32_t st = static_cast<uint32_t>(k & 1u);
                wait<PIPE_FIX, PIPE_S>(ev_done, st);
                notify<PIPE_S, PIPE_FIX>(ev_free, st);
                issue_w(k, st);
            }
            wait<PIPE_FIX, PIPE_S>(ev_done, 0u);
            notify<PIPE_S, PIPE_FIX>(ev_free, 0u);
            wait<PIPE_FIX, PIPE_S>(ev_done, 1u);
            notify<PIPE_S, PIPE_FIX>(ev_free, 1u);
            wait<PIPE_S, PIPE_FIX>(ev_free, 0u);
            wait<PIPE_S, PIPE_FIX>(ev_free, 1u);
            asc_sync_pipe(PIPE_ALL);
            const uint64_t t_end = now_cycle();
            write_out_slot(out, t_start, t_end, timed_iters * kChunk, 0ull, rank, timed_iters, 3u);
        } else {
            // AIC MTE2 hot L2 read control (128x512 FP8 = 64 KiB)
            for (uint32_t pass = 0u; pass < 2u; ++pass) {
                for (uint64_t c = 0ull; c < kSliceChunks; ++c) {
                    l1_ptr<float8_e4m3_t, Major::K> l1_dst(128u, 512u, 0u);
                    copy_gm_to_l1(
                        l1_dst,
                        gm_ptr<float8_e4m3_t, Major::K>(512u, static_cast<uintptr_t>(base_gm + (my_base_chunk + c) * kChunk)),
                        128u, 512u, asc_load_l2_cache_mode::NORMAL_LAST_VICTIM);
                    pipe_fence<PIPE_MTE2, PIPE_MTE2>(5u);
                }
            }
            asc_sync_pipe(PIPE_ALL);

            const uint64_t t_start = dut_sync_start(ctrl, n_act, 0u, 15000ull);
            constexpr PipeEvent<PIPE_MTE2, PIPE_S> ev_done{0u};
            constexpr PipeEvent<PIPE_S, PIPE_MTE2> ev_free{2u};
            notify<PIPE_S, PIPE_MTE2>(ev_free, 0u);
            notify<PIPE_S, PIPE_MTE2>(ev_free, 1u);
            auto issue_r = [&](uint64_t k, uint32_t st) __aicore__ {
                const uint64_t c = k & 7ull;
                wait<PIPE_S, PIPE_MTE2>(ev_free, st);
                l1_ptr<float8_e4m3_t, Major::K> l1_dst(128u, 512u, static_cast<uintptr_t>(st * kChunk));
                copy_gm_to_l1(
                    l1_dst,
                    gm_ptr<float8_e4m3_t, Major::K>(512u, static_cast<uintptr_t>(base_gm + (my_base_chunk + c) * kChunk)),
                    128u, 512u, asc_load_l2_cache_mode::NORMAL_LAST_VICTIM);
                notify<PIPE_MTE2, PIPE_S>(ev_done, st);
            };
            issue_r(0ull, 0u);
            issue_r(1ull, 1u);
            for (uint64_t k = 2ull; k < timed_iters; ++k) {
                const uint32_t st = static_cast<uint32_t>(k & 1u);
                wait<PIPE_MTE2, PIPE_S>(ev_done, st);
                notify<PIPE_S, PIPE_MTE2>(ev_free, st);
                issue_r(k, st);
            }
            wait<PIPE_MTE2, PIPE_S>(ev_done, 0u);
            notify<PIPE_S, PIPE_MTE2>(ev_free, 0u);
            wait<PIPE_MTE2, PIPE_S>(ev_done, 1u);
            notify<PIPE_S, PIPE_MTE2>(ev_free, 1u);
            wait<PIPE_S, PIPE_MTE2>(ev_free, 0u);
            wait<PIPE_S, PIPE_MTE2>(ev_free, 1u);
            asc_sync_pipe(PIPE_ALL);
            const uint64_t t_end = now_cycle();
            write_out_slot(out, t_start, t_end, timed_iters * kChunk, 0ull, rank, timed_iters, 3u);
        }
        return;
    }
    if (args.sub_mode == 16u) {
        bool is_active = false, is_writer = false;
        uint32_t slice_id = 0u, total_active = 0u;
        step0r_role(args, true, aic_idx, is_active, is_writer, slice_id, total_active);
        if (!is_active || total_active == 0u) return;

        auto* ctrl = reinterpret_cast<__gm__ BenchSyncCtrl*>(static_cast<uintptr_t>(args.sync_ctrl_gm));
        auto* out = reinterpret_cast<__gm__ WorkerOutSlot*>(static_cast<uintptr_t>(args.aic_out_gm)) + aic_idx;
        constexpr uint32_t kChunk = kProbeChunkBytes;  // 64 KiB
        constexpr uint64_t kSliceChunks = 32ull;       // 2 MiB disjoint per core
        const uint64_t base_gm = is_writer ? args.int_buf_b_gm : args.int_buf_a_gm;
        const uint64_t slice_base = static_cast<uint64_t>(slice_id) * kSliceChunks * kChunk;

        const uint64_t t_start = dut_sync_start(ctrl, total_active, 0u, 15000ull);
        const uint64_t t_deadline = t_start + 150000ull;  // 150 us steady-state overlap window
        uint64_t k = 0ull;

        if (!is_writer) {
            constexpr PipeEvent<PIPE_MTE2, PIPE_S> ev_done{0u};
            constexpr PipeEvent<PIPE_S, PIPE_MTE2> ev_free{2u};
            notify<PIPE_S, PIPE_MTE2>(ev_free, 0u);
            notify<PIPE_S, PIPE_MTE2>(ev_free, 1u);
            auto issue_r = [&](uint64_t idx_k, uint32_t st) __aicore__ {
                const uint64_t off = slice_base + (idx_k & 31ull) * kChunk;
                wait<PIPE_S, PIPE_MTE2>(ev_free, st);
                l1_ptr<float8_e4m3_t, Major::K> l1_dst(128u, 512u, static_cast<uintptr_t>(st * kChunk));
                copy_gm_to_l1(l1_dst,
                              gm_ptr<float8_e4m3_t, Major::K>(512u, static_cast<uintptr_t>(base_gm + off)),
                              128u, 512u, asc_load_l2_cache_mode::NOTALLOC_DROP);
                notify<PIPE_MTE2, PIPE_S>(ev_done, st);
            };
            issue_r(0ull, 0u);
            issue_r(1ull, 1u);
            k = 2ull;
            while (now_cycle() < t_deadline) {
                const uint32_t st = static_cast<uint32_t>(k & 1u);
                wait<PIPE_MTE2, PIPE_S>(ev_done, st);
                notify<PIPE_S, PIPE_MTE2>(ev_free, st);
                issue_r(k, st);
                ++k;
            }
            wait<PIPE_MTE2, PIPE_S>(ev_done, 0u);
            notify<PIPE_S, PIPE_MTE2>(ev_free, 0u);
            wait<PIPE_MTE2, PIPE_S>(ev_done, 1u);
            notify<PIPE_S, PIPE_MTE2>(ev_free, 1u);
            wait<PIPE_S, PIPE_MTE2>(ev_free, 0u);
            wait<PIPE_S, PIPE_MTE2>(ev_free, 1u);
        } else {
            constexpr PipeEvent<PIPE_FIX, PIPE_S> ev_done{0u};
            constexpr PipeEvent<PIPE_S, PIPE_FIX> ev_free{2u};
            constexpr l0c_ptr<float> kL0C(128u, 128u, 0u);  // 128x128 FP32 = 64 KiB
            notify<PIPE_S, PIPE_FIX>(ev_free, 0u);
            notify<PIPE_S, PIPE_FIX>(ev_free, 1u);
            auto issue_w = [&](uint64_t idx_k, uint32_t st) __aicore__ {
                const uint64_t off = slice_base + (idx_k & 31ull) * kChunk;
                wait<PIPE_S, PIPE_FIX>(ev_free, st);
                copy_l0c_to_gm<float, float>(
                    reinterpret_cast<__gm__ float*>(static_cast<uintptr_t>(base_gm + off)),
                    kL0C, 128u, 128u, 128u,
                    asc_store_l2_cache_mode::NOTALLOC_CLEAN,
                    asc_quant_mode::NoQuant, false, false,
                    asc_unit_flag_mode::DISABLE);
                notify<PIPE_FIX, PIPE_S>(ev_done, st);
            };
            issue_w(0ull, 0u);
            issue_w(1ull, 1u);
            k = 2ull;
            while (now_cycle() < t_deadline) {
                const uint32_t st = static_cast<uint32_t>(k & 1u);
                wait<PIPE_FIX, PIPE_S>(ev_done, st);
                notify<PIPE_S, PIPE_FIX>(ev_free, st);
                issue_w(k, st);
                ++k;
            }
            wait<PIPE_FIX, PIPE_S>(ev_done, 0u);
            notify<PIPE_S, PIPE_FIX>(ev_free, 0u);
            wait<PIPE_FIX, PIPE_S>(ev_done, 1u);
            notify<PIPE_S, PIPE_FIX>(ev_free, 1u);
            wait<PIPE_S, PIPE_FIX>(ev_free, 0u);
            wait<PIPE_S, PIPE_FIX>(ev_free, 1u);
        }
        asc_sync_pipe(PIPE_ALL);
        const uint64_t t_end = now_cycle();
        write_out_slot(out, t_start, t_end, k * kChunk, is_writer ? 1ull : 0ull, 0ull, k, 3u);
        return;
    }

    if (args.sub_mode == 12u || args.sub_mode == 13u) return;  // AIV writer handles warming + signal
    const uint32_t n_aic = (args.dut_cores >= 1u) ? args.dut_cores : kMaxAICores;
    if (args.sub_mode == 14u) {
        // Cross-Half Clean Snoop: ONLY aic_idx == 16 (Half1) warms 0..sweep_bytes clean into L2_1!
        if (aic_idx != 16u) return;
    } else if (aic_idx >= n_aic) {
        return;
    }

    auto* ctrl = reinterpret_cast<__gm__ BenchSyncCtrl*>(static_cast<uintptr_t>(args.sync_ctrl_gm));
    auto* out = reinterpret_cast<__gm__ WorkerOutSlot*>(static_cast<uintptr_t>(args.aic_out_gm)) + aic_idx;

    constexpr uint32_t kTileBytes = kBlockM * kGmmBlockK;  // 128 * 256 = 32768 B (32 KiB)
    constexpr l1_ptr<float8_e4m3_t, Major::K> kL1{kBlockM, kGmmBlockK, 0u};
    constexpr PipeEvent<PIPE_MTE2, PIPE_S> ev_done{0u};
    constexpr PipeEvent<PIPE_S, PIPE_MTE2> ev_free{2u};

    const uint64_t total_tiles = args.sweep_bytes / kTileBytes;
    if (args.sub_mode == 15u) {
        // AIC tile-size / pipeline-depth sweep (delay_us: 0=32K/2st, 1=64K/2st, 2=128K/2st, 3=32K/4st)
        const uint32_t cfg = args.delay_us;
        const uint32_t tm = (cfg == 2u) ? 256u : 128u;
        const uint32_t tk = (cfg == 1u || cfg == 2u) ? 512u : 256u;
        const uint32_t n_st = (cfg == 3u) ? 4u : 2u;
        const uint64_t t_bytes = static_cast<uint64_t>(tm) * static_cast<uint64_t>(tk);
        const uint64_t n_tot = args.sweep_bytes / t_bytes;
        const uint64_t n_my = n_tot / n_aic;
        const uint64_t s_base = static_cast<uint64_t>(aic_idx) * n_my;
        const asc_load_l2_cache_mode lm = decode_load_mode(args.l2_read_mode);
        const uint64_t b_src = args.int_buf_b_gm;

        auto run_big_pass = [&](asc_load_l2_cache_mode mode) __aicore__ -> uint64_t {
            for (uint32_t s = 0u; s < n_st; ++s) notify<PIPE_S, PIPE_MTE2>(ev_free, s);
            const uint64_t ts = now_cycle();
            for (uint64_t k = 0ull; k < n_my; ++k) {
                const uint32_t st = static_cast<uint32_t>(k % n_st);
                if (k >= n_st) {
                    wait<PIPE_MTE2, PIPE_S>(ev_done, st);
                    notify<PIPE_S, PIPE_MTE2>(ev_free, st);
                }
                wait<PIPE_S, PIPE_MTE2>(ev_free, st);
                l1_ptr<float8_e4m3_t, Major::K> l1_dst(tm, tk, static_cast<uintptr_t>(st * t_bytes));
                copy_gm_to_l1(l1_dst,
                              gm_ptr<float8_e4m3_t, Major::K>(tk, static_cast<uintptr_t>(b_src + (s_base + k) * t_bytes)),
                              tm, tk, mode);
                notify<PIPE_MTE2, PIPE_S>(ev_done, st);
            }
            const uint64_t tail = (n_my < n_st) ? n_my : static_cast<uint64_t>(n_st);
            for (uint64_t d = 0ull; d < tail; ++d) {
                const uint32_t st = static_cast<uint32_t>((n_my - tail + d) % n_st);
                wait<PIPE_MTE2, PIPE_S>(ev_done, st);
                notify<PIPE_S, PIPE_MTE2>(ev_free, st);
            }
            for (uint32_t s = 0u; s < n_st; ++s) wait<PIPE_S, PIPE_MTE2>(ev_free, s);
            asc_sync_pipe(PIPE_ALL);
            return now_cycle() - ts;
        };

        (void)dut_sync_start(ctrl, n_aic, 0u, 15000ull);
        uint64_t p1 = 0ull;
        if (args.l2_read_mode != 2u) {
            p1 = run_big_pass(asc_load_l2_cache_mode::NORMAL_LAST_VICTIM);
        }
        const uint32_t prev = atomic_add32(&ctrl->producer_done_cnt, 1u);
        if (prev + 1u == n_aic) {
            store64(&ctrl->t_consumer_go_cycle, now_cycle() + 4000ull);
            dsb_ddr();
        }
        uint64_t t_go = 0ull;
        while ((t_go = load64(&ctrl->t_consumer_go_cycle)) == 0ull) spin_cycles(32u);
        while (now_cycle() < t_go) {}
        const uint64_t t_s = now_cycle();
        const uint64_t p2 = run_big_pass(lm);
        write_out_slot(out, t_s, t_s + p2, n_my * t_bytes, p1, p2, n_my, 3u);
        return;
    }
    const uint64_t t_q = total_tiles / n_aic;
    const uint64_t t_r = total_tiles % n_aic;
    uint64_t my_tiles = (args.sub_mode == 14u) ? total_tiles : ((total_tiles + n_aic - 1ull - aic_idx) / n_aic);
    uint64_t slice_base = (args.sub_mode == 14u) ? 0ull
        : (static_cast<uint64_t>(aic_idx) * t_q + ((aic_idx < t_r) ? static_cast<uint64_t>(aic_idx) : t_r));
    if (args.sub_mode == 6u) {
        // Unequal 3:1 load: c0..15 read 3 units (1.5x avg), c16..31 read 1 unit (0.5x avg)
        const uint64_t unit = total_tiles / 64ull;
        if (aic_idx < 16u) {
            my_tiles = 3ull * unit;
            slice_base = static_cast<uint64_t>(aic_idx) * 3ull * unit;
        } else {
            my_tiles = unit;
            slice_base = 48ull * unit + static_cast<uint64_t>(aic_idx - 16u) * unit;
        }
    } else if (args.sub_mode == 7u) {
        // Even/Odd alternating 3:1 load: even cores 3 units, odd cores 1 unit (each half-chip = 48 MiB at 96 MiB)
        const uint64_t unit = total_tiles / 64ull;
        const uint64_t pair = static_cast<uint64_t>(aic_idx >> 1u);
        if ((aic_idx & 1u) == 0u) {
            my_tiles = 3ull * unit;
            slice_base = pair * 4ull * unit;
        } else {
            my_tiles = unit;
            slice_base = pair * 4ull * unit + 3ull * unit;
        }
    }
    const asc_load_l2_cache_mode ld_mode = decode_load_mode(args.l2_read_mode);
    const uint64_t base_src = args.int_buf_b_gm;
    const bool contig_slice = (args.sub_mode == 1u || args.sub_mode >= 3u);
    const bool pack_16m_8m = (args.sub_mode == 5u);

    auto run_read_pass = [&](asc_load_l2_cache_mode mode, uint64_t p_base, uint64_t p_tiles, bool reverse_ord) __aicore__ -> uint64_t {
        notify<PIPE_S, PIPE_MTE2>(ev_free, 0u);
        notify<PIPE_S, PIPE_MTE2>(ev_free, 1u);
        const uint64_t ts = now_cycle();
        for (uint64_t k = 0ull; k < p_tiles; ++k) {
            const uint32_t st = static_cast<uint32_t>(k & 1u);
            const uint64_t eff_k = reverse_ord ? (p_tiles - 1ull - k) : k;
            const uint64_t g_tile = contig_slice ? (p_base + eff_k) : (eff_k * n_aic + aic_idx);
            uint64_t byte_off = g_tile * kTileBytes;
            if (pack_16m_8m) {
                const uint64_t grp = g_tile >> 8u;
                const uint64_t in_grp = g_tile & 255ull;
                byte_off = grp * (16ull * 1024ull * 1024ull) + in_grp * kTileBytes;
            } else if (args.sub_mode == 9u) {
                // Pack every 4 MiB (128 tiles) at stride = args.delay_us MiB (8 or 16 MiB)
                const uint64_t grp = g_tile >> 7u;
                const uint64_t in_grp = g_tile & 127ull;
                const uint64_t stride_b = static_cast<uint64_t>(args.delay_us) * 1024ull * 1024ull;
                byte_off = grp * stride_b + in_grp * kTileBytes;
            }
            wait<PIPE_S, PIPE_MTE2>(ev_free, st);
            copy_gm_to_l1(
                kL1[st],
                gm_ptr<float8_e4m3_t, Major::K>(kGmmBlockK, static_cast<uintptr_t>(base_src + byte_off)),
                kBlockM, kGmmBlockK, mode);
            notify<PIPE_MTE2, PIPE_S>(ev_done, st);
            if (k >= 1ull) {
                const uint32_t prev_st = static_cast<uint32_t>((k - 1ull) & 1u);
                wait<PIPE_MTE2, PIPE_S>(ev_done, prev_st);
                notify<PIPE_S, PIPE_MTE2>(ev_free, prev_st);
            }
        }
        if (p_tiles >= 1ull) {
            const uint32_t last_st = static_cast<uint32_t>((p_tiles - 1ull) & 1u);
            wait<PIPE_MTE2, PIPE_S>(ev_done, last_st);
            notify<PIPE_S, PIPE_MTE2>(ev_free, last_st);
        }
        wait<PIPE_S, PIPE_MTE2>(ev_free, 0u);
        wait<PIPE_S, PIPE_MTE2>(ev_free, 1u);
        asc_sync_pipe(PIPE_ALL);
        return now_cycle() - ts;
    };

    uint64_t pass1_dur = 0ull;
    if (args.sub_mode >= 1u && args.sub_mode != 10u) {
        const uint32_t sync_n = (args.sub_mode == 14u) ? 1u : n_aic;
        (void)dut_sync_start(ctrl, sync_n, 0u, 15000ull);
        if (args.l2_read_mode != 2u) {
            pass1_dur = run_read_pass(asc_load_l2_cache_mode::NORMAL_LAST_VICTIM, slice_base, my_tiles, false);
        }
        const uint32_t prev = atomic_add32(&ctrl->producer_done_cnt, 1u);
        if (prev + 1u == sync_n) {
            store64(&ctrl->t_consumer_go_cycle, now_cycle() + 4000ull);
            dsb_ddr();
        }
        if (args.sub_mode == 3u || args.sub_mode == 4u || args.sub_mode == 14u) return;
    }

    // sub_mode == 8u: Equal Pass 1 warm -> 3:1 unequal (c0..15 72M, c16..31 24M) Pass 2 readback!
    if (args.sub_mode == 8u) {
        const uint64_t unit = total_tiles / 64ull;
        if (aic_idx < 16u) {
            my_tiles = 3ull * unit;
            slice_base = static_cast<uint64_t>(aic_idx) * 3ull * unit;
        } else {
            my_tiles = unit;
            slice_base = 48ull * unit + static_cast<uint64_t>(aic_idx - 16u) * unit;
        }
    }

    uint64_t t_go = 0ull;
    while ((t_go = load64(&ctrl->t_consumer_go_cycle)) == 0ull) {
        spin_cycles(32u);
    }
    while (now_cycle() < t_go) {}

    const uint64_t t_start = now_cycle();
    const uint64_t pass2_dur = run_read_pass(ld_mode, slice_base, my_tiles, args.sub_mode == 11u);
    const uint64_t t_end = t_start + pass2_dur;

    write_out_slot(out, t_start, t_end, my_tiles * kTileBytes, pass1_dur, pass2_dur, my_tiles, 3u);
}

}  // namespace a5_mem_bench::dev

#endif  // __CCE__
