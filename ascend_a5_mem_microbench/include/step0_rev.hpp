#pragma once

// Audit & Full-Saturation Re-verification Suite (Step 0rev, sub_mode == 26u):
//   - op == 0: MIX (block_idx, sub_id) uniqueness & cross-core system_cycle sync verification (32 AIC + 64 AIV)
//   - op == 1: Zero-cheat HBM Read/Write/Bidir full saturation (dedicated separate flush buffer, large disjoint
//              256 MiB read/write spans, configurable legitimate pipeline depth up to 192/256 KiB UB & 512 KiB L1,
//              balanced across DDie0/DDie1, BOTH fixed-role AND per-core concurrent MTE2+MTE3 R:W ratios!)
//   - op == 2: Clean 0% / 50% / 100% pure Cross-Die sweep (fixed non-overflowing 32-AIV producer, 64 KiB chunks,
//              Clean Read vs Dirty Write x L2Last vs KEEP across 32/64/80/96/128 MiB)
//   - op == 3: Clean CMO control (full reader+writer wall clock, NoCMO+KEEP vs CMO+KEEP/LV/DROP)
//   - op == 4: Pure spin kernel (T_prev us) for true dual-stream async CMO overlap end-to-end measurement

#ifdef __CCE__

#include <cstdint>
#include <simt_api/common_functions.h>
#include <simt_api/device_functions.h>
#include <deep_gemm/ascend.hpp>

#include "bench_common.hpp"
#include "device_primitives.hpp"

