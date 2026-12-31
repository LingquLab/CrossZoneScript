#pragma once

// Extended WIKI-driven microbenchmark experiments (Step 0w1):
//   - sub_mode == 22: NORMAL_PERSISTENT (2) way watermark + hidden 4-bit L2 modes (WBH 8/9, IDS 8/9, NOTALLOC_PW 5 / PI 6)
//   - sub_mode == 23: CMO preload (aclrtCmoAsync) Die landing, one-shot vs 2-pass, and concurrent Read-B + Write-C
//   - sub_mode == 24: Cross-Die write ping-pong & 128 B Sector vs 512 B Cache Line false-sharing boundary
//   - sub_mode == 25: Partial-line / unaligned write RMW (512/256/128/64/32 B, +32 B offset) + ATOM.G vs RED.G & scattered atomics

#ifdef __CCE__

#include <cstdint>
#include <simt_api/common_functions.h>
#include <simt_api/device_functions.h>
#include <deep_gemm/ascend.hpp>

#include "bench_common.hpp"
#include "device_primitives.hpp"

namespace a5_mem_bench::dev {

template <bool kDiscardRet>
__simt_vf__ __aicore__ __launch_bounds__(32)
void vf_step0w1_atomic_scatter(
    __gm__ uint32_t* base,
    uint32_t core_idx,
    uint32_t ops_per_thread,
    uint32_t same_addr,
    __ubuf__ uint64_t* ub_sink
) {
    const uint32_t tid = static_cast<uint32_t>(threadIdx.x);
    uint64_t acc = 0ull;
    if (same_addr != 0u) {
        for (uint32_t i = 0u; i < ops_per_thread; ++i) {
            if constexpr (kDiscardRet) {
                (void)asc_atomic_add(base, 1u);
            } else {
                acc += static_cast<uint64_t>(asc_atomic_add(base, 1u));
            }
        }
    } else {
        // Disjoint 64 B lines across all 32 cores x 32 threads x ops_per_thread
        const uint64_t stride_u32 = 16ull;  // 64 B
        const uint64_t my_base = (static_cast<uint64_t>(core_idx) * 32ull + static_cast<uint64_t>(tid)) *
                                 static_cast<uint64_t>(ops_per_thread) * stride_u32;
        for (uint32_t i = 0u; i < ops_per_thread; ++i) {
            __gm__ uint32_t* p = base + my_base + static_cast<uint64_t>(i) * stride_u32;
            if constexpr (kDiscardRet) {
                (void)asc_atomic_add(p, 1u);
            } else {
                acc += static_cast<uint64_t>(asc_atomic_add(p, 1u));
            }
        }
    }
    if (!kDiscardRet && tid == 0u) {
        ub_sink[0] = acc;
    }
}

__aicore__ inline void run_step0w1_aiv(const BenchArgs& args, uint32_t aiv_idx, __ubuf__ uint8_t* ub_window) {
    auto* ctrl = reinterpret_cast<__gm__ BenchSyncCtrl*>(static_cast<uintptr_t>(args.sync_ctrl_gm));
    auto* out  = reinterpret_cast<__gm__ WorkerOutSlot*>(static_cast<uintptr_t>(args.aiv_out_gm)) + aiv_idx;

    // -------------------------------------------------------------------------
    // sub_mode == 22: Persistent watermark & Hidden 4-bit L2 modes
    //   delay_us: bits[3:0]=op, bits[7:4]=raw_m1, bits[11:8]=raw_m2, bits[15:12]=raw_m3
    // -------------------------------------------------------------------------
    if (args.sub_mode == 22u) {
        const uint32_t op     = args.delay_us & 0xFu;
        const uint32_t raw_m1 = (args.delay_us >> 4u) & 0xFu;
        const uint32_t raw_m2 = (args.delay_us >> 8u) & 0xFu;
        const uint32_t raw_m3 = (args.delay_us >> 12u) & 0xFu;

        auto* ub0 = reinterpret_cast<__ubuf__ uint8_t*>(0u);
        auto* ub1 = reinterpret_cast<__ubuf__ uint8_t*>(32768u);

        auto stream_read_32k = [&](uint64_t base_gm, uint64_t total_bytes, uint32_t rank, uint32_t nc,
                                   uint32_t raw_ld) __aicore__ -> uint64_t {
            constexpr uint32_t kC = 32768u;
            const uint64_t n_chunks = total_bytes / kC;
            const uint64_t my_c = n_chunks / nc;
            const uint64_t s_base = static_cast<uint64_t>(rank) * my_c;
            const auto ld_mode = static_cast<asc_load_l2_cache_mode>(raw_ld);
            constexpr PipeEvent<PIPE_MTE2, PIPE_S> ev_done{0u};
            constexpr PipeEvent<PIPE_S, PIPE_MTE2> ev_free{2u};
            notify<PIPE_S, PIPE_MTE2>(ev_free, 0u);
            notify<PIPE_S, PIPE_MTE2>(ev_free, 1u);
            const uint64_t ts = now_cycle();
            auto issue_r = [&](uint64_t k, uint32_t st) __aicore__ {
                auto* src = reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(base_gm + (s_base + k) * kC));
                wait<PIPE_S, PIPE_MTE2>(ev_free, st);
                deep_gemm::copy_gm_to_ub((st == 0u) ? ub0 : ub1, src, 1u, kC, kC, ld_mode);
                notify<PIPE_MTE2, PIPE_S>(ev_done, st);
            };
            issue_r(0ull, 0u);
            if (my_c >= 2ull) {
                issue_r(1ull, 1u);
                for (uint64_t k = 2ull; k < my_c; ++k) {
                    const uint32_t st = static_cast<uint32_t>(k & 1u);
                    wait<PIPE_MTE2, PIPE_S>(ev_done, st);
                    notify<PIPE_S, PIPE_MTE2>(ev_free, st);
                    issue_r(k, st);
                }
                wait<PIPE_MTE2, PIPE_S>(ev_done, 0u);
                notify<PIPE_S, PIPE_MTE2>(ev_free, 0u);
                wait<PIPE_MTE2, PIPE_S>(ev_done, 1u);
                notify<PIPE_S, PIPE_MTE2>(ev_free, 1u);
            } else {
                wait<PIPE_MTE2, PIPE_S>(ev_done, 0u);
                notify<PIPE_S, PIPE_MTE2>(ev_free, 0u);
            }
            wait<PIPE_S, PIPE_MTE2>(ev_free, 0u);
            wait<PIPE_S, PIPE_MTE2>(ev_free, 1u);
            asc_sync_pipe(PIPE_ALL);
            return now_cycle() - ts;
        };

        auto stream_write_32k = [&](uint64_t base_gm, uint64_t total_bytes, uint32_t rank, uint32_t nc,
                                    uint32_t raw_st) __aicore__ -> uint64_t {
            constexpr uint32_t kC = 32768u;
            const uint64_t n_chunks = total_bytes / kC;
            const uint64_t my_c = n_chunks / nc;
            const uint64_t s_base = static_cast<uint64_t>(rank) * my_c;
            const auto st_mode = static_cast<asc_store_l2_cache_mode>(raw_st);
            constexpr PipeEvent<PIPE_MTE3, PIPE_S> ev_done{0u};
            constexpr PipeEvent<PIPE_S, PIPE_MTE3> ev_free{2u};
            notify<PIPE_S, PIPE_MTE3>(ev_free, 0u);
            notify<PIPE_S, PIPE_MTE3>(ev_free, 1u);
            const uint64_t ts = now_cycle();
            auto issue_w = [&](uint64_t k, uint32_t st) __aicore__ {
                auto* dst = reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(base_gm + (s_base + k) * kC));
                wait<PIPE_S, PIPE_MTE3>(ev_free, st);
                deep_gemm::copy_ub_to_gm(dst, (st == 0u) ? ub0 : ub1, 1u, kC, kC, st_mode);
                notify<PIPE_MTE3, PIPE_S>(ev_done, st);
            };
            issue_w(0ull, 0u);
            if (my_c >= 2ull) {
                issue_w(1ull, 1u);
                for (uint64_t k = 2ull; k < my_c; ++k) {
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
            return now_cycle() - ts;
        };

        if (op == 0u) {
            // Persistent watermark: DDie0 16 AIV load P MiB (raw_m1) -> stream 128 MiB d_int_a (raw_m2) -> timed readback P MiB (raw_m3)
            if (aiv_idx >= 16u) return;
            const uint64_t p_bytes = args.sweep_bytes;
            const uint64_t fl_bytes = 128ull * 1024ull * 1024ull;
            (void)dut_sync_start(ctrl, 16u, 0u, 15000ull);
            const uint64_t d1 = stream_read_32k(args.int_buf_b_gm, p_bytes, aiv_idx, 16u, raw_m1);
            if (raw_m2 != 15u) {
                (void)stream_read_32k(args.int_buf_a_gm, fl_bytes, aiv_idx, 16u, raw_m2);
            }
            if (atomic_add32(&ctrl->producer_done_cnt, 1u) + 1u == 16u) {
                store64(&ctrl->t_consumer_go_cycle, now_cycle() + 4000ull);
                dsb_ddr();
            }
            uint64_t t_go = 0ull;
            while ((t_go = load64(&ctrl->t_consumer_go_cycle)) == 0ull) spin_cycles(32u);
            while (now_cycle() < t_go) {}
            const uint64_t ts = now_cycle();
            const uint64_t d3 = stream_read_32k(args.int_buf_b_gm, p_bytes, aiv_idx, 16u, raw_m3);
            write_out_slot(out, ts, ts + d3, p_bytes / 16u, d1, d3, p_bytes / 32768u, 1u);
            return;
        }

        if (op == 1u || op == 2u) {
            // op==1: WBH test: DDie0 16 AIV write 32 MiB with raw_m1 -> cons_die (raw_m2: 0=DDie0, 1=DDie1) reads back with NOTALLOC_KEEP (4)
            // op==2: IDS test: DDie0 16 AIV read  32 MiB with raw_m1 -> cons_die (raw_m2: 0=DDie0, 1=DDie1) reads back with NOTALLOC_KEEP (4)
            const uint32_t cons_die = raw_m2 & 1u;
            const bool is_prod = (aiv_idx < 16u);
            const bool is_cons = (cons_die == 0u) ? (aiv_idx < 16u) : (aiv_idx >= 16u && aiv_idx < 32u);
            if (!is_prod && !is_cons) return;
            const uint64_t sz = args.sweep_bytes;
            uint64_t d1 = 0ull;
            if (is_prod) {
                if (op == 1u) {
                    deep_gemm::copy_gm_to_ub(ub0, reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(args.int_hot_l2_gm)),
                                             1u, 32768u, 32768u, asc_load_l2_cache_mode::NOTALLOC_DROP);
                    deep_gemm::copy_gm_to_ub(ub1, reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(args.int_hot_l2_gm)),
                                             1u, 32768u, 32768u, asc_load_l2_cache_mode::NOTALLOC_DROP);
                    pipe_fence<PIPE_MTE2, PIPE_MTE3>(5u);
                }
                (void)dut_sync_start(ctrl, 16u, 0u, 15000ull);
                d1 = (op == 1u) ? stream_write_32k(args.int_buf_b_gm, sz, aiv_idx, 16u, raw_m1)
                                : stream_read_32k(args.int_buf_b_gm, sz, aiv_idx, 16u, raw_m1);
                if (atomic_add32(&ctrl->producer_done_cnt, 1u) + 1u == 16u) {
                    store64(&ctrl->t_consumer_go_cycle, now_cycle() + 4000ull);
                    dsb_ddr();
                }
                if (!is_cons) return;
            }
            uint64_t t_go = 0ull;
            while ((t_go = load64(&ctrl->t_consumer_go_cycle)) == 0ull) spin_cycles(32u);
            while (now_cycle() < t_go) {}
            const uint32_t rank = (cons_die == 0u) ? aiv_idx : (aiv_idx - 16u);
            const uint64_t ts = now_cycle();
            const uint64_t d2 = stream_read_32k(args.int_buf_b_gm, sz, rank, 16u, 4u);  // NOTALLOC_KEEP
            write_out_slot(out, ts, ts + d2, sz / 16u, d1, d2, sz / 32768u, 1u);
            return;
        }

        if (op == 3u) {
            // Overwrite 32 MiB existing dirty L2 on DDie0 with raw_m1 (1=LV, 4=CI, 5=PW, 6=PI, 12=WT):
            //   Primary timed = Phase 2 overwrite duration; aux_b = Phase 3 NOTALLOC_KEEP readback duration!
            if (aiv_idx >= 16u) return;
            const uint64_t sz = args.sweep_bytes;
            deep_gemm::copy_gm_to_ub(ub0, reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(args.int_hot_l2_gm)),
                                     1u, 32768u, 32768u, asc_load_l2_cache_mode::NOTALLOC_DROP);
            deep_gemm::copy_gm_to_ub(ub1, reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(args.int_hot_l2_gm)),
                                     1u, 32768u, 32768u, asc_load_l2_cache_mode::NOTALLOC_DROP);
            pipe_fence<PIPE_MTE2, PIPE_MTE3>(5u);

            // Phase 1: pre-dirty 32 MiB into L2_0 via NORMAL_LAST_VICTIM (1)
            (void)stream_write_32k(args.int_buf_b_gm, sz, aiv_idx, 16u, 1u);
            (void)dut_sync_start(ctrl, 16u, 0u, 15000ull);
            // Phase 2 (primary): overwrite with raw_m1
            const uint64_t ts = now_cycle();
            const uint64_t d2 = stream_write_32k(args.int_buf_b_gm, sz, aiv_idx, 16u, raw_m1);
            if (atomic_add32(&ctrl->producer_done_cnt, 1u) + 1u == 16u) {
                store64(&ctrl->t_consumer_go_cycle, now_cycle() + 4000ull);
                dsb_ddr();
            }
            uint64_t t_go = 0ull;
            while ((t_go = load64(&ctrl->t_consumer_go_cycle)) == 0ull) spin_cycles(32u);
            while (now_cycle() < t_go) {}
            // Phase 3 (aux_b): readback with NOTALLOC_KEEP (4) to check whether dirty lines survived in L2_0 or were invalidated
            const uint64_t d3 = stream_read_32k(args.int_buf_b_gm, sz, aiv_idx, 16u, 4u);
            write_out_slot(out, ts, ts + d2, sz / 16u, d2, d3, sz / 32768u, 1u);
            return;
        }
        return;
    }

    // -------------------------------------------------------------------------
    // sub_mode == 23: CMO preload consumer read (one-shot / 2-pass / concurrent Read-B + Write-C)
    //   delay_us: bits[3:0]=op (0=pure read, 1=16R+16W concurrent),
    //             bits[7:4]=die_sel (0=DDie0 16c, 1=DDie1 16c, 2=Both 32c),
    //             bits[11:8]=raw_ld_mode (0=FV, 1=LV, 4=KEEP, 6=DROP),
    //             bits[15:12]=passes (1 or 2)
    // -------------------------------------------------------------------------
    if (args.sub_mode == 23u) {
        const uint32_t op      = args.delay_us & 0xFu;
        const uint32_t die_sel = (args.delay_us >> 4u) & 0xFu;
        const uint32_t raw_ld  = (args.delay_us >> 8u) & 0xFu;
        const uint32_t passes  = ((args.delay_us >> 12u) & 0xFu) ? ((args.delay_us >> 12u) & 0xFu) : 1u;

        constexpr uint32_t kC = 65536u;
        auto* ub0 = reinterpret_cast<__ubuf__ uint8_t*>(0u);
        auto* ub1 = reinterpret_cast<__ubuf__ uint8_t*>(kC);

        if (op == 0u) {
            uint32_t nc = 16u, rank = 999u;
            if (die_sel == 0u && aiv_idx < 16u) { nc = 16u; rank = aiv_idx; }
            else if (die_sel == 1u && aiv_idx >= 16u && aiv_idx < 32u) { nc = 16u; rank = aiv_idx - 16u; }
            else if (die_sel == 2u && aiv_idx < 32u) { nc = 32u; rank = aiv_idx; }
            if (rank >= nc) return;

            const uint64_t total_chunks = args.sweep_bytes / kC;
            const uint64_t my_c = total_chunks / nc;
            const uint64_t s_base = static_cast<uint64_t>(rank) * my_c;
            const auto ld_mode = static_cast<asc_load_l2_cache_mode>(raw_ld);
            const uint64_t t_start = dut_sync_start(ctrl, nc, 0u, 15000ull);
            uint64_t p1_dur = 0ull, p2_dur = 0ull;
            for (uint32_t p = 0u; p < passes; ++p) {
                constexpr PipeEvent<PIPE_MTE2, PIPE_S> ev_done{0u};
                constexpr PipeEvent<PIPE_S, PIPE_MTE2> ev_free{2u};
                notify<PIPE_S, PIPE_MTE2>(ev_free, 0u);
                notify<PIPE_S, PIPE_MTE2>(ev_free, 1u);
                const uint64_t ps = now_cycle();
                auto issue_r = [&](uint64_t k, uint32_t st) __aicore__ {
                    auto* src = reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(args.int_buf_b_gm + (s_base + k) * kC));
                    wait<PIPE_S, PIPE_MTE2>(ev_free, st);
                    deep_gemm::copy_gm_to_ub((st == 0u) ? ub0 : ub1, src, 1u, kC, kC, ld_mode);
                    notify<PIPE_MTE2, PIPE_S>(ev_done, st);
                };
                issue_r(0ull, 0u);
                issue_r(1ull, 1u);
                for (uint64_t k = 2ull; k < my_c; ++k) {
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
                const uint64_t pd = now_cycle() - ps;
                if (p == 0u) p1_dur = pd;
                p2_dur = pd;
            }
            const uint64_t t_end = now_cycle();
            write_out_slot(out, t_start, t_end, my_c * kC * passes, p1_dur, p2_dur, my_c, 1u);
            return;
        }

        if (op == 1u) {
            // Simulated GMM+CMO on 32 Blocks (kSpreadSub0): even blocks (16c: 8/Die) read preloaded B (args.sweep_bytes),
            // odd blocks (16c: 8/Die) concurrently write 48 MiB output C into d_int_a (NORMAL_LAST_VICTIM) to compete for L2!
            // Reports ONLY the 16 reader cores as role=1u so we see exact B-read throughput under concurrent C-write!
            if (aiv_idx >= 32u) return;
            const bool is_reader = ((aiv_idx & 1u) == 0u);
            const uint32_t rank = aiv_idx >> 1u;  // 0..15 (0..7 on DDie0, 8..15 on DDie1)
            if (!is_reader) {
                deep_gemm::copy_gm_to_ub(ub0, reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(args.int_hot_l2_gm)),
                                         1u, kC, kC, asc_load_l2_cache_mode::NOTALLOC_DROP);
                deep_gemm::copy_gm_to_ub(ub1, reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(args.int_hot_l2_gm)),
                                         1u, kC, kC, asc_load_l2_cache_mode::NOTALLOC_DROP);
                pipe_fence<PIPE_MTE2, PIPE_MTE3>(5u);
            }
            const uint64_t t_start = dut_sync_start(ctrl, 32u, 0u, 15000ull);
            if (is_reader) {
                const uint64_t my_c = (args.sweep_bytes / kC) / 16u;
                const uint64_t s_base = static_cast<uint64_t>(rank) * my_c;
                const auto ld_mode = static_cast<asc_load_l2_cache_mode>(raw_ld);
                for (uint32_t p = 0u; p < passes; ++p) {
                    constexpr PipeEvent<PIPE_MTE2, PIPE_S> ev_done{0u};
                    constexpr PipeEvent<PIPE_S, PIPE_MTE2> ev_free{2u};
                    notify<PIPE_S, PIPE_MTE2>(ev_free, 0u);
                    notify<PIPE_S, PIPE_MTE2>(ev_free, 1u);
                    auto issue_r = [&](uint64_t k, uint32_t st) __aicore__ {
                        auto* src = reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(args.int_buf_b_gm + (s_base + k) * kC));
                        wait<PIPE_S, PIPE_MTE2>(ev_free, st);
                        deep_gemm::copy_gm_to_ub((st == 0u) ? ub0 : ub1, src, 1u, kC, kC, ld_mode);
                        notify<PIPE_MTE2, PIPE_S>(ev_done, st);
                    };
                    issue_r(0ull, 0u);
                    issue_r(1ull, 1u);
                    for (uint64_t k = 2ull; k < my_c; ++k) {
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
                }
                const uint64_t t_end = now_cycle();
                write_out_slot(out, t_start, t_end, my_c * kC * passes, 0ull, 0ull, my_c, 1u);
            } else {
                const uint64_t c_bytes = 48ull * 1024ull * 1024ull;
                const uint64_t my_c = (c_bytes / kC) / 16u;
                const uint64_t s_base = static_cast<uint64_t>(rank) * my_c;
                for (uint32_t p = 0u; p < passes; ++p) {
                    constexpr PipeEvent<PIPE_MTE3, PIPE_S> ev_done{0u};
                    constexpr PipeEvent<PIPE_S, PIPE_MTE3> ev_free{2u};
                    notify<PIPE_S, PIPE_MTE3>(ev_free, 0u);
                    notify<PIPE_S, PIPE_MTE3>(ev_free, 1u);
                    auto issue_w = [&](uint64_t k, uint32_t st) __aicore__ {
                        auto* dst = reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(args.int_buf_a_gm + (s_base + k) * kC));
                        wait<PIPE_S, PIPE_MTE3>(ev_free, st);
                        deep_gemm::copy_ub_to_gm(dst, (st == 0u) ? ub0 : ub1, 1u, kC, kC, asc_store_l2_cache_mode::NORMAL_LAST_VICTIM);
                        notify<PIPE_MTE3, PIPE_S>(ev_done, st);
                    };
                    issue_w(0ull, 0u);
                    issue_w(1ull, 1u);
                    for (uint64_t k = 2ull; k < my_c; ++k) {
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
                }
                const uint64_t t_end = now_cycle();
                write_out_slot(out, t_start, t_end, my_c * kC * passes, 0ull, 0ull, my_c, 2u);
            }
            return;
        }
        return;
    }

    // -------------------------------------------------------------------------
    // sub_mode == 24: Cross-Die Write Ping-Pong & 128 B Sector vs 512 B Line False Sharing
    //   delay_us: bit0=same_die (0: c0+c16 cross-Die, 1: c0+c1 same-Die),
    //             bit1=mode (0: 2-core 64B MTE3 hammering, 1: 16-core 8+8 64B MTE3 hammering on 8 lines)
    //   sweep_bytes: peer byte offset in {0, 64, 128, 256, 512, 4096}
    // -------------------------------------------------------------------------
    if (args.sub_mode == 24u) {
        const bool same_die = ((args.delay_us & 1u) != 0u);
        const bool multi16  = ((args.delay_us & 2u) != 0u);
        const uint64_t peer_off = args.sweep_bytes;
        const uint32_t iters = (args.iters >= 64u) ? args.iters : 4096u;

        bool active = false;
        uint32_t pair_id = 0u;
        bool is_peer = false;
        uint32_t n_act = 2u;
        if (!multi16) {
            n_act = 2u;
            if (aiv_idx == 0u) { active = true; pair_id = 0u; is_peer = false; }
            else if (aiv_idx == (same_die ? 1u : 16u)) { active = true; pair_id = 0u; is_peer = true; }
        } else {
            n_act = 16u;
            if (!same_die) {
                if (aiv_idx < 8u) { active = true; pair_id = aiv_idx; is_peer = false; }
                else if (aiv_idx >= 16u && aiv_idx < 24u) { active = true; pair_id = aiv_idx - 16u; is_peer = true; }
            } else {
                if (aiv_idx < 8u) { active = true; pair_id = aiv_idx; is_peer = false; }
                else if (aiv_idx < 16u) { active = true; pair_id = aiv_idx - 8u; is_peer = true; }
            }
        }
        if (!active) return;

        auto* ub0 = reinterpret_cast<__ubuf__ uint8_t*>(0u);
        deep_gemm::copy_gm_to_ub(ub0, reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(args.int_hot_l2_gm)),
                                 1u, 64u, 64u, asc_load_l2_cache_mode::NOTALLOC_DROP);
        pipe_fence<PIPE_MTE2, PIPE_MTE3>(5u);

        // Put each pair on its own isolated 64 KiB region so pairs never interfere with each other
        const uint64_t dst_addr = args.int_buf_b_gm + static_cast<uint64_t>(pair_id) * 65536ull + (is_peer ? peer_off : 0ull);
        auto* dst = reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(dst_addr));

        // Prewarm line
        asc_copy_ub2gm_align(dst, ub0, 1u, 64u, asc_store_l2_cache_mode::NORMAL_LAST_VICTIM, 64u, 64u);
        asc_sync_pipe(PIPE_ALL);
        dsb_ddr();

        const uint64_t t_start = dut_sync_start(ctrl, n_act, 0u, 15000ull);
        for (uint32_t i = 0u; i < iters; ++i) {
            asc_copy_ub2gm_align(dst, ub0, 1u, 64u, asc_store_l2_cache_mode::NORMAL_LAST_VICTIM, 64u, 64u);
            pipe_fence<PIPE_MTE3, PIPE_MTE3>(5u);
        }
        asc_sync_pipe(PIPE_ALL);
        dsb_ddr();
        const uint64_t t_end = now_cycle();
        write_out_slot(out, t_start, t_end, static_cast<uint64_t>(iters) * 64ull, iters, 0ull, iters, 1u);
        return;
    }

    // -------------------------------------------------------------------------
    // sub_mode == 25: Partial-line / unaligned write RMW & ATOM.G vs RED.G / scattered atomics
    //   delay_us: bits[3:0]=op (0=partial/unaligned write RMW, 1=atomic RED vs ATOM & scatter)
    // -------------------------------------------------------------------------
    if (args.sub_mode == 25u) {
        const uint32_t op = args.delay_us & 0xFu;
        if (op == 0u) {
            // 32 AIV cold write across 16,000 cache lines/core (250 MiB spanned < 256 MiB d_int_b)
            //   args.iters = burst_bytes in {512, 256, 128, 64, 32}
            //   delay_us bits[19:4] = dst_stride_bytes (512 for partial-line RMW, or burst_bytes)
            //   delay_us bits[27:20] = start_misalign (0 or 32 B)
            if (aiv_idx >= 32u) return;
            const uint32_t burst_len = args.iters;
            const uint32_t dst_stride = (args.delay_us >> 4u) & 0xFFFFu;
            const uint32_t misalign = (args.delay_us >> 20u) & 0xFFu;
            const auto st_mode = decode_store_mode(args.store_mode);

            constexpr uint32_t kRowsPerCall = 128u;
            constexpr uint32_t kCalls = 125u;  // 125 * 128 = 16,000 rows/core
            const uint64_t call_span = static_cast<uint64_t>(kRowsPerCall) * static_cast<uint64_t>(dst_stride);
            const uint64_t core_base = args.int_buf_b_gm + static_cast<uint64_t>(aiv_idx) * (8ull * 1024ull * 1024ull) + misalign;

            auto* ub0 = reinterpret_cast<__ubuf__ uint8_t*>(0u);
            auto* ub1 = reinterpret_cast<__ubuf__ uint8_t*>(65536u);
            deep_gemm::copy_gm_to_ub(ub0, reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(args.int_hot_l2_gm)),
                                     1u, 65536u, 65536u, asc_load_l2_cache_mode::NOTALLOC_DROP);
            deep_gemm::copy_gm_to_ub(ub1, reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(args.int_hot_l2_gm)),
                                     1u, 65536u, 65536u, asc_load_l2_cache_mode::NOTALLOC_DROP);
            pipe_fence<PIPE_MTE2, PIPE_MTE3>(5u);

            const uint64_t t_start = dut_sync_start(ctrl, 32u, 0u, 15000ull);
            constexpr PipeEvent<PIPE_MTE3, PIPE_S> ev_done{0u};
            constexpr PipeEvent<PIPE_S, PIPE_MTE3> ev_free{2u};
            notify<PIPE_S, PIPE_MTE3>(ev_free, 0u);
            notify<PIPE_S, PIPE_MTE3>(ev_free, 1u);
            auto issue_w = [&](uint32_t k, uint32_t st) __aicore__ {
                auto* dst = reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(core_base + static_cast<uint64_t>(k) * call_span));
                wait<PIPE_S, PIPE_MTE3>(ev_free, st);
                asc_copy_ub2gm_align(dst, (st == 0u) ? ub0 : ub1, kRowsPerCall, burst_len, st_mode, dst_stride, burst_len);
                notify<PIPE_MTE3, PIPE_S>(ev_done, st);
            };
            issue_w(0u, 0u);
            issue_w(1u, 1u);
            for (uint32_t k = 2u; k < kCalls; ++k) {
                const uint32_t st = k & 1u;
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
            const uint64_t payload_bytes = static_cast<uint64_t>(kCalls) * kRowsPerCall * burst_len;
            write_out_slot(out, t_start, t_end, payload_bytes, kCalls * kRowsPerCall, 0ull, burst_len, 1u);
            return;
        }

        if (op == 1u) {
            // ATOM.G (ret used) vs RED.G (ret discarded) & Same-Address vs Scattered (Scalar & 32-thread SIMT VF!)
            const uint32_t n_c = args.dut_cores;
            if (aiv_idx >= n_c || n_c == 0u) return;
            const uint32_t kind = (args.delay_us >> 4u) & 0xFu;
            const uint32_t ops  = (args.iters >= 1u) ? args.iters : 128u;
            auto* base_u32 = reinterpret_cast<__gm__ uint32_t*>(static_cast<uintptr_t>(args.int_buf_b_gm));
            auto* ub_sink  = reinterpret_cast<__ubuf__ uint64_t*>(ub_window);

            const uint64_t t_start = dut_sync_start(ctrl, n_c, 0u, 15000ull);
            uint64_t sink = 0ull;
            uint64_t total_ops = ops;
            if (kind == 0u) {
                // Scalar ATOM.G (ret used), same address
                for (uint32_t i = 0u; i < ops; ++i) sink += static_cast<uint64_t>(__builtin_cce_atom_add_G_u32(base_u32, 1u, 0u));
                dsb_ddr();
            } else if (kind == 1u) {
                // Scalar discard ret (check if compiler emits RED.G or ATOM.G), same address
                for (uint32_t i = 0u; i < ops; ++i) (void)__builtin_cce_atom_add_G_u32(base_u32, 1u, 0u);
                dsb_ddr();
            } else if (kind == 2u) {
                // Scalar ATOM.G (ret used), scattered distinct 64 B lines
                __gm__ uint32_t* p0 = base_u32 + static_cast<uint64_t>(aiv_idx) * 16384ull;
                for (uint32_t i = 0u; i < ops; ++i) sink += static_cast<uint64_t>(__builtin_cce_atom_add_G_u32(p0 + static_cast<uint64_t>(i) * 16ull, 1u, 0u));
                dsb_ddr();
            } else if (kind == 3u) {
                // Scalar discard ret, scattered distinct 64 B lines
                __gm__ uint32_t* p0 = base_u32 + static_cast<uint64_t>(aiv_idx) * 16384ull;
                for (uint32_t i = 0u; i < ops; ++i) (void)__builtin_cce_atom_add_G_u32(p0 + static_cast<uint64_t>(i) * 16ull, 1u, 0u);
                dsb_ddr();
            } else if (kind == 4u) {
                // SIMT 32-thread VF asc_atomic_add (ret used), scattered
                asc_vf_call<vf_step0w1_atomic_scatter<false>>(dim3(32, 1, 1), base_u32, aiv_idx, ops, 0u, ub_sink);
                pipe_fence<PIPE_V, PIPE_S>(5u);
                dsb_ddr();
                sink = ub_sink[0];
                total_ops = static_cast<uint64_t>(ops) * 32ull;
            } else if (kind == 5u) {
                // SIMT 32-thread VF asc_atomic_add (ret discarded -> RED.G), scattered
                asc_vf_call<vf_step0w1_atomic_scatter<true>>(dim3(32, 1, 1), base_u32, aiv_idx, ops, 0u, ub_sink);
                pipe_fence<PIPE_V, PIPE_S>(5u);
                dsb_ddr();
                total_ops = static_cast<uint64_t>(ops) * 32ull;
            } else if (kind == 6u) {
                // SIMT 32-thread VF asc_atomic_add (ret used), same address
                asc_vf_call<vf_step0w1_atomic_scatter<false>>(dim3(32, 1, 1), base_u32, aiv_idx, ops, 1u, ub_sink);
                pipe_fence<PIPE_V, PIPE_S>(5u);
                dsb_ddr();
                sink = ub_sink[0];
                total_ops = static_cast<uint64_t>(ops) * 32ull;
            } else if (kind == 7u) {
                // SIMT 32-thread VF asc_atomic_add (ret discarded -> RED.G), same address
                asc_vf_call<vf_step0w1_atomic_scatter<true>>(dim3(32, 1, 1), base_u32, aiv_idx, ops, 1u, ub_sink);
                pipe_fence<PIPE_V, PIPE_S>(5u);
                dsb_ddr();
                total_ops = static_cast<uint64_t>(ops) * 32ull;
            }
            const uint64_t t_end = now_cycle();
            write_out_slot(out, t_start, t_end, total_ops * 4ull, total_ops, 0ull, sink, 1u);
            return;
        }
        return;
    }
}

}  // namespace a5_mem_bench::dev
#endif