namespace a5_mem_bench::dev {

// Balanced per-Die fixed-role assignment for Step 0rev op==1 (layout==0):
//   Splits readers and writers proportionally across DDie 0 (idx 0..15) and DDie 1 (idx 16..31)
//   so neither Die is skewed purely to reads or purely to writes!
__aicore__ inline void step0rev_balanced_role(
    uint32_t idx, uint32_t max_cores, uint32_t n_r, uint32_t n_w,
    bool& active, bool& is_writer, uint32_t& slice_id, uint32_t& dir_total
) {
    active = false;
    is_writer = false;
    slice_id = 0u;
    dir_total = 0u;
    if (idx >= max_cores) return;

    // For 32 cores (idx 0..31): half = idx/16, pos = idx%16 (0..15).
    // For 64 AIVs (kSpreadSub0: sub0 is 0..31, sub1 is 32..63):
    //   slot0..15 = DDie0 sub0, slot16..31 = DDie1 sub0, slot32..47 = DDie0 sub1, slot48..63 = DDie1 sub1.
    // Remap to Die-balanced order: alternate DDie0 and DDie1 (pos 0..15 on sub0, then pos 0..15 on sub1).
    const uint32_t sub_grp = idx >> 5u;         // 0 for 0..31, 1 for 32..63
    const uint32_t in32 = idx & 31u;
    const uint32_t die = in32 >> 4u;            // 0 or 1
    const uint32_t pos = in32 & 15u;            // 0..15
    // Interleaved rank across Dies: (sub_grp * 32) + (pos * 2 + die) -> 0,1,2,3... alternates D0,D1!
    const uint32_t bal_rank = (sub_grp << 5u) + (pos << 1u) + die;

    if (bal_rank < n_r) {
        active = true;
        is_writer = false;
        slice_id = bal_rank;
        dir_total = n_r;
    } else if (bal_rank < n_r + n_w) {
        active = true;
        is_writer = true;
        slice_id = bal_rank - n_r;
        dir_total = n_w;
    }
}

__aicore__ inline void run_step0rev_aiv(const BenchArgs& args, uint32_t aiv_idx) {
    auto* ctrl = reinterpret_cast<__gm__ BenchSyncCtrl*>(static_cast<uintptr_t>(args.sync_ctrl_gm));
    auto* out  = reinterpret_cast<__gm__ WorkerOutSlot*>(static_cast<uintptr_t>(args.aiv_out_gm)) + aiv_idx;
    const uint32_t op = args.delay_us & 0xFu;

    // -------------------------------------------------------------------------
    // op == 0: MIX ID & clock sync sanity check (all 64 AIVs + 32 AICs = 96)
    // -------------------------------------------------------------------------
    if (op == 0u) {
        const uint32_t blk = static_cast<uint32_t>(asc_get_block_idx());
        const uint32_t sub = static_cast<uint32_t>(asc_get_sub_block_id());
        (void)dut_sync_start(ctrl, 96u, 0u, 15000ull);
        const uint64_t ts = now_cycle();
        write_out_slot(out, ts, ts, 0ull, blk, sub, aiv_idx, 1u);
        return;
    }

    // -------------------------------------------------------------------------
    // op == 4: Pure spin kernel (args.iters us) for true async CMO overlap E2E
    // -------------------------------------------------------------------------
    if (op == 4u) {
        if (aiv_idx >= 32u) return;
        const uint64_t t_start = dut_sync_start(ctrl, 32u, 0u, 5000ull);
        const uint64_t wait_cyc = static_cast<uint64_t>(args.iters) * 1000ull;
        while (now_cycle() < t_start + wait_cyc) {}
        const uint64_t t_end = now_cycle();
        write_out_slot(out, t_start, t_end, 0ull, wait_cyc, 0ull, 0ull, 1u);
        return;
    }

    // -------------------------------------------------------------------------
    // op == 1: Zero-cheat HBM Read/Write/Bidir Full Saturation
    //   delay_us:
    //     bits[3:0]   = 1 (op)
    //     bits[7:4]   = layout (0=balanced fixed-role, 1=96c per-block 2+1, 2=per-core concurrent MTE2+MTE3)
    //     bits[11:8]  = chunk_kb_code (0=32K, 1=48K, 2=64K)
    //     bits[15:12] = n_stages (2, 3, or 4)
    //     bits[19:16] = r_burst_ratio (for layout==2: 1..3)
    //     bits[23:20] = w_burst_ratio (for layout==2: 1..3)
    //     bits[27:24] = ld_mode_sel (0=NOTALLOC_DROP, 1=NOTALLOC_KEEP)
    //   For layout==0: dut_cores=aic_r, dut_aux_cores=aic_w, int_cores=aiv_r, iters=aiv_w
    //   For layout==1: store_mode=0..5 (same 2+1 combos as Step 0r)
    //   For layout==2: int_cores=n_aiv (32 or 64)
    // -------------------------------------------------------------------------
    if (op == 1u) {
        const uint32_t layout   = (args.delay_us >> 4u) & 0xFu;
        const uint32_t ck_code  = (args.delay_us >> 8u) & 0xFu;
        const uint32_t n_st     = ((args.delay_us >> 12u) & 0xFu) >= 2u ? ((args.delay_us >> 12u) & 0xFu) : 2u;
        const uint32_t r_rat    = ((args.delay_us >> 16u) & 0xFu) >= 1u ? ((args.delay_us >> 16u) & 0xFu) : 1u;
        const uint32_t w_rat    = ((args.delay_us >> 20u) & 0xFu) >= 1u ? ((args.delay_us >> 20u) & 0xFu) : 1u;
        const uint32_t ld_sel   = (args.delay_us >> 24u) & 0xFu;
        const uint32_t kChunk   = (ck_code == 0u) ? 32768u : ((ck_code == 1u) ? 49152u : 65536u);
        const auto ld_mode      = (ld_sel == 1u) ? asc_load_l2_cache_mode::NOTALLOC_KEEP
                                                 : asc_load_l2_cache_mode::NOTALLOC_DROP;
        const auto st_mode      = asc_store_l2_cache_mode::NOTALLOC_CLEAN;

        // Per-core concurrent MTE2 + MTE3 on N AIVs (layout == 2)
        if (layout == 2u) {
            const uint32_t n_aiv = args.int_cores;
            if (aiv_idx >= n_aiv || n_aiv == 0u) return;
            // Disjoint UB: Read uses [0, n_st * kChunk) <= 128 KiB (2x64K or 3x48K=144K); Write uses [144K, 144K+kChunk) <= 208 KiB
            // Wait: clamp write UB offset safely to 147456u (144 KiB) when kChunk <= 64 KiB -> max 208 KiB < 256 KiB UB!
            const uint32_t r_st = (n_st * kChunk <= 147456u) ? n_st : (147456u / kChunk);
            const uint32_t w_ub_off = 147456u;
            auto* w_ub = reinterpret_cast<__ubuf__ uint8_t*>(static_cast<uintptr_t>(w_ub_off));
            // Fill write UB with seeded 0x3c pattern from d_int_hot
            deep_gemm::copy_gm_to_ub(w_ub, reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(args.int_hot_l2_gm)),
                                     1u, kChunk, kChunk, asc_load_l2_cache_mode::NOTALLOC_DROP);
            pipe_fence<PIPE_MTE2, PIPE_MTE3>(5u);

            // Disjoint 256 MiB spans: each core owns (256 MiB / n_aiv) in d_int_a (read) and d_int_b (write)
            const uint64_t total_buf = 256ull * 1024ull * 1024ull;
            const uint64_t slice_bytes = total_buf / n_aiv;
            const uint64_t slice_chunks = slice_bytes / kChunk;
            const uint64_t r_base = args.int_buf_a_gm + static_cast<uint64_t>(aiv_idx) * slice_bytes;
            const uint64_t w_base = args.int_buf_b_gm + static_cast<uint64_t>(aiv_idx) * slice_bytes;

            const uint64_t t_start = dut_sync_start(ctrl, n_aiv, 0u, 15000ull);
            const uint64_t t_deadline = t_start + 200000ull;  // 200 us steady-state window

            constexpr PipeEvent<PIPE_MTE2, PIPE_S> ev_r_done{0u};
            constexpr PipeEvent<PIPE_S, PIPE_MTE2> ev_r_free{0u};
            constexpr PipeEvent<PIPE_MTE3, PIPE_S> ev_w_done{0u};
            constexpr PipeEvent<PIPE_S, PIPE_MTE3> ev_w_free{0u};
            for (uint32_t s = 0u; s < r_st; ++s) notify<PIPE_S, PIPE_MTE2>(ev_r_free, s);
            const uint32_t w_st = 2u;
            for (uint32_t s = 0u; s < w_st; ++s) notify<PIPE_S, PIPE_MTE3>(ev_w_free, s);

            uint64_t kr = 0ull, kw = 0ull;
            auto issue_r = [&](uint64_t idx) __aicore__ {
                const uint32_t st = static_cast<uint32_t>(idx % r_st);
                if (idx >= r_st) {
                    wait<PIPE_MTE2, PIPE_S>(ev_r_done, st);
                    notify<PIPE_S, PIPE_MTE2>(ev_r_free, st);
                }
                wait<PIPE_S, PIPE_MTE2>(ev_r_free, st);
                auto* dst_ub = reinterpret_cast<__ubuf__ uint8_t*>(static_cast<uintptr_t>(st * kChunk));
                auto* src_gm = reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(r_base + (idx % slice_chunks) * kChunk));
                deep_gemm::copy_gm_to_ub(dst_ub, src_gm, 1u, kChunk, kChunk, ld_mode);
                notify<PIPE_MTE2, PIPE_S>(ev_r_done, st);
            };
            auto issue_w = [&](uint64_t idx) __aicore__ {
                const uint32_t st = static_cast<uint32_t>(idx % w_st);
                if (idx >= w_st) {
                    wait<PIPE_MTE3, PIPE_S>(ev_w_done, st);
                    notify<PIPE_S, PIPE_MTE3>(ev_w_free, st);
                }
                wait<PIPE_S, PIPE_MTE3>(ev_w_free, st);
                auto* dst_gm = reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(w_base + (idx % slice_chunks) * kChunk));
                deep_gemm::copy_ub_to_gm(dst_gm, w_ub, 1u, kChunk, kChunk, st_mode);
                notify<PIPE_MTE3, PIPE_S>(ev_w_done, st);
            };

            while (now_cycle() < t_deadline) {
                for (uint32_t i = 0u; i < r_rat; ++i) { issue_r(kr); ++kr; }
                for (uint32_t i = 0u; i < w_rat; ++i) { issue_w(kw); ++kw; }
            }
            const uint64_t r_tail = (kr < r_st) ? kr : static_cast<uint64_t>(r_st);
            for (uint64_t d = 0ull; d < r_tail; ++d) {
                const uint32_t st = static_cast<uint32_t>((kr - r_tail + d) % r_st);
                wait<PIPE_MTE2, PIPE_S>(ev_r_done, st);
                notify<PIPE_S, PIPE_MTE2>(ev_r_free, st);
            }
            const uint64_t w_tail = (kw < w_st) ? kw : static_cast<uint64_t>(w_st);
            for (uint64_t d = 0ull; d < w_tail; ++d) {
                const uint32_t st = static_cast<uint32_t>((kw - w_tail + d) % w_st);
                wait<PIPE_MTE3, PIPE_S>(ev_w_done, st);
                notify<PIPE_S, PIPE_MTE3>(ev_w_free, st);
            }
            for (uint32_t s = 0u; s < r_st; ++s) wait<PIPE_S, PIPE_MTE2>(ev_r_free, s);
            for (uint32_t s = 0u; s < w_st; ++s) wait<PIPE_S, PIPE_MTE3>(ev_w_free, s);
            asc_sync_pipe(PIPE_ALL);
            const uint64_t t_end = now_cycle();
            // Encode r_bytes in aux_cycles_a and w_bytes in aux_cycles_b (role=7u marks dual-dir core!)
            write_out_slot(out, t_start, t_end, (kr + kw) * kChunk, kr * kChunk, kw * kChunk, kr + kw, 7u);
            return;
        }

        // Fixed-role AIV (layout == 0, 1, 3, or 4)
        bool active = false, is_writer = false;
        uint32_t slice_id = 0u, dir_total = 0u, total_active = 0u;
        if (layout == 0u) {
            total_active = args.dut_cores + args.dut_aux_cores + args.int_cores + args.iters;
            step0rev_balanced_role(aiv_idx, 64u, args.int_cores, args.iters, active, is_writer, slice_id, dir_total);
            // Offset slice_id past AIC readers/writers so AIC & AIV never share GM slices!
            if (active) {
                if (!is_writer) { slice_id += args.dut_cores; dir_total += args.dut_cores; }
                else            { slice_id += args.dut_aux_cores; dir_total += args.dut_aux_cores; }
            }
        } else if (layout == 3u) {
            // Disjoint physical AICores: AIC takes bal_rank [0, aic_tot), AIV takes [aic_tot, aic_tot + aiv_tot)
            const uint32_t aic_tot = args.dut_cores + args.dut_aux_cores;
            total_active = aic_tot + args.int_cores + args.iters;
            const uint32_t sub_grp = aiv_idx >> 5u;
            const uint32_t in32 = aiv_idx & 31u;
            const uint32_t bal_rank = (sub_grp << 5u) + ((in32 & 15u) << 1u) + (in32 >> 4u);
            if (bal_rank >= aic_tot) {
                const uint32_t er = bal_rank - aic_tot;
                if (er < args.int_cores) {
                    active = true; is_writer = false;
                    slice_id = args.dut_cores + er;
                    dir_total = args.dut_cores + args.int_cores;
                } else if (er < args.int_cores + args.iters) {
                    active = true; is_writer = true;
                    slice_id = args.dut_aux_cores + (er - args.int_cores);
                    dir_total = args.dut_aux_cores + args.iters;
                }
            }
        } else if (layout == 4u) {
            // Scalable N-physical-core 3-engine 2+1 (N = args.dut_cores, even in 2..32)
            const uint32_t N = args.dut_cores;
            const uint32_t sm = args.store_mode;
            const uint32_t sub = aiv_idx >> 5u;
            const uint32_t in32 = aiv_idx & 31u;
            const uint32_t bal_in32 = ((in32 & 15u) << 1u) + (in32 >> 4u);
            if (bal_in32 < N) {
                total_active = 3u * N;
                active = true;
                if (sm == 0u) {        // AIC R + AIV0 R + AIV1 W (2N R + N W)
                    if (sub == 0u) { is_writer = false; slice_id = N + bal_in32; dir_total = 2u * N; }
                    else           { is_writer = true;  slice_id = bal_in32;     dir_total = N; }
                } else if (sm == 1u) { // AIC R + AIV0 W + AIV1 W (N R + 2N W)
                    is_writer = true;
                    slice_id = (sub == 0u) ? bal_in32 : (N + bal_in32);
                    dir_total = 2u * N;
                } else if (sm == 2u) { // AIV0 R + AIV1 R + AIC W (2N R + N W)
                    is_writer = false;
                    slice_id = (sub == 0u) ? bal_in32 : (N + bal_in32);
                    dir_total = 2u * N;
                } else if (sm == 3u) { // AIV0 R + AIV1 W + AIC W (N R + 2N W)
                    if (sub == 0u) { is_writer = false; slice_id = bal_in32;     dir_total = N; }
                    else           { is_writer = true;  slice_id = N + bal_in32; dir_total = 2u * N; }
                }
            }
        } else if (layout == 1u) {
            // 96-core / 64-core per-Block 2+1 (sub0 = aiv_idx 0..31, sub1 = aiv_idx 32..63)
            const uint32_t sm = args.store_mode;
            const uint32_t blk = aiv_idx & 31u;
            const uint32_t sub = aiv_idx >> 5u;
            if (sm == 0u) {        // 96c 2R+1W: AIC R + AIV0 R + AIV1 W (64R + 32W)
                total_active = 96u; active = true;
                if (sub == 0u) { is_writer = false; slice_id = 32u + blk; dir_total = 64u; }
                else           { is_writer = true;  slice_id = blk;       dir_total = 32u; }
            } else if (sm == 1u) { // 96c 1R+2W: AIC R + AIV0 W + AIV1 W (32R + 64W)
                total_active = 96u; active = true; is_writer = true;
                slice_id = (sub == 0u) ? blk : (32u + blk); dir_total = 64u;
            } else if (sm == 2u) { // 96c 2R+1W: AIV0 R + AIV1 R + AIC W (64R + 32W)
                total_active = 96u; active = true; is_writer = false;
                slice_id = (sub == 0u) ? blk : (32u + blk); dir_total = 64u;
            } else if (sm == 3u) { // 96c 1R+2W: AIV0 R + AIV1 W + AIC W (32R + 64W)
                total_active = 96u; active = true;
                if (sub == 0u) { is_writer = false; slice_id = blk;       dir_total = 32u; }
                else           { is_writer = true;  slice_id = 32u + blk; dir_total = 64u; }
            } else if (sm == 4u) { // 96c 3R+0W: AIC R + AIV0 R + AIV1 R (96R pure read!)
                total_active = 96u; active = true; is_writer = false;
                slice_id = 32u + ((sub == 0u) ? blk : (32u + blk)); dir_total = 96u;
            } else if (sm == 5u) { // 96c 0R+3W: AIC W + AIV0 W + AIV1 W (96W pure write!)
                total_active = 96u; active = true; is_writer = true;
                slice_id = 32u + ((sub == 0u) ? blk : (32u + blk)); dir_total = 96u;
            }
        }
        if (!active || total_active == 0u || dir_total == 0u) return;

        // Disjoint 256 MiB GM slice per core (no tiny 2 MiB wraparound!)
        const uint64_t total_buf = 256ull * 1024ull * 1024ull;
        const uint64_t slice_chunks = (total_buf / kChunk) / dir_total;
        const uint64_t base_gm = (is_writer ? args.int_buf_b_gm : args.int_buf_a_gm) +
                                 static_cast<uint64_t>(slice_id) * slice_chunks * kChunk;

        // UB stage safety: for reads, n_st * kChunk <= 192 KiB; for writes, MTE3 only reads ub0 (64 KiB) so up to 4 stages!
        const uint32_t eff_st = is_writer ? n_st : ((n_st * kChunk <= 196608u) ? n_st : (196608u / kChunk));
        if (is_writer) {
            auto* ub0 = reinterpret_cast<__ubuf__ uint8_t*>(0u);
            deep_gemm::copy_gm_to_ub(ub0, reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(args.int_hot_l2_gm)),
                                     1u, kChunk, kChunk, asc_load_l2_cache_mode::NOTALLOC_DROP);
            pipe_fence<PIPE_MTE2, PIPE_MTE3>(5u);
        }

        const uint64_t t_start = dut_sync_start(ctrl, total_active, 0u, 15000ull);
        const uint64_t t_deadline = t_start + 200000ull;  // 200 us steady-state window
        uint64_t k = 0ull;

        if (!is_writer) {
            constexpr PipeEvent<PIPE_MTE2, PIPE_S> ev_done{0u};
            constexpr PipeEvent<PIPE_S, PIPE_MTE2> ev_free{0u};
            for (uint32_t s = 0u; s < eff_st; ++s) notify<PIPE_S, PIPE_MTE2>(ev_free, s);
            while (now_cycle() < t_deadline) {
                const uint32_t st = static_cast<uint32_t>(k % eff_st);
                if (k >= eff_st) {
                    wait<PIPE_MTE2, PIPE_S>(ev_done, st);
                    notify<PIPE_S, PIPE_MTE2>(ev_free, st);
                }
                wait<PIPE_S, PIPE_MTE2>(ev_free, st);
                auto* dst_ub = reinterpret_cast<__ubuf__ uint8_t*>(static_cast<uintptr_t>(st * kChunk));
                auto* src_gm = reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(base_gm + (k % slice_chunks) * kChunk));
                deep_gemm::copy_gm_to_ub(dst_ub, src_gm, 1u, kChunk, kChunk, ld_mode);
                notify<PIPE_MTE2, PIPE_S>(ev_done, st);
                ++k;
            }
            const uint64_t tail = (k < eff_st) ? k : static_cast<uint64_t>(eff_st);
            for (uint64_t d = 0ull; d < tail; ++d) {
                const uint32_t st = static_cast<uint32_t>((k - tail + d) % eff_st);
                wait<PIPE_MTE2, PIPE_S>(ev_done, st);
                notify<PIPE_S, PIPE_MTE2>(ev_free, st);
            }
            for (uint32_t s = 0u; s < eff_st; ++s) wait<PIPE_S, PIPE_MTE2>(ev_free, s);
        } else {
            constexpr PipeEvent<PIPE_MTE3, PIPE_S> ev_done{0u};
            constexpr PipeEvent<PIPE_S, PIPE_MTE3> ev_free{0u};
            auto* ub0 = reinterpret_cast<__ubuf__ uint8_t*>(0u);
            for (uint32_t s = 0u; s < eff_st; ++s) notify<PIPE_S, PIPE_MTE3>(ev_free, s);
            while (now_cycle() < t_deadline) {
                const uint32_t st = static_cast<uint32_t>(k % eff_st);
                if (k >= eff_st) {
                    wait<PIPE_MTE3, PIPE_S>(ev_done, st);
                    notify<PIPE_S, PIPE_MTE3>(ev_free, st);
                }
                wait<PIPE_S, PIPE_MTE3>(ev_free, st);
                auto* dst_gm = reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(base_gm + (k % slice_chunks) * kChunk));
                deep_gemm::copy_ub_to_gm(dst_gm, ub0, 1u, kChunk, kChunk, st_mode);
                notify<PIPE_MTE3, PIPE_S>(ev_done, st);
                ++k;
            }
            const uint64_t tail = (k < eff_st) ? k : static_cast<uint64_t>(eff_st);
            for (uint64_t d = 0ull; d < tail; ++d) {
                const uint32_t st = static_cast<uint32_t>((k - tail + d) % eff_st);
                wait<PIPE_MTE3, PIPE_S>(ev_done, st);
                notify<PIPE_S, PIPE_MTE3>(ev_free, st);
            }
            for (uint32_t s = 0u; s < eff_st; ++s) wait<PIPE_S, PIPE_MTE3>(ev_free, s);
        }
        asc_sync_pipe(PIPE_ALL);
        const uint64_t t_end = now_cycle();
        write_out_slot(out, t_start, t_end, k * kChunk, is_writer ? 1ull : 0ull, 0ull, k, 1u);
        return;
    }

    // -------------------------------------------------------------------------
    // op == 2: Clean 0% / 50% / 100% Pure Cross-Die Contention Control
    //   Fixed 32-AIV producer (16 on DDie0 + 16 on DDie1, S/32 contiguous each, 64 KiB chunk):
    //     NEVER overflows either Die during production for S <= 128 MiB!
    //   delay_us:
    //     bits[3:0]   = 2 (op)
    //     bits[7:4]   = prod_dirty (0=Clean Read L2Last, 1=Dirty Write L2Last)
    //     bits[11:8]  = cross_mode (0=0% local, 1=50% half-swap, 2=100% full-swap)
    //     bits[15:12] = cons_ld_mode (0=L2Last, 1=NOTALLOC_KEEP)
    // -------------------------------------------------------------------------
    if (op == 2u) {
        if (aiv_idx >= 32u) return;
        const bool prod_dirty  = (((args.delay_us >> 4u) & 0xFu) != 0u);
        const uint32_t cmode   = (args.delay_us >> 8u) & 0xFu;
        const uint32_t cons_m  = (args.delay_us >> 12u) & 0xFu;
        constexpr uint32_t kC  = 65536u;
        const uint64_t slice_chunks = (args.sweep_bytes / kC) / 32ull;
        const uint64_t prod_base = args.int_buf_b_gm + static_cast<uint64_t>(aiv_idx) * slice_chunks * kC;

        uint32_t cons_src_id = aiv_idx;
        if (cmode == 1u) {
            if ((aiv_idx & 1u) == 1u) cons_src_id = aiv_idx ^ 16u;  // exact 50% cross-Die
        } else if (cmode == 2u) {
            cons_src_id = aiv_idx ^ 16u;                            // exact 100% cross-Die
        }
        const uint64_t cons_base = args.int_buf_b_gm + static_cast<uint64_t>(cons_src_id) * slice_chunks * kC;

        auto* ub0 = reinterpret_cast<__ubuf__ uint8_t*>(0u);
        auto* ub1 = reinterpret_cast<__ubuf__ uint8_t*>(kC);
        if (prod_dirty) {
            deep_gemm::copy_gm_to_ub(ub0, reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(args.int_hot_l2_gm)),
                                     1u, kC, kC, asc_load_l2_cache_mode::NOTALLOC_DROP);
            deep_gemm::copy_gm_to_ub(ub1, reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(args.int_hot_l2_gm)),
                                     1u, kC, kC, asc_load_l2_cache_mode::NOTALLOC_DROP);
            pipe_fence<PIPE_MTE2, PIPE_MTE3>(5u);
        }

        auto run_read_slice = [&](uint64_t base_addr, asc_load_l2_cache_mode lm) __aicore__ -> uint64_t {
            constexpr PipeEvent<PIPE_MTE2, PIPE_S> ev_done{0u};
            constexpr PipeEvent<PIPE_S, PIPE_MTE2> ev_free{0u};
            notify<PIPE_S, PIPE_MTE2>(ev_free, 0u);
            notify<PIPE_S, PIPE_MTE2>(ev_free, 1u);
            const uint64_t ts = now_cycle();
            for (uint64_t k = 0ull; k < slice_chunks; ++k) {
                const uint32_t st = static_cast<uint32_t>(k & 1u);
                if (k >= 2ull) {
                    wait<PIPE_MTE2, PIPE_S>(ev_done, st);
                    notify<PIPE_S, PIPE_MTE2>(ev_free, st);
                }
                wait<PIPE_S, PIPE_MTE2>(ev_free, st);
                auto* src = reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(base_addr + k * kC));
                deep_gemm::copy_gm_to_ub((st == 0u) ? ub0 : ub1, src, 1u, kC, kC, lm);
                notify<PIPE_MTE2, PIPE_S>(ev_done, st);
            }
            const uint64_t tail = (slice_chunks < 2ull) ? slice_chunks : 2ull;
            for (uint64_t d = 0ull; d < tail; ++d) {
                const uint32_t st = static_cast<uint32_t>((slice_chunks - tail + d) & 1u);
                wait<PIPE_MTE2, PIPE_S>(ev_done, st);
                notify<PIPE_S, PIPE_MTE2>(ev_free, st);
            }
            wait<PIPE_S, PIPE_MTE2>(ev_free, 0u);
            wait<PIPE_S, PIPE_MTE2>(ev_free, 1u);
            asc_sync_pipe(PIPE_ALL);
            return now_cycle() - ts;
        };

        auto run_write_slice = [&](uint64_t base_addr) __aicore__ -> uint64_t {
            constexpr PipeEvent<PIPE_MTE3, PIPE_S> ev_done{0u};
            constexpr PipeEvent<PIPE_S, PIPE_MTE3> ev_free{0u};
            notify<PIPE_S, PIPE_MTE3>(ev_free, 0u);
            notify<PIPE_S, PIPE_MTE3>(ev_free, 1u);
            const uint64_t ts = now_cycle();
            for (uint64_t k = 0ull; k < slice_chunks; ++k) {
                const uint32_t st = static_cast<uint32_t>(k & 1u);
                if (k >= 2ull) {
                    wait<PIPE_MTE3, PIPE_S>(ev_done, st);
                    notify<PIPE_S, PIPE_MTE3>(ev_free, st);
                }
                wait<PIPE_S, PIPE_MTE3>(ev_free, st);
                auto* dst = reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(base_addr + k * kC));
                deep_gemm::copy_ub_to_gm(dst, (st == 0u) ? ub0 : ub1, 1u, kC, kC, asc_store_l2_cache_mode::NORMAL_LAST_VICTIM);
                notify<PIPE_MTE3, PIPE_S>(ev_done, st);
            }
            const uint64_t tail = (slice_chunks < 2ull) ? slice_chunks : 2ull;
            for (uint64_t d = 0ull; d < tail; ++d) {
                const uint32_t st = static_cast<uint32_t>((slice_chunks - tail + d) & 1u);
                wait<PIPE_MTE3, PIPE_S>(ev_done, st);
                notify<PIPE_S, PIPE_MTE3>(ev_free, st);
            }
            wait<PIPE_S, PIPE_MTE3>(ev_free, 0u);
            wait<PIPE_S, PIPE_MTE3>(ev_free, 1u);
            asc_sync_pipe(PIPE_ALL);
            dsb_ddr();
            return now_cycle() - ts;
        };

        // Phase 1: Fixed 32-core producer
        (void)dut_sync_start(ctrl, 32u, 0u, 15000ull);
        const uint64_t p1_dur = prod_dirty
            ? run_write_slice(prod_base)
            : run_read_slice(prod_base, asc_load_l2_cache_mode::NORMAL_LAST_VICTIM);
        if (atomic_add32(&ctrl->producer_done_cnt, 1u) + 1u == 32u) {
            store64(&ctrl->t_consumer_go_cycle, now_cycle() + 4000ull);
            dsb_ddr();
        }
        uint64_t t_go = 0ull;
        while ((t_go = load64(&ctrl->t_consumer_go_cycle)) == 0ull) spin_cycles(32u);
        while (now_cycle() < t_go) {}

        // Phase 2: Permuted 32-core consumer
        const auto cons_lm = (cons_m == 1u) ? asc_load_l2_cache_mode::NOTALLOC_KEEP
                                            : asc_load_l2_cache_mode::NORMAL_LAST_VICTIM;
        const uint64_t ts = now_cycle();
        const uint64_t p2_dur = run_read_slice(cons_base, cons_lm);
        write_out_slot(out, ts, ts + p2_dur, slice_chunks * kC, p1_dur, p2_dur, slice_chunks, 1u);
        return;
    }
}

__aicore__ inline void run_step0rev_aic(const BenchArgs& args, uint32_t aic_idx) {
    using namespace deep_gemm;
    auto* ctrl = reinterpret_cast<__gm__ BenchSyncCtrl*>(static_cast<uintptr_t>(args.sync_ctrl_gm));
    auto* out  = reinterpret_cast<__gm__ WorkerOutSlot*>(static_cast<uintptr_t>(args.aic_out_gm)) + aic_idx;
    const uint32_t op = args.delay_us & 0xFu;

    if (op == 0u) {
        const uint32_t blk = static_cast<uint32_t>(asc_get_block_idx());
        (void)dut_sync_start(ctrl, 96u, 0u, 15000ull);
        const uint64_t ts = now_cycle();
        write_out_slot(out, ts, ts, 0ull, blk, 0u, aic_idx, 3u);
        return;
    }

    if (op != 1u) return;

    const uint32_t layout   = (args.delay_us >> 4u) & 0xFu;
    const uint32_t ck_code  = (args.delay_us >> 8u) & 0xFu;
    const uint32_t n_st     = ((args.delay_us >> 12u) & 0xFu) >= 2u ? ((args.delay_us >> 12u) & 0xFu) : 2u;
    const uint32_t ld_sel   = (args.delay_us >> 24u) & 0xFu;
    // For AIC 1D linear read: support 64 KiB (code 2) or 128 KiB (code 3 -> 4x128K = 512 KiB L1!)
    const uint32_t kRChunk  = (ck_code == 3u) ? 131072u : ((ck_code == 0u) ? 32768u : 65536u);
    const uint32_t kWChunk  = 65536u;  // 128x128 FP32 L0C = 64 KiB
    const auto ld_mode      = (ld_sel == 1u) ? asc_load_l2_cache_mode::NOTALLOC_KEEP
                                             : asc_load_l2_cache_mode::NOTALLOC_DROP;

    bool active = false, is_writer = false;
    uint32_t slice_id = 0u, dir_total = 0u, total_active = 0u;
    if (layout == 0u || layout == 3u) {
        total_active = args.dut_cores + args.dut_aux_cores + args.int_cores + args.iters;
        step0rev_balanced_role(aic_idx, 32u, args.dut_cores, args.dut_aux_cores, active, is_writer, slice_id, dir_total);
        if (active) {
            if (!is_writer) dir_total += args.int_cores;
            else            dir_total += args.iters;
        }
    } else if (layout == 4u) {
        const uint32_t N = args.dut_cores;
        const uint32_t sm = args.store_mode;
        const uint32_t bal_in32 = ((aic_idx & 15u) << 1u) + (aic_idx >> 4u);
        if (bal_in32 < N) {
            total_active = 3u * N;
            active = true;
            if (sm == 0u)      { is_writer = false; slice_id = bal_in32; dir_total = 2u * N; }
            else if (sm == 1u) { is_writer = false; slice_id = bal_in32; dir_total = N; }
            else if (sm == 2u) { is_writer = true;  slice_id = bal_in32; dir_total = N; }
            else if (sm == 3u) { is_writer = true;  slice_id = bal_in32; dir_total = 2u * N; }
        }
    } else if (layout == 1u) {
        const uint32_t sm = args.store_mode;
        if (sm == 0u)      { total_active = 96u; active = true; is_writer = false; slice_id = aic_idx; dir_total = 64u; }
        else if (sm == 1u) { total_active = 96u; active = true; is_writer = false; slice_id = aic_idx; dir_total = 32u; }
        else if (sm == 2u) { total_active = 96u; active = true; is_writer = true;  slice_id = aic_idx; dir_total = 32u; }
        else if (sm == 3u) { total_active = 96u; active = true; is_writer = true;  slice_id = aic_idx; dir_total = 64u; }
        else if (sm == 4u) { total_active = 96u; active = true; is_writer = false; slice_id = aic_idx; dir_total = 96u; }
        else if (sm == 5u) { total_active = 96u; active = true; is_writer = true;  slice_id = aic_idx; dir_total = 96u; }
    }
    if (!active || total_active == 0u || dir_total == 0u) return;

    const uint32_t kChunk = is_writer ? kWChunk : kRChunk;
    const uint64_t total_buf = 256ull * 1024ull * 1024ull;
    const uint64_t slice_chunks = (total_buf / kChunk) / dir_total;
    const uint64_t base_gm = (is_writer ? args.int_buf_b_gm : args.int_buf_a_gm) +
                             static_cast<uint64_t>(slice_id) * slice_chunks * kChunk;
    const uint32_t eff_st = is_writer ? n_st : ((n_st * kRChunk <= 524288u) ? n_st : (524288u / kRChunk));

    if (!is_writer) {
        asc_set_gm2l1_loop_size(1, 1);
        asc_set_gm2l1_loop1_stride(0, 0);
        asc_set_gm2l1_loop2_stride(0, 0);
    }

    const uint64_t t_start = dut_sync_start(ctrl, total_active, 0u, 15000ull);
    const uint64_t t_deadline = t_start + 200000ull;  // 200 us steady-state window
    uint64_t k = 0ull;

    if (!is_writer) {
        constexpr PipeEvent<PIPE_MTE2, PIPE_S> ev_done{0u};
        constexpr PipeEvent<PIPE_S, PIPE_MTE2> ev_free{0u};
        for (uint32_t s = 0u; s < eff_st; ++s) notify<PIPE_S, PIPE_MTE2>(ev_free, s);
        while (now_cycle() < t_deadline) {
            const uint32_t st = static_cast<uint32_t>(k % eff_st);
            if (k >= eff_st) {
                wait<PIPE_MTE2, PIPE_S>(ev_done, st);
                notify<PIPE_S, PIPE_MTE2>(ev_free, st);
            }
            wait<PIPE_S, PIPE_MTE2>(ev_free, st);
            auto* l1_dst = l1_ptr<uint8_t, Major::K>(128u, 512u, static_cast<uintptr_t>(st * kRChunk)).ptr();
            auto* gm_src = reinterpret_cast<__gm__ uint8_t*>(static_cast<uintptr_t>(base_gm + (k % slice_chunks) * kRChunk));
            asc_copy_gm2l1_align(l1_dst, gm_src, 1u, kRChunk, 0, 0, false, ld_mode, kRChunk, kRChunk);
            notify<PIPE_MTE2, PIPE_S>(ev_done, st);
            ++k;
        }
        const uint64_t tail = (k < eff_st) ? k : static_cast<uint64_t>(eff_st);
        for (uint64_t d = 0ull; d < tail; ++d) {
            const uint32_t st = static_cast<uint32_t>((k - tail + d) % eff_st);
            wait<PIPE_MTE2, PIPE_S>(ev_done, st);
            notify<PIPE_S, PIPE_MTE2>(ev_free, st);
        }
        for (uint32_t s = 0u; s < eff_st; ++s) wait<PIPE_S, PIPE_MTE2>(ev_free, s);
    } else {
        constexpr PipeEvent<PIPE_FIX, PIPE_S> ev_done{0u};
        constexpr PipeEvent<PIPE_S, PIPE_FIX> ev_free{0u};
        constexpr l0c_ptr<float> kL0C(128u, 128u, 0u);  // 64 KiB
        for (uint32_t s = 0u; s < eff_st; ++s) notify<PIPE_S, PIPE_FIX>(ev_free, s);
        while (now_cycle() < t_deadline) {
            const uint32_t st = static_cast<uint32_t>(k % eff_st);
            if (k >= eff_st) {
                wait<PIPE_FIX, PIPE_S>(ev_done, st);
                notify<PIPE_S, PIPE_FIX>(ev_free, st);
            }
            wait<PIPE_S, PIPE_FIX>(ev_free, st);
            copy_l0c_to_gm<float, float>(
                reinterpret_cast<__gm__ float*>(static_cast<uintptr_t>(base_gm + (k % slice_chunks) * kWChunk)),
                kL0C, 128u, 128u, 128u,
                asc_store_l2_cache_mode::NOTALLOC_CLEAN,
                asc_quant_mode::NoQuant, false, false,
                asc_unit_flag_mode::DISABLE);
            notify<PIPE_FIX, PIPE_S>(ev_done, st);
            ++k;
        }
        const uint64_t tail = (k < eff_st) ? k : static_cast<uint64_t>(eff_st);
        for (uint64_t d = 0ull; d < tail; ++d) {
            const uint32_t st = static_cast<uint32_t>((k - tail + d) % eff_st);
            wait<PIPE_FIX, PIPE_S>(ev_done, st);
            notify<PIPE_S, PIPE_FIX>(ev_free, st);
        }
        for (uint32_t s = 0u; s < eff_st; ++s) wait<PIPE_S, PIPE_FIX>(ev_free, s);
    }
    asc_sync_pipe(PIPE_ALL);
    const uint64_t t_end = now_cycle();
    write_out_slot(out, t_start, t_end, k * kChunk, is_writer ? 1ull : 0ull, 0ull, k, 3u);
}

}  // namespace a5_mem_bench::dev
#endif
