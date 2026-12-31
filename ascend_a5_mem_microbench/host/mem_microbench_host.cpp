// Copyright (c) 2026, MegaMoE Single-NPU Memory Contention Microbenchmark Suite.
// Single-card Ascend A5 ACL host runner for Step 0 (a/b/c), 1, 2, 3, 4 (a/b/c/d), 5.
// Outputs clean machine-readable CSV rows so run_suite.py can format Markdown summary tables.

#include <acl/acl.h>
#ifndef HAS_ACLRT_CMO
#define HAS_ACLRT_CMO 1
#endif
#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <numeric>
#include <string>
#include <vector>

#include "bench_common.hpp"

using namespace a5_mem_bench;

#define CHECK_ACL(call)                                                                           \
    do {                                                                                          \
        const auto code__ = (call);                                                               \
        if (code__ != ACL_SUCCESS) {                                                              \
            std::fprintf(stderr, "ACL ERROR %s failed: %d\n", #call, static_cast<int>(code__));   \
            const char* recent__ = aclGetRecentErrMsg();                                          \
            if (recent__) std::fprintf(stderr, "%.2000s\n", recent__);                            \
            std::exit(1);                                                                         \
        }                                                                                         \
    } while (0)

namespace {

const char* probe_name(ProbeKind p) {
    switch (p) {
        case ProbeKind::kNone:               return "None";
        case ProbeKind::kProbeA_HbmRead:     return "ProbeA_HBM_R";
        case ProbeKind::kProbeB_HbmWrite:    return "ProbeB_HBM_W";
        case ProbeKind::kProbeC_L2HotRead:   return "ProbeC_L2_R";
        case ProbeKind::kProbeD_L2WriteEvict:return "ProbeD_L2_WEvict";
        case ProbeKind::kProbeN_NicSim:      return "ProbeN_NIC_Sim";
        case ProbeKind::kProbeW_WeightSim:   return "ProbeW_W1Sim";
        default:                             return "Unknown";
    }
}

const char* store_name(StoreMode m) {
    switch (m) {
        case StoreMode::kWriteThroughShare: return "M0_WTShare";
        case StoreMode::kNormalLastVictim:  return "M1_WB_L2Last";
        case StoreMode::kNotAllocClean:     return "M2_DirectHBM";
        case StoreMode::kNormalFirstVictim: return "M3_WB_L2First";
        default:                            return "Unknown";
    }
}

double percentile(std::vector<double> v, double p) {
    if (v.empty()) return 0.0;
    std::sort(v.begin(), v.end());
    const double idx = p * static_cast<double>(v.size() - 1);
    const size_t lo = static_cast<size_t>(idx);
    const size_t hi = (lo + 1 < v.size()) ? (lo + 1) : lo;
    const double frac = idx - static_cast<double>(lo);
    return v[lo] * (1.0 - frac) + v[hi] * frac;
}

struct TrialStats {
    double dut_p50_us = 0.0;
    double dut_p95_us = 0.0;
    double dut_max_us = 0.0;
    double core_skew_us = 0.0;
    double dut_bw_gbps = 0.0;
    double int_bw_gbps = 0.0;
    double aux_a_p50 = 0.0;
    double aux_b_p50 = 0.0;
    uint64_t dut_bytes_total = 0ull;
};

struct BenchContext {
    aclrtStream stream = nullptr;
    aclrtBinHandle binary = nullptr;
    aclrtFuncHandle fn_bench = nullptr;
    aclrtFuncHandle fn_flush = nullptr;

    void* d_args = nullptr;
    void* d_ctrl = nullptr;
    void* d_aiv_out = nullptr;
    void* d_aic_out = nullptr;
    void* d_dut_src = nullptr;   // 16 MiB (topk_idx / inbox blocks / topk_weights)
    void* d_dut_dst = nullptr;   // 16 MiB (x1_pool / CompactChannelSim)
    void* d_dut_aux = nullptr;   // 4 MiB  (sf1_pool / queue scalars / private poll slots)
    void* d_int_a = nullptr;     // 256 MiB (Probe A & HBM Read)
    void* d_int_b = nullptr;     // 256 MiB (Probe B / Probe D / HBM Write)
    void* d_flush = nullptr;     // 256 MiB (Dedicated L2 flush buffer, disjoint from d_int_a/d_int_b!)
    void* d_int_hot = nullptr;   // 32 MiB  (Probe C hot L2 & 32-AIC Pool G 24 MiB W_sh1)
    std::vector<WorkerOutSlot> last_aiv;
    std::vector<WorkerOutSlot> last_aic;

    static constexpr uint64_t kIntBufBytes = 256ull * 1024ull * 1024ull;
    static constexpr uint64_t kFlushBytes = 256ull * 1024ull * 1024ull;
    static constexpr uint64_t kHotL2Bytes = 32ull * 1024ull * 1024ull;

    void init(const char* bin_path, int device_id) {
        CHECK_ACL(aclInit(nullptr));
        CHECK_ACL(aclrtSetDevice(device_id));
        CHECK_ACL(aclrtCreateStream(&stream));
        CHECK_ACL(aclrtBinaryLoadFromFile(bin_path, nullptr, &binary));
        CHECK_ACL(aclrtBinaryGetFunction(binary, "mem_microbench_kernel", &fn_bench));
        CHECK_ACL(aclrtBinaryGetFunction(binary, "l2_flush_kernel", &fn_flush));

        CHECK_ACL(aclrtMalloc(&d_args, sizeof(BenchArgs), ACL_MEM_MALLOC_HUGE_FIRST));
        CHECK_ACL(aclrtMalloc(&d_ctrl, sizeof(BenchSyncCtrl), ACL_MEM_MALLOC_HUGE_FIRST));
        CHECK_ACL(aclrtMalloc(&d_aiv_out, kMaxAIVCores * sizeof(WorkerOutSlot), ACL_MEM_MALLOC_HUGE_FIRST));
        CHECK_ACL(aclrtMalloc(&d_aic_out, kMaxAICores * sizeof(WorkerOutSlot), ACL_MEM_MALLOC_HUGE_FIRST));
        CHECK_ACL(aclrtMalloc(&d_dut_src, 16ull * 1024ull * 1024ull, ACL_MEM_MALLOC_HUGE_FIRST));
        CHECK_ACL(aclrtMalloc(&d_dut_dst, 16ull * 1024ull * 1024ull, ACL_MEM_MALLOC_HUGE_FIRST));
        CHECK_ACL(aclrtMalloc(&d_dut_aux, 4ull * 1024ull * 1024ull, ACL_MEM_MALLOC_HUGE_FIRST));
        CHECK_ACL(aclrtMalloc(&d_int_a, kFlushBytes, ACL_MEM_MALLOC_HUGE_FIRST));
        CHECK_ACL(aclrtMalloc(&d_int_b, kIntBufBytes, ACL_MEM_MALLOC_HUGE_FIRST));
        CHECK_ACL(aclrtMalloc(&d_flush, kFlushBytes, ACL_MEM_MALLOC_HUGE_FIRST));
        CHECK_ACL(aclrtMalloc(&d_int_hot, kHotL2Bytes, ACL_MEM_MALLOC_HUGE_FIRST));

        // Seed topk_idx (valid expert ids 0..383) into d_dut_src
        {
            std::vector<uint64_t> h_topk(4ull * 1024ull * 1024ull / sizeof(uint64_t));
            for (size_t i = 0; i < h_topk.size(); ++i) {
                h_topk[i] = static_cast<uint64_t>((i * 73u + 19u) % 384u);
            }
            CHECK_ACL(aclrtMemcpy(d_dut_src, h_topk.size() * sizeof(uint64_t),
                                  h_topk.data(), h_topk.size() * sizeof(uint64_t),
                                  ACL_MEMCPY_HOST_TO_DEVICE));
        }

        seed_step2_channels();

        // Seed non-zero pattern into d_int_hot (32 MiB)
        {
            std::vector<uint8_t> h_hot(kHotL2Bytes, 0x3cu);
            CHECK_ACL(aclrtMemcpy(d_int_hot, h_hot.size(), h_hot.data(), h_hot.size(),
                                  ACL_MEMCPY_HOST_TO_DEVICE));
        }
    }

    void seed_step2_channels() {
        std::vector<CompactChannelSim> h_ch(32);
        for (uint32_t i = 0; i < 32u; ++i) {
            std::memset(&h_ch[i], 0, sizeof(CompactChannelSim));
            h_ch[i].magic = 0x545843484e4c3031ull;
            h_ch[i].info = 0x100000ull + i * 64ull;
            h_ch[i].qp = i;
            h_ch[i].sq_depth = 512u;
            h_ch[i].cq_depth = 512u;
            h_ch[i].peer_cache = reinterpret_cast<uintptr_t>(d_int_hot) + i * 4096ull;
            h_ch[i].sq_ctx = 0x200000ull + i * 64ull;
            h_ch[i].cq_ctx = 0x300000ull + i * 64ull;
            h_ch[i].sq_buf_addr = 0x400000ull + i * 65536ull;
            h_ch[i].sq_head_addr = reinterpret_cast<uintptr_t>(d_dut_aux) + (i * 3u + 0u) * 64ull;
            h_ch[i].sq_tail_addr = reinterpret_cast<uintptr_t>(d_dut_aux) + (i * 3u + 1u) * 64ull;
            h_ch[i].cq_tail_addr = reinterpret_cast<uintptr_t>(d_dut_aux) + (i * 3u + 2u) * 64ull;
            h_ch[i].local_token_hi = static_cast<uint64_t>(i + 1u) << 32u;
        }
        CHECK_ACL(aclrtMemcpy(d_dut_dst, h_ch.size() * sizeof(CompactChannelSim),
                              h_ch.data(), h_ch.size() * sizeof(CompactChannelSim),
                              ACL_MEMCPY_HOST_TO_DEVICE));

        std::vector<uint32_t> h_q(16u * 6u * 16u, 0u);
        for (uint32_t i = 0; i < 16u * 6u; ++i) h_q[i * 16u] = 42u + i;
        CHECK_ACL(aclrtMemcpy(d_dut_aux, h_q.size() * sizeof(uint32_t),
                              h_q.data(), h_q.size() * sizeof(uint32_t),
                              ACL_MEMCPY_HOST_TO_DEVICE));
    }

    void flush_l2() {
        struct { void* buf; uint64_t bytes; } fargs{d_flush, kFlushBytes};
        CHECK_ACL(aclrtLaunchKernelWithHostArgs(fn_flush, kMaxAICores, stream, nullptr,
                                                &fargs, sizeof(fargs), nullptr, 0));
        CHECK_ACL(aclrtSynchronizeStream(stream));
    }

    BenchArgs make_base_args(BenchCaseId cid) const {
        BenchArgs a{};
        a.case_id = static_cast<uint32_t>(cid);
        a.sync_ctrl_gm = reinterpret_cast<uintptr_t>(d_ctrl);
        a.aiv_out_gm = reinterpret_cast<uintptr_t>(d_aiv_out);
        a.aic_out_gm = reinterpret_cast<uintptr_t>(d_aic_out);
        a.dut_src_gm = reinterpret_cast<uintptr_t>(d_dut_src);
        a.dut_dst_gm = reinterpret_cast<uintptr_t>(d_dut_dst);
        a.dut_aux_gm = reinterpret_cast<uintptr_t>(d_dut_aux);
        a.int_buf_a_gm = reinterpret_cast<uintptr_t>(d_int_a);
        a.int_buf_b_gm = reinterpret_cast<uintptr_t>(d_int_b);
        a.int_hot_l2_gm = reinterpret_cast<uintptr_t>(d_int_hot);
        a.int_buf_bytes = kIntBufBytes;
        return a;
    }

    TrialStats run_trials(const BenchArgs& base_args, int warmup, int trials, bool dut_is_aic = false) {
        std::vector<WorkerOutSlot> h_aiv(kMaxAIVCores);
        std::vector<WorkerOutSlot> h_aic(kMaxAICores);
        BenchSyncCtrl zero_ctrl{};

        std::vector<double> wall_us;
        std::vector<double> skew_us;
        std::vector<double> bw_gbps;
        std::vector<double> bytes_vec;
        std::vector<double> int_gbps;
        std::vector<double> aux_a_vec;
        std::vector<double> aux_b_vec;

        const auto cid = static_cast<BenchCaseId>(base_args.case_id);
        const int total_runs = warmup + trials;
        for (int r = 0; r < total_runs; ++r) {
            if (base_args.cold_l2 != 0u) {
                flush_l2();
            }
            CHECK_ACL(aclrtMemcpy(d_ctrl, sizeof(BenchSyncCtrl), &zero_ctrl, sizeof(BenchSyncCtrl),
                                  ACL_MEMCPY_HOST_TO_DEVICE));
            CHECK_ACL(aclrtMemset(d_aiv_out, kMaxAIVCores * sizeof(WorkerOutSlot), 0,
                                  kMaxAIVCores * sizeof(WorkerOutSlot)));
            CHECK_ACL(aclrtMemset(d_aic_out, kMaxAICores * sizeof(WorkerOutSlot), 0,
                                  kMaxAICores * sizeof(WorkerOutSlot)));
            CHECK_ACL(aclrtMemcpy(d_args, sizeof(BenchArgs), &base_args, sizeof(BenchArgs),
                                  ACL_MEMCPY_HOST_TO_DEVICE));

            struct { void* p; } kargs{d_args};
            CHECK_ACL(aclrtLaunchKernelWithHostArgs(fn_bench, kMaxAICores, stream, nullptr,
                                                    &kargs, sizeof(kargs), nullptr, 0));
            CHECK_ACL(aclrtSynchronizeStream(stream));

            if (r < warmup) continue;

            CHECK_ACL(aclrtMemcpy(h_aiv.data(), kMaxAIVCores * sizeof(WorkerOutSlot), d_aiv_out,
                                  kMaxAIVCores * sizeof(WorkerOutSlot), ACL_MEMCPY_DEVICE_TO_HOST));
            CHECK_ACL(aclrtMemcpy(h_aic.data(), kMaxAICores * sizeof(WorkerOutSlot), d_aic_out,
                                  kMaxAICores * sizeof(WorkerOutSlot), ACL_MEMCPY_DEVICE_TO_HOST));
            last_aiv = h_aiv;
            last_aic = h_aic;

            uint64_t min_start = ~0ull, max_end = 0ull;
            uint64_t min_dur = ~0ull, max_dur = 0ull;
            uint64_t sum_dur = 0ull, dut_cnt = 0ull;
            uint64_t sum_bytes = 0ull;
            uint64_t max_aux_a = 0ull, max_aux_b = 0ull;
            uint64_t sum_aux_b = 0ull;
            uint64_t r_bytes = 0ull, w_bytes = 0ull;

            const bool is_step0r = (cid == BenchCaseId::kStep0c_L2CapReadback && base_args.sub_mode == 16u);
            if (is_step0r) {
                auto accum_slot = [&](const WorkerOutSlot& s, uint32_t expect_role) {
                    if (s.role != expect_role) return;
                    if (s.t_start > 0ull && s.t_start < min_start) min_start = s.t_start;
                    if (s.t_end > max_end) max_end = s.t_end;
                    if (s.dur_cycles < min_dur) min_dur = s.dur_cycles;
                    if (s.dur_cycles > max_dur) max_dur = s.dur_cycles;
                    sum_dur += s.dur_cycles;
                    ++dut_cnt;
                    sum_bytes += s.bytes_moved;
                    if (s.aux_cycles_a == 0ull) r_bytes += s.bytes_moved;
                    else w_bytes += s.bytes_moved;
                };
                for (const auto& s : h_aiv) accum_slot(s, 1u);
                for (const auto& s : h_aic) accum_slot(s, 3u);
            } else {
                const auto& dut_vec = dut_is_aic ? h_aic : h_aiv;
                const uint32_t want_role =
                    (cid == BenchCaseId::kStep0a_ProbeCalib) ? 2u : (dut_is_aic ? 3u : 1u);

                for (const auto& s : dut_vec) {
                    if (s.role != want_role) continue;
                    if (s.t_start > 0ull && s.t_start < min_start) min_start = s.t_start;
                    if (s.t_end > max_end) max_end = s.t_end;
                    if (s.dur_cycles < min_dur) min_dur = s.dur_cycles;
                    if (s.dur_cycles > max_dur) max_dur = s.dur_cycles;
                    sum_dur += s.dur_cycles;
                    ++dut_cnt;
                    sum_bytes += s.bytes_moved;
                    if (s.aux_cycles_a == 0ull) r_bytes += s.bytes_moved;
                    else w_bytes += s.bytes_moved;
                    if (s.aux_cycles_a > max_aux_a) max_aux_a = s.aux_cycles_a;
                    if (s.aux_cycles_b > max_aux_b) max_aux_b = s.aux_cycles_b;
                    sum_aux_b += s.aux_cycles_b;
                }
            }

            if (cid == BenchCaseId::kStep4c_X1HandoffGmm || cid == BenchCaseId::kStep0c_L2CapReadback) {
                uint64_t prod_max = 0ull;
                for (const auto& s : h_aiv) {
                    if (s.role == 1u && s.dur_cycles > prod_max) prod_max = s.dur_cycles;
                }
                if (max_aux_a == 0ull) max_aux_a = prod_max;
            }

            const double w_us = (max_end > min_start)
                ? static_cast<double>(max_end - min_start) / kCyclesPerUs
                : static_cast<double>(max_dur) / kCyclesPerUs;
            wall_us.push_back(w_us);
            skew_us.push_back((max_dur >= min_dur && min_dur != ~0ull)
                                  ? static_cast<double>(max_dur - min_dur) / kCyclesPerUs
                                  : 0.0);
            bytes_vec.push_back(static_cast<double>(sum_bytes));
            bw_gbps.push_back((w_us > 0.0)
                                  ? (static_cast<double>(sum_bytes) / 1e9) / (w_us / 1e6)
                                  : 0.0);

            // Aggregate interferer BW (both AIV role=2 and AIC role=5) + Poller QPS (role=4)
            double aiv_int_gbps = 0.0;
            double aic_int_gbps = 0.0;
            double poller_mqps = 0.0;
            if (cid != BenchCaseId::kStep0a_ProbeCalib) {
                for (const auto& s : h_aiv) {
                    if (s.role == 2u && s.dur_cycles > 0ull) {
                        const double dur_s = static_cast<double>(s.dur_cycles) / 1e9;
                        aiv_int_gbps += (static_cast<double>(s.bytes_moved) / 1e9) / dur_s;
                    } else if (s.role == 4u && s.dur_cycles > 0ull) {
                        const double dur_us = static_cast<double>(s.dur_cycles) / kCyclesPerUs;
                        poller_mqps += static_cast<double>(s.aux_cycles_a) / dur_us;  // loads / us = M req/s
                    }
                }
                for (const auto& s : h_aic) {
                    if (s.role == 5u && s.dur_cycles > 0ull) {
                        const double dur_s = static_cast<double>(s.dur_cycles) / 1e9;
                        aic_int_gbps += (static_cast<double>(s.bytes_moved) / 1e9) / dur_s;
                    }
                }
            }
            int_gbps.push_back(aiv_int_gbps + aic_int_gbps);

            // Populate AuxA / AuxB per step semantics
            if (cid == BenchCaseId::kStep3a_HelperPoll || cid == BenchCaseId::kStep3b_OwnerProbe) {
                aux_a_vec.push_back(poller_mqps);  // Aggregate Poller M req/s (or M probes/s for 3b)
                aux_b_vec.push_back(w_us / static_cast<double>((base_args.iters >= 1u) ? base_args.iters : 4u));
            } else if (cid == BenchCaseId::kStep4d_X1Composite) {
                aux_a_vec.push_back(aic_int_gbps);  // Live 32-AIC Pool G L2 read GB/s
                aux_b_vec.push_back(poller_mqps);   // Live 10-core Poller M req/s
            } else if (cid == BenchCaseId::kStep5b_AtomicScale) {
                const double total_ops = static_cast<double>(base_args.dut_cores) *
                                         static_cast<double>((base_args.iters >= 1u) ? base_args.iters : 64u);
                aux_a_vec.push_back((total_ops > 0.0) ? (w_us * 1000.0 / total_ops) : 0.0);  // ns / global atomic op
                aux_b_vec.push_back(static_cast<double>(sum_aux_b) / std::max(1.0, total_ops));  // avg CAS retries/op
            } else if (cid == BenchCaseId::kStep0b_L2CapSweep && base_args.sub_mode == 2u) {
                const double avg_us = (dut_cnt > 0ull) ? (static_cast<double>(sum_dur) / static_cast<double>(dut_cnt) / kCyclesPerUs) : 0.0;
                const double avg_bw = (avg_us > 0.0) ? (static_cast<double>(sum_bytes) / 1e9) / (avg_us / 1e6) : 0.0;
                aux_a_vec.push_back(avg_us);   // Per-core average duration (us)
                aux_b_vec.push_back(avg_bw);   // Aggregate BW using average core duration (GB/s)
            } else if (cid == BenchCaseId::kStep0c_L2CapReadback && base_args.sub_mode == 16u) {
                const double r_bw = (w_us > 0.0) ? (static_cast<double>(r_bytes) / 1e9) / (w_us / 1e6) : 0.0;
                const double w_bw = (w_us > 0.0) ? (static_cast<double>(w_bytes) / 1e9) / (w_us / 1e6) : 0.0;
                aux_a_vec.push_back(r_bw);     // Steady-state Read BW (GB/s)
                aux_b_vec.push_back(w_bw);     // Steady-state Write BW (GB/s)
            } else if (cid == BenchCaseId::kStep0b_L2CapSweep && base_args.sub_mode == 3u) {
                const double r_bw = (w_us > 0.0) ? (static_cast<double>(r_bytes) / 1e9) / (w_us / 1e6) : 0.0;
                const double w_bw = (w_us > 0.0) ? (static_cast<double>(w_bytes) / 1e9) / (w_us / 1e6) : 0.0;
                aux_a_vec.push_back(r_bw);     // Read-side wall-clock BW (GB/s)
                aux_b_vec.push_back(w_bw);     // Write-side wall-clock BW (GB/s)
            } else if (cid == BenchCaseId::kStep0b_L2CapSweep && base_args.sub_mode == 4u) {
                uint64_t p2_max = max_aux_a;
                for (const auto& s : h_aiv) {
                    if (s.role == 6u && s.aux_cycles_a > p2_max) p2_max = s.aux_cycles_a;
                }
                const double p2_us = static_cast<double>(p2_max) / kCyclesPerUs;
                const double p2_bw = (p2_us > 0.0) ? (static_cast<double>(base_args.sweep_bytes) / 1e9) / (p2_us / 1e6) : 0.0;
                aux_a_vec.push_back(p2_bw);    // Phase 2 cross-die read B BW (GB/s)
                aux_b_vec.push_back(p2_us);    // Phase 2 cross-die read B p50 (us)
            } else {
                aux_a_vec.push_back(static_cast<double>(max_aux_a) / kCyclesPerUs);
                aux_b_vec.push_back(static_cast<double>(max_aux_b) / kCyclesPerUs);
            }
        }

        TrialStats ts{};
        ts.dut_p50_us = percentile(wall_us, 0.50);
        ts.dut_p95_us = percentile(wall_us, 0.95);
        ts.dut_max_us = percentile(wall_us, 1.00);
        ts.core_skew_us = percentile(skew_us, 0.50);
        ts.int_bw_gbps = percentile(int_gbps, 0.50);
        ts.aux_a_p50 = percentile(aux_a_vec, 0.50);
        ts.aux_b_p50 = percentile(aux_b_vec, 0.50);
        ts.dut_bytes_total = static_cast<uint64_t>(std::llround(percentile(bytes_vec, 0.50)));
        ts.dut_bw_gbps = percentile(bw_gbps, 0.50);
        return ts;
    }

    void destroy() {
        aclrtFree(d_args);
        aclrtFree(d_ctrl);
        aclrtFree(d_aiv_out);
        aclrtFree(d_aic_out);
        aclrtFree(d_dut_src);
        aclrtFree(d_dut_dst);
        aclrtFree(d_dut_aux);
        aclrtFree(d_int_a);
        aclrtFree(d_int_b);
        aclrtFree(d_flush);
        aclrtFree(d_int_hot);
        aclrtBinaryUnLoad(binary);
        aclrtDestroyStream(stream);
        aclFinalize();
    }
};

void print_csv_header() {
    std::printf(
        "step,case_name,dut_cores,dut_mode,cold_l2,int_probe,int_cores,int_bw_gbps,"
        "dut_bytes_total,dut_p50_us,dut_p95_us,dut_max_us,core_skew_us,dut_bw_gbps,"
        "aux_a_us,aux_b_us,delta_vs_base_us,slowdown_pct\n");
}

void print_csv_row(
    const char* step, const std::string& case_name, uint32_t dut_cores, const std::string& dut_mode,
    uint32_t cold_l2, ProbeKind int_probe, uint32_t int_cores, const TrialStats& ts, double base_p50_us
) {
    const double delta = (base_p50_us > 0.0) ? (ts.dut_p50_us - base_p50_us) : 0.0;
    const double slow_pct = (base_p50_us > 0.0) ? (delta / base_p50_us * 100.0) : 0.0;
    std::printf(
        "%s,%s,%u,%s,%u,%s,%u,%.1f,%llu,%.2f,%.2f,%.2f,%.2f,%.1f,%.2f,%.2f,%+.2f,%+.1f\n",
        step, case_name.c_str(), dut_cores, dut_mode.c_str(), cold_l2,
        probe_name(int_probe), int_cores, ts.int_bw_gbps,
        static_cast<unsigned long long>(ts.dut_bytes_total),
        ts.dut_p50_us, ts.dut_p95_us, ts.dut_max_us, ts.core_skew_us, ts.dut_bw_gbps,
        ts.aux_a_p50, ts.aux_b_p50, delta, slow_pct);
    std::fflush(stdout);
}

void run_step0c(BenchContext& ctx, int trials) {
    // 1) Pure HBM floor (contiguous 32-AIC NOTALLOC_DROP read)
    for (uint32_t mib : {16u, 64u}) {
        BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
        a.dut_cores = 32u;
        a.sub_mode = 1u;
        a.l2_read_mode = 2u;  // NOTALLOC_DROP (pure HBM read floor)
        a.sweep_bytes = static_cast<uint64_t>(mib) * 1024ull * 1024ull;
        a.cold_l2 = 1u;
        const auto ts = ctx.run_trials(a, 1, trials, true);
        print_csv_row("Step0c", "hbm_clean_floor_" + std::to_string(mib) + "MiB", 32u,
                      "32AIC_DirectHBM", 1u, ProbeKind::kNone, 0u, ts, 0.0);
    }

    // 2) Clean-Read-Only Total L2 Capacity (ZERO dirty lines!):
    //    Pass 1: 32 AIC cold-read S MiB into L2 (NORMAL_LAST_VICTIM) -> Pass 2: 32 AIC timed readback!
    //    Distinguishes "total physical L2 == 64 MiB" vs "total L2 == 128 MiB with 64 MiB dirty watermark"!
    const uint32_t clean_mibs[] = {16u, 32u, 48u, 64u, 72u, 80u, 88u, 96u, 104u, 112u, 120u, 128u};
    for (uint32_t mib : clean_mibs) {
        BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
        a.dut_cores = 32u;
        a.sub_mode = 1u;  // clean-read Pass 1 -> Pass 2 (ZERO dirty lines)
        a.l2_read_mode = 0u;  // NORMAL_LAST_VICTIM
        a.sweep_bytes = static_cast<uint64_t>(mib) * 1024ull * 1024ull;
        a.cold_l2 = 1u;
        const auto ts = ctx.run_trials(a, 1, trials, true);
        print_csv_row("Step0c", "clean_read_" + std::to_string(mib) + "MiB", 32u,
                      "32AIC_CleanR->32AIC_R", 1u, ProbeKind::kNone, 0u, ts, 0.0);
    }

    // 3) Dirty-Write Readback reference (16 AIV0 & 32 AIV0 write -> 32 AIC readback)
    const uint32_t dirty_mibs[] = {32u, 64u, 72u, 80u, 96u, 128u};
    for (uint32_t nw : {16u, 32u}) {
        const std::string tag = std::to_string(nw) + "AIV_Sub0->32AIC_R";
        for (uint32_t mib : dirty_mibs) {
            BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
            a.dut_cores = 32u;
            a.dut_aux_cores = nw;
            a.sub_mode = 0u;
            a.placement_mode = static_cast<uint32_t>(PlacementMode::kSpreadSub0);
            a.store_mode = static_cast<uint32_t>(StoreMode::kNormalLastVictim);
            a.l2_read_mode = 0u;
            a.sweep_bytes = static_cast<uint64_t>(mib) * 1024ull * 1024ull;
            a.cold_l2 = 1u;
            const auto ts = ctx.run_trials(a, 1, trials, true);
            print_csv_row("Step0c", "dirty_w" + std::to_string(nw) + "_" + std::to_string(mib) + "MiB",
                          32u, tag, 1u, ProbeKind::kNone, 0u, ts, 0.0);
        }
    }
}

void run_step0(BenchContext& ctx, int trials) {
    const ProbeKind probes[] = {
        ProbeKind::kProbeA_HbmRead, ProbeKind::kProbeB_HbmWrite,
        ProbeKind::kProbeC_L2HotRead, ProbeKind::kProbeD_L2WriteEvict,
        ProbeKind::kProbeN_NicSim
    };
    const uint32_t core_counts[] = {2u, 4u, 8u, 16u, 24u, 32u};
    for (uint32_t pm : {static_cast<uint32_t>(PlacementMode::kPacked),
                        static_cast<uint32_t>(PlacementMode::kSpreadSub0)}) {
        const std::string mode_tag = (pm == 0u) ? "64K_2stage" : "64K_SpreadSub0";
        for (auto p : probes) {
            for (uint32_t nc : core_counts) {
                BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0a_ProbeCalib);
                a.placement_mode = pm;
                a.int_probe = static_cast<uint32_t>(p);
                a.int_cores = nc;
                a.iters = 64u;
                a.cold_l2 = (p == ProbeKind::kProbeD_L2WriteEvict) ? 1u : 0u;
                const auto ts = ctx.run_trials(a, 2, trials, false);
                print_csv_row("Step0a", std::string("calib_") + probe_name(p), nc, mode_tag,
                              a.cold_l2, p, nc, ts, 0.0);
            }
        }
    }

    const uint32_t mibs[] = {16u, 24u, 32u, 40u, 48u, 56u, 64u, 80u};
    for (uint32_t pm : {static_cast<uint32_t>(PlacementMode::kPacked),
                        static_cast<uint32_t>(PlacementMode::kSpreadSub0)}) {
        const std::string mode_tag = (pm == 0u) ? "M3_WB_L2First" : "M3_WB_Sub0_16Blk";
        for (uint32_t mib : mibs) {
            BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0b_L2CapSweep);
            a.placement_mode = pm;
            a.dut_cores = 16u;
            a.store_mode = static_cast<uint32_t>(StoreMode::kNormalFirstVictim);
            a.sweep_bytes = static_cast<uint64_t>(mib) * 1024ull * 1024ull;
            a.cold_l2 = 1u;
            const auto ts = ctx.run_trials(a, 1, trials, false);
            print_csv_row("Step0b", "l2_cap_" + std::to_string(mib) + "MiB", 16u, mode_tag,
                          1u, ProbeKind::kNone, 0u, ts, 0.0);
        }
    }

    run_step0c(ctx, trials);
}

void run_step0w(BenchContext& ctx, int trials) {
    // Pure cold write capacity sweep (32 AIV0 & 16 AIV0, SpreadSub0, cold_l2=1) with FIXED StoreMode enum:
    // Compares ALL 4 store modes: L2Last, L2First, WT_SHARE, NotAllocClean (both interleaved & contiguous!)
    // sub_mode=1 -> p50 / dut_bw_gbps = MTE3->L2/GM without dsb_ddr();
    //               AuxA = total time WITH dsb_ddr(); AuxB = dsb_ddr() drain delta!
    const uint32_t fine_mibs[]   = {16u, 32u, 48u, 64u, 80u, 96u, 112u, 128u, 192u, 256u};
    const uint32_t contig_mibs[] = {32u, 64u, 96u, 128u, 192u, 256u};
    const uint32_t w16_mibs[]    = {32u, 48u, 64u, 80u, 96u, 128u};

    struct WModeSpec { StoreMode mode; const char* key; const char* tag; };
    const WModeSpec all4[] = {
        {StoreMode::kNormalLastVictim,  "l2last",  "L2Last"},
        {StoreMode::kNormalFirstVictim, "l2first", "L2First"},
        {StoreMode::kWriteThroughShare, "wtshare", "WTShare"},
        {StoreMode::kNotAllocClean,     "notalloc","NotAlloc"},
    };

    // 1) Original interleaved 32-AIV cold write across 16..256 MiB for all 4 store modes
    for (const auto& wm : all4) {
        for (uint32_t mib : fine_mibs) {
            BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0b_L2CapSweep);
            a.placement_mode = static_cast<uint32_t>(PlacementMode::kSpreadSub0);
            a.dut_cores = 32u;
            a.sub_mode = 1u;
            a.same_addr = 0u;  // interleaved (exact Step0w replay)
            a.store_mode = static_cast<uint32_t>(wm.mode);
            a.sweep_bytes = static_cast<uint64_t>(mib) * 1024ull * 1024ull;
            a.cold_l2 = 1u;
            const auto ts = ctx.run_trials(a, 1, trials, false);
            print_csv_row("Step0w_Intlv", "w32_intlv_" + std::string(wm.key) + "_" + std::to_string(mib) + "MiB",
                          32u, std::string("32AIV_Intlv_") + wm.tag, 1u, ProbeKind::kNone, 0u, ts, 0.0);
        }
    }

    // 2) Contiguous per-core 32-AIV cold write (zero cross-Die overlap: each Die writes S/2!)
    for (const auto& wm : all4) {
        for (uint32_t mib : contig_mibs) {
            BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0b_L2CapSweep);
            a.placement_mode = static_cast<uint32_t>(PlacementMode::kSpreadSub0);
            a.dut_cores = 32u;
            a.sub_mode = 1u;
            a.same_addr = 1u;  // contiguous per-core slice
            a.store_mode = static_cast<uint32_t>(wm.mode);
            a.sweep_bytes = static_cast<uint64_t>(mib) * 1024ull * 1024ull;
            a.cold_l2 = 1u;
            const auto ts = ctx.run_trials(a, 1, trials, false);
            print_csv_row("Step0w_Contig", "w32_contig_" + std::string(wm.key) + "_" + std::to_string(mib) + "MiB",
                          32u, std::string("32AIV_Contig_") + wm.tag, 1u, ProbeKind::kNone, 0u, ts, 0.0);
        }
    }

    // 3) Single-Die 16-AIV contiguous cold write (L2Last vs L2First vs WTShare vs NotAlloc)
    for (const auto& wm : all4) {
        for (uint32_t mib : w16_mibs) {
            BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0b_L2CapSweep);
            a.placement_mode = static_cast<uint32_t>(PlacementMode::kSpreadSub0);
            a.dut_cores = 16u;
            a.sub_mode = 1u;
            a.same_addr = 1u;
            a.store_mode = static_cast<uint32_t>(wm.mode);
            a.sweep_bytes = static_cast<uint64_t>(mib) * 1024ull * 1024ull;
            a.cold_l2 = 1u;
            const auto ts = ctx.run_trials(a, 1, trials, false);
            print_csv_row("Step0w_D0", "w16_d0_" + std::string(wm.key) + "_" + std::to_string(mib) + "MiB",
                          16u, std::string("16AIV_D0_") + wm.tag, 1u, ProbeKind::kNone, 0u, ts, 0.0);
        }
    }
}

void run_step0x(BenchContext& ctx, int trials) {
    // Extended 96..256 MiB sweep: verify whether 128 MiB is a second cliff or smooth decay to HBM floor.
    {
        BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
        a.dut_cores = 32u;
        a.sub_mode = 1u;
        a.l2_read_mode = 2u;  // NOTALLOC_DROP (pure HBM read floor)
        a.sweep_bytes = 256ull * 1024ull * 1024ull;
        a.cold_l2 = 1u;
        const auto ts = ctx.run_trials(a, 1, trials, true);
        print_csv_row("Step0x", "hbm_clean_floor_256MiB", 32u,
                      "32AIC_DirectHBM", 1u, ProbeKind::kNone, 0u, ts, 0.0);
    }

    const uint32_t clean_mibs[] = {96u, 104u, 112u, 120u, 128u, 136u, 144u, 160u, 192u, 224u, 256u};
    for (uint32_t mib : clean_mibs) {
        BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
        a.dut_cores = 32u;
        a.sub_mode = 1u;
        a.l2_read_mode = 0u;
        a.sweep_bytes = static_cast<uint64_t>(mib) * 1024ull * 1024ull;
        a.cold_l2 = 1u;
        const auto ts = ctx.run_trials(a, 1, trials, true);
        print_csv_row("Step0x", "clean_read_" + std::to_string(mib) + "MiB", 32u,
                      "32AIC_CleanR->32AIC_R", 1u, ProbeKind::kNone, 0u, ts, 0.0);
    }

    const uint32_t dirty_mibs[] = {96u, 128u, 160u, 192u, 256u};
    for (uint32_t mib : dirty_mibs) {
        BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
        a.dut_cores = 32u;
        a.dut_aux_cores = 32u;
        a.sub_mode = 0u;
        a.placement_mode = static_cast<uint32_t>(PlacementMode::kSpreadSub0);
        a.store_mode = static_cast<uint32_t>(StoreMode::kNormalLastVictim);
        a.l2_read_mode = 0u;
        a.sweep_bytes = static_cast<uint64_t>(mib) * 1024ull * 1024ull;
        a.cold_l2 = 1u;
        const auto ts = ctx.run_trials(a, 1, trials, true);
        print_csv_row("Step0x", "dirty_w32_" + std::to_string(mib) + "MiB", 32u,
                      "32AIV_Sub0->32AIC_R", 1u, ProbeKind::kNone, 0u, ts, 0.0);
    }

    const uint32_t wlast_mibs[] = {96u, 128u, 136u, 144u, 160u, 192u, 224u, 256u};
    for (uint32_t mib : wlast_mibs) {
        BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0b_L2CapSweep);
        a.placement_mode = static_cast<uint32_t>(PlacementMode::kSpreadSub0);
        a.dut_cores = 32u;
        a.sub_mode = 1u;
        a.store_mode = static_cast<uint32_t>(StoreMode::kNormalLastVictim);
        a.sweep_bytes = static_cast<uint64_t>(mib) * 1024ull * 1024ull;
        a.cold_l2 = 1u;
        const auto ts = ctx.run_trials(a, 1, trials, false);
        print_csv_row("Step0x", "pure_w32_l2last_" + std::to_string(mib) + "MiB", 32u,
                      "32AIV_Sub0_L2Last", 1u, ProbeKind::kNone, 0u, ts, 0.0);
    }

    const uint32_t wfirst_mibs[] = {96u, 128u, 160u, 192u, 256u};
    for (uint32_t mib : wfirst_mibs) {
        BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0b_L2CapSweep);
        a.placement_mode = static_cast<uint32_t>(PlacementMode::kSpreadSub0);
        a.dut_cores = 32u;
        a.sub_mode = 1u;
        a.store_mode = static_cast<uint32_t>(StoreMode::kNormalFirstVictim);
        a.sweep_bytes = static_cast<uint64_t>(mib) * 1024ull * 1024ull;
        a.cold_l2 = 1u;
        const auto ts = ctx.run_trials(a, 1, trials, false);
        print_csv_row("Step0x", "pure_w32_l2first_" + std::to_string(mib) + "MiB", 32u,
                      "32AIV_Sub0_L2First", 1u, ProbeKind::kNone, 0u, ts, 0.0);
    }

    for (uint32_t mib : {128u, 256u}) {
        BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0b_L2CapSweep);
        a.placement_mode = static_cast<uint32_t>(PlacementMode::kSpreadSub0);
        a.dut_cores = 32u;
        a.sub_mode = 1u;
        a.store_mode = static_cast<uint32_t>(StoreMode::kNotAllocClean);
        a.sweep_bytes = static_cast<uint64_t>(mib) * 1024ull * 1024ull;
        a.cold_l2 = 1u;
        const auto ts = ctx.run_trials(a, 1, trials, false);
        print_csv_row("Step0x", "pure_w32_hbm_" + std::to_string(mib) + "MiB", 32u,
                      "32AIV_Sub0_NotAlloc", 1u, ProbeKind::kNone, 0u, ts, 0.0);
    }
}

void run_step0p(BenchContext& ctx, int trials) {
    // Part 1: Per-Core 32-AIC profile (Contiguous vs Interleaved) at 96 / 104 / 128 / 136 MiB
    const uint32_t prof_mibs[] = {96u, 104u, 128u, 136u};
    for (uint32_t sm : {1u, 2u}) {
        const std::string tag = (sm == 1u) ? "Contig_32AIC" : "Interleave_32AIC";
        for (uint32_t mib : prof_mibs) {
            BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
            a.dut_cores = 32u;
            a.sub_mode = sm;
            a.l2_read_mode = 0u;
            a.sweep_bytes = static_cast<uint64_t>(mib) * 1024ull * 1024ull;
            a.cold_l2 = 1u;
            const auto ts = ctx.run_trials(a, 1, trials, true);

            double h0_sum = 0.0, h1_sum = 0.0;
            for (uint32_t c = 0u; c < 16u; ++c) h0_sum += static_cast<double>(ctx.last_aic[c].dur_cycles) / kCyclesPerUs;
            for (uint32_t c = 16u; c < 32u; ++c) h1_sum += static_cast<double>(ctx.last_aic[c].dur_cycles) / kCyclesPerUs;
            TrialStats ts_out = ts;
            ts_out.aux_a_p50 = h0_sum / 16.0;
            ts_out.aux_b_p50 = h1_sum / 16.0;
            print_csv_row("Step0p_Slice",
                          std::string(sm == 1u ? "contig_" : "interl_") + std::to_string(mib) + "MiB",
                          32u, tag, 1u, ProbeKind::kNone, 0u, ts_out, 0.0);

            if (sm == 1u && (mib == 104u || mib == 136u)) {
                for (uint32_t c = 0u; c < 32u; ++c) {
                    TrialStats cs{};
                    cs.dut_bytes_total = ctx.last_aic[c].bytes_moved;
                    cs.dut_p50_us = static_cast<double>(ctx.last_aic[c].dur_cycles) / kCyclesPerUs;
                    cs.dut_p95_us = cs.dut_p50_us;
                    cs.dut_max_us = cs.dut_p50_us;
                    cs.dut_bw_gbps = (cs.dut_p50_us > 0.0)
                        ? (static_cast<double>(cs.dut_bytes_total) / 1e9) / (cs.dut_p50_us / 1e6) : 0.0;
                    cs.aux_a_p50 = static_cast<double>(ctx.last_aic[c].aux_cycles_a) / kCyclesPerUs;
                    cs.aux_b_p50 = static_cast<double>(c);
                    print_csv_row("Step0p_Core",
                                  "c" + std::to_string(c) + "_contig_" + std::to_string(mib) + "MiB",
                                  1u, "AIC_PerCore", 1u, ProbeKind::kNone, 0u, cs, 0.0);
                }
            }
        }
    }

    // Part 2: Single-core dependent pointer-chasing (64 B random Sattolo cycle)
    constexpr uint64_t kMaxBytes = 256ull * 1024ull * 1024ull;
    std::vector<uint32_t> h_buf(kMaxBytes / sizeof(uint32_t), 0u);
    std::vector<uint32_t> perm;

    auto seed_chase = [&](uint32_t mib) {
        const uint32_t n_lines = static_cast<uint32_t>((static_cast<uint64_t>(mib) * 1024ull * 1024ull) / 64ull);
        perm.resize(n_lines);
        for (uint32_t i = 0u; i < n_lines; ++i) perm[i] = i;
        uint64_t rng = 0x9e3779b97f4a7c15ull ^ static_cast<uint64_t>(mib);
        for (uint32_t i = n_lines - 1u; i > 0u; --i) {
            rng ^= rng << 13; rng ^= rng >> 7; rng ^= rng << 17;
            const uint32_t j = static_cast<uint32_t>(rng % i);
            std::swap(perm[i], perm[j]);
        }
        for (uint32_t k = 0u; k < n_lines; ++k) {
            const uint32_t cur = perm[k];
            const uint32_t nxt = perm[(k + 1u == n_lines) ? 0u : (k + 1u)];
            h_buf[static_cast<uint64_t>(cur) * 16ull] = nxt;
        }
        const uint64_t bytes = static_cast<uint64_t>(mib) * 1024ull * 1024ull;
        CHECK_ACL(aclrtMemcpy(ctx.d_int_b, bytes, h_buf.data(), bytes, ACL_MEMCPY_HOST_TO_DEVICE));
    };

    auto run_chase_case = [&](const std::string& name, uint32_t mib, uint32_t sm, uint32_t ld_mode) {
        BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
        a.dut_cores = 32u;
        a.sub_mode = sm;
        a.l2_read_mode = ld_mode;
        a.iters = 4096u;
        a.sweep_bytes = static_cast<uint64_t>(mib) * 1024ull * 1024ull;
        a.cold_l2 = 1u;
        const auto ts = ctx.run_trials(a, 1, 5, false);

        TrialStats out_ts = ts;
        out_ts.dut_bw_gbps = (ts.dut_p50_us * 1000.0) / 4096.0;
        out_ts.aux_a_p50 = static_cast<double>(ctx.last_aiv[0].aux_cycles_a);
        out_ts.aux_b_p50 = static_cast<double>(ctx.last_aiv[0].aux_cycles_b);
        print_csv_row("Step0p_PChase", name, 1u, (sm == 3u) ? "PChase_Dev" : "PChase_Cached",
                      1u, ProbeKind::kNone, 0u, out_ts, 0.0);
    };

    const uint32_t chase_mibs[] = {4u, 16u, 64u, 80u, 96u, 104u, 112u, 128u, 136u, 160u, 256u};
    for (uint32_t mib : chase_mibs) {
        seed_chase(mib);
        if (mib == 4u) {
            run_chase_case("pchase_dev_4MiB_COLD_HBM", 4u, 3u, 2u);
            run_chase_case("pchase_cad_4MiB_COLD_HBM", 4u, 4u, 2u);
        }
        run_chase_case("pchase_dev_" + std::to_string(mib) + "MiB", mib, 3u, 0u);
        if (mib == 4u || mib == 64u || mib == 96u || mib == 104u || mib == 128u || mib == 136u || mib == 256u) {
            run_chase_case("pchase_cad_" + std::to_string(mib) + "MiB", mib, 4u, 0u);
        }
    }
}

void run_step0s(BenchContext& ctx, int trials) {
    // Part 1: Stride-Associativity Probe (< 2 KiB total data!)
    // Ring of W nodes separated by exact stride P MiB (all nodes collide in the same L2 set if P is a multiple of set-index period).
    auto run_stride_way = [&](uint32_t p_mib, uint32_t w_nodes) {
        const uint64_t p_bytes = static_cast<uint64_t>(p_mib) * 1024ull * 1024ull;
        const uint32_t p_lines = static_cast<uint32_t>(p_bytes / 64ull);
        for (uint32_t k = 0u; k < w_nodes; ++k) {
            const uint32_t nxt_line = ((k + 1u == w_nodes) ? 0u : (k + 1u)) * p_lines;
            auto* dst = static_cast<uint8_t*>(ctx.d_int_b) + static_cast<uint64_t>(k) * p_bytes;
            CHECK_ACL(aclrtMemcpy(dst, sizeof(uint32_t), &nxt_line, sizeof(uint32_t), ACL_MEMCPY_HOST_TO_DEVICE));
        }
        BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
        a.dut_cores = 32u;
        a.dut_aux_cores = 1u;  // enable 64-hop ring warmup inside kernel
        a.sub_mode = 3u;       // asc_load_dev pointer-chasing
        a.l2_read_mode = 2u;   // skip 32-AIC Pass 1
        a.iters = 4096u;
        a.sweep_bytes = 64ull * 1024ull;
        a.cold_l2 = 1u;
        const auto ts = ctx.run_trials(a, 1, 5, false);
        TrialStats out_ts = ts;
        out_ts.dut_bw_gbps = (ts.dut_p50_us * 1000.0) / 4096.0;  // exact ns/hop
        out_ts.aux_a_p50 = static_cast<double>(p_mib);
        out_ts.aux_b_p50 = static_cast<double>(w_nodes);
        print_csv_row("Step0s_Stride",
                      "P" + std::to_string(p_mib) + "M_W" + std::to_string(w_nodes),
                      1u, "Stride_ns_per_hop", 1u, ProbeKind::kNone, 0u, out_ts, 0.0);
    };

    for (uint32_t w : {16u, 24u, 32u}) run_stride_way(1u, w);
    for (uint32_t w : {16u, 24u, 32u}) run_stride_way(2u, w);
    for (uint32_t w : {8u, 12u, 16u, 24u, 32u}) run_stride_way(4u, w);
    for (uint32_t w : {6u, 8u, 10u, 12u, 14u, 15u, 16u, 17u, 18u, 20u, 24u, 32u}) run_stride_way(8u, w);
    for (uint32_t w : {4u, 5u, 6u, 7u, 8u, 9u, 10u, 12u, 14u, 16u}) run_stride_way(16u, w);
    for (uint32_t w : {4u, 6u, 7u, 8u}) run_stride_way(32u, w);

    // Part 2: Fine 2-MiB boundary sweep (92..104 MiB)
    for (uint32_t mib : {92u, 94u, 96u, 98u, 100u, 102u, 104u}) {
        BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
        a.dut_cores = 32u;
        a.sub_mode = 1u;
        a.l2_read_mode = 0u;
        a.sweep_bytes = static_cast<uint64_t>(mib) * 1024ull * 1024ull;
        a.cold_l2 = 1u;
        const auto ts = ctx.run_trials(a, 1, trials, true);
        print_csv_row("Step0s_Fine", "clean_read_" + std::to_string(mib) + "MiB",
                      32u, "Contig_32AIC", 1u, ProbeKind::kNone, 0u, ts, 0.0);
    }

    // Part 3: Base-Address +8 MiB Shift on contig_104MiB (verify slow cores follow physical address mod 16 MiB)
    for (uint32_t off_mib : {0u, 8u}) {
        BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
        a.dut_cores = 32u;
        a.sub_mode = 1u;
        a.l2_read_mode = 0u;
        a.sweep_bytes = 104ull * 1024ull * 1024ull;
        a.int_buf_b_gm = reinterpret_cast<uintptr_t>(ctx.d_int_b) + static_cast<uint64_t>(off_mib) * 1024ull * 1024ull;
        a.cold_l2 = 1u;
        const auto ts = ctx.run_trials(a, 1, trials, true);
        print_csv_row("Step0s_Offset", "contig_104MiB_off" + std::to_string(off_mib) + "M",
                      32u, "Contig_32AIC", 1u, ProbeKind::kNone, 0u, ts, 0.0);
        if (off_mib == 8u) {
            for (uint32_t c = 0u; c < 32u; ++c) {
                TrialStats cs{};
                cs.dut_bytes_total = ctx.last_aic[c].bytes_moved;
                cs.dut_p50_us = static_cast<double>(ctx.last_aic[c].dur_cycles) / kCyclesPerUs;
                cs.dut_p95_us = cs.dut_p50_us;
                cs.dut_max_us = cs.dut_p50_us;
                cs.dut_bw_gbps = (cs.dut_p50_us > 0.0)
                    ? (static_cast<double>(cs.dut_bytes_total) / 1e9) / (cs.dut_p50_us / 1e6) : 0.0;
                cs.aux_b_p50 = static_cast<double>(c);
                print_csv_row("Step0s_Off8Core", "c" + std::to_string(c) + "_off8M_104MiB",
                              1u, "AIC_PerCore", 1u, ProbeKind::kNone, 0u, cs, 0.0);
            }
        }
    }
}

void run_step0u(BenchContext& ctx, int trials) {
    // Test A: Decouple Total Volume vs 16 MiB Boundary!
    // Pack G x 8 MiB strictly onto [0, 8 MiB) of consecutive 16 MiB boundaries (G = 6..16 -> 48..128 MiB total)
    // vs contiguous same total volume!
    const uint32_t g_list[] = {6u, 7u, 8u, 9u, 10u, 12u, 14u, 16u};
    for (uint32_t g : g_list) {
        const uint32_t mib = g * 8u;
        for (uint32_t sm : {1u, 5u}) {
            BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
            a.dut_cores = 32u;
            a.sub_mode = sm;
            a.l2_read_mode = 0u;
            a.sweep_bytes = static_cast<uint64_t>(mib) * 1024ull * 1024ull;
            a.cold_l2 = 1u;
            const auto ts = ctx.run_trials(a, 1, trials, true);
            print_csv_row("Step0u_VolVs16M",
                          std::string(sm == 1u ? "contig_" : "pack16M_") + std::to_string(mib) + "MiB_G" + std::to_string(g),
                          32u, (sm == 1u) ? "Contig_Full" : "Pack_8M_per_16M",
                          1u, ProbeKind::kNone, 0u, ts, 0.0);
        }
    }

    // Test B: Unequal per-core load (3:1 split: c0..15 read 1.5x avg, c16..31 read 0.5x avg)
    // AuxA = heavy-half (c0..15) avg us, AuxB = light-half (c16..31) avg us
    for (uint32_t mib : {64u, 96u, 104u, 144u}) {
        for (uint32_t sm : {1u, 6u}) {
            BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
            a.dut_cores = 32u;
            a.sub_mode = sm;
            a.l2_read_mode = 0u;
            a.sweep_bytes = static_cast<uint64_t>(mib) * 1024ull * 1024ull;
            a.cold_l2 = 1u;
            const auto ts = ctx.run_trials(a, 1, trials, true);
            double h0 = 0.0, h1 = 0.0;
            for (uint32_t c = 0u; c < 16u; ++c) h0 += static_cast<double>(ctx.last_aic[c].dur_cycles) / kCyclesPerUs;
            for (uint32_t c = 16u; c < 32u; ++c) h1 += static_cast<double>(ctx.last_aic[c].dur_cycles) / kCyclesPerUs;
            TrialStats out_ts = ts;
            out_ts.aux_a_p50 = h0 / 16.0;
            out_ts.aux_b_p50 = h1 / 16.0;
            print_csv_row("Step0u_Unequal",
                          std::string(sm == 1u ? "eq_" : "uneq3to1_") + std::to_string(mib) + "MiB",
                          32u, (sm == 1u) ? "Equal_1to1" : "Unequal_3to1",
                          1u, ProbeKind::kNone, 0u, out_ts, 0.0);
        }
    }
}

void run_step0g(BenchContext& ctx, int trials) {
    // Part 1: 96 MiB 3:1 unequal granularity check:
    //   sm=1: Equal baseline
    //   sm=6: Heavy c0..15 (72M), Light c16..31 (24M)
    //   sm=7: Even/Odd alternating (each half-chip = 48M, heavy core still 4.5M)
    //   sm=8: Equal Pass 1 warm -> Heavy c0..15 (72M), Light c16..31 (24M) Pass 2
    struct Cfg { uint32_t sm; const char* name; const char* mode; };
    const Cfg cfgs[] = {
        {1u, "96M_equal_1to1",       "Equal_1to1"},
        {6u, "96M_half_c0_15_heavy", "Half_3to1"},
        {7u, "96M_evenodd_heavy",    "EvenOdd_3to1"},
        {8u, "96M_eqP1_halfP2",      "EqP1_HalfP2"},
    };
    for (const auto& c : cfgs) {
        BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
        a.dut_cores = 32u;
        a.sub_mode = c.sm;
        a.l2_read_mode = 0u;
        a.sweep_bytes = 96ull * 1024ull * 1024ull;
        a.cold_l2 = 1u;
        const auto ts = ctx.run_trials(a, 1, trials, true);
        double heavy_sum = 0.0, light_sum = 0.0;
        for (uint32_t i = 0u; i < 32u; ++i) {
            const double d = static_cast<double>(ctx.last_aic[i].dur_cycles) / kCyclesPerUs;
            const bool is_heavy = (c.sm == 7u) ? ((i & 1u) == 0u) : (i < 16u);
            if (is_heavy) heavy_sum += d; else light_sum += d;
        }
        TrialStats out_ts = ts;
        out_ts.aux_a_p50 = heavy_sum / 16.0;
        out_ts.aux_b_p50 = light_sum / 16.0;
        print_csv_row("Step0g_Gran", c.name, 32u, c.mode, 1u, ProbeKind::kNone, 0u, out_ts, 0.0);
    }

    // Part 2: Single-AIC (c0 alone, 31 cores idle) capacity sweep 2..128 MiB
    const uint32_t sc_mibs[] = {2u, 3u, 4u, 6u, 8u, 16u, 32u, 48u, 64u, 72u, 96u, 104u, 128u};
    for (uint32_t mib : sc_mibs) {
        BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
        a.dut_cores = 1u;
        a.sub_mode = 1u;
        a.l2_read_mode = 0u;
        a.sweep_bytes = static_cast<uint64_t>(mib) * 1024ull * 1024ull;
        a.cold_l2 = 1u;
        const auto ts = ctx.run_trials(a, 1, trials, true);
        print_csv_row("Step0g_1AIC", "single_aic_" + std::to_string(mib) + "MiB",
                      1u, "1AIC_CleanR->1AIC_R", 1u, ProbeKind::kNone, 0u, ts, 0.0);
    }
}

void run_step0h(BenchContext& ctx, int trials) {
    // Single-core c0 half-chip period probe: pack G x 4 MiB at stride 8 MiB vs 16 MiB
    // Distinguishes (8 MiB x 8-way = 64 MiB, 6-way=48M) vs (16 MiB x 4-way = 64 MiB, 3-way=48M)
    for (uint32_t stride_m : {8u, 16u}) {
        const uint32_t g_list[] = {3u, 4u, 5u, 6u, 7u, 8u, 9u};
        for (uint32_t g : g_list) {
            BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
            a.dut_cores = 1u;
            a.sub_mode = 9u;
            a.delay_us = stride_m;
            a.l2_read_mode = 0u;
            a.sweep_bytes = static_cast<uint64_t>(g * 4u) * 1024ull * 1024ull;
            a.cold_l2 = 1u;
            const auto ts = ctx.run_trials(a, 1, trials, true);
            print_csv_row("Step0h_1AIC_Stride",
                          "c0_S" + std::to_string(stride_m) + "M_G" + std::to_string(g) + "_" + std::to_string(g * 4u) + "MiB",
                          1u, "1AIC_Pack4M_per_" + std::to_string(stride_m) + "M",
                          1u, ProbeKind::kNone, 0u, ts, 0.0);
        }
    }
}

void run_step0d(BenchContext& ctx, int trials) {
    // Dirty-line half-chip isolation test (sub_mode=10: BOTH AIV write and AIC read use contiguous local slices!)
    // 1) Single half-chip only: c0..15 AIV0 write [0, S) -> c0..15 AIC read [0, S)
    for (uint32_t mib : {16u, 24u, 32u, 48u, 56u, 64u, 72u, 80u}) {
        BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
        a.dut_cores = 16u;
        a.dut_aux_cores = 16u;
        a.sub_mode = 10u;
        a.placement_mode = static_cast<uint32_t>(PlacementMode::kSpreadSub0);
        a.store_mode = static_cast<uint32_t>(StoreMode::kNormalLastVictim);
        a.l2_read_mode = 0u;
        a.sweep_bytes = static_cast<uint64_t>(mib) * 1024ull * 1024ull;
        a.cold_l2 = 1u;
        const auto ts = ctx.run_trials(a, 1, trials, true);
        print_csv_row("Step0d_DirtyHalf", "half0_16w_16r_" + std::to_string(mib) + "MiB",
                      16u, "Half0_Contig_W->R", 1u, ProbeKind::kNone, 0u, ts, 0.0);
    }

    // 2) Both half-chips disjoint local: c0..15 W/R [0, S/2) AND c16..31 W/R [S/2, S)
    for (uint32_t mib : {32u, 48u, 64u, 72u, 80u, 96u, 112u, 128u}) {
        BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
        a.dut_cores = 32u;
        a.dut_aux_cores = 32u;
        a.sub_mode = 10u;
        a.placement_mode = static_cast<uint32_t>(PlacementMode::kSpreadSub0);
        a.store_mode = static_cast<uint32_t>(StoreMode::kNormalLastVictim);
        a.l2_read_mode = 0u;
        a.sweep_bytes = static_cast<uint64_t>(mib) * 1024ull * 1024ull;
        a.cold_l2 = 1u;
        const auto ts = ctx.run_trials(a, 1, trials, true);
        print_csv_row("Step0d_DirtyHalf", "both_32w_32r_" + std::to_string(mib) + "MiB",
                      32u, "Disjoint2Half_W->R", 1u, ProbeKind::kNone, 0u, ts, 0.0);
    }
}

void run_step0q(BenchContext& ctx, int trials) {
    // Q3-A: 16 AIC (Half0 c0..15) pure clean read 32..80 MiB (compare vs 16-core dirty readback 64M=2586 GB/s)
    for (uint32_t mib : {32u, 48u, 52u, 56u, 60u, 64u, 72u, 80u}) {
        BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
        a.dut_cores = 16u;
        a.sub_mode = 1u;
        a.l2_read_mode = 0u;
        a.sweep_bytes = static_cast<uint64_t>(mib) * 1024ull * 1024ull;
        a.cold_l2 = 1u;
        const auto ts = ctx.run_trials(a, 1, trials, true);
        print_csv_row("Step0q_Q3_16AIC", "half0_16aic_clean_" + std::to_string(mib) + "MiB",
                      16u, "Half0_16AIC_CleanR", 1u, ProbeKind::kNone, 0u, ts, 0.0);
    }

    // Q3-B: 1 AIC (c0) Forward vs Reverse Pass 2 on 48 / 56 / 64 / 72 MiB (LRU sequential thrashing test)
    for (uint32_t mib : {48u, 56u, 64u, 72u}) {
        for (uint32_t sm : {1u, 11u}) {
            BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
            a.dut_cores = 1u;
            a.sub_mode = sm;
            a.l2_read_mode = 0u;
            a.sweep_bytes = static_cast<uint64_t>(mib) * 1024ull * 1024ull;
            a.cold_l2 = 1u;
            const auto ts = ctx.run_trials(a, 1, trials, true);
            print_csv_row("Step0q_Q3_FwdRev",
                          std::string(sm == 1u ? "c0_fwd_" : "c0_rev_") + std::to_string(mib) + "MiB",
                          1u, (sm == 1u) ? "1AIC_Pass2_Fwd" : "1AIC_Pass2_Rev",
                          1u, ProbeKind::kNone, 0u, ts, 0.0);
        }
    }

    // Q4-a: Exact single-hop latency (ns) of 5 discrete Cache States on 4 MiB Sattolo random cycle
    {
        constexpr uint32_t kMib = 4u;
        constexpr uint64_t kBytes = static_cast<uint64_t>(kMib) * 1024ull * 1024ull;
        constexpr uint32_t kLines = static_cast<uint32_t>(kBytes / 64ull);
        std::vector<uint32_t> h_buf(kBytes / sizeof(uint32_t), 0u);
        std::vector<uint32_t> perm(kLines);
        for (uint32_t i = 0u; i < kLines; ++i) perm[i] = i;
        uint64_t rng = 0x9e3779b97f4a7c15ull ^ 4ull;
        for (uint32_t i = kLines - 1u; i > 0u; --i) {
            rng ^= rng << 13; rng ^= rng >> 7; rng ^= rng << 17;
            const uint32_t j = static_cast<uint32_t>(rng % i);
            std::swap(perm[i], perm[j]);
        }
        for (uint32_t k = 0u; k < kLines; ++k) {
            h_buf[static_cast<uint64_t>(perm[k]) * 16ull] = perm[(k + 1u == kLines) ? 0u : (k + 1u)];
        }
        CHECK_ACL(aclrtMemcpy(ctx.d_int_b, kBytes, h_buf.data(), kBytes, ACL_MEMCPY_HOST_TO_DEVICE));

        struct StateCfg { const char* name; uint32_t sm; uint32_t dut_c; uint32_t ld_mode; };
        const StateCfg scfgs[] = {
            {"state1_local_clean_L2",  3u,  1u, 0u},  // c0 (Half0) warms clean -> aiv0 (Half0) chases
            {"state2_local_dirty_L2",  12u, 1u, 0u},  // aiv0 (Half0) writes dirty -> aiv0 (Half0) chases
            {"state3_cross_clean_L2",  14u, 1u, 0u},  // c16 (Half1) warms clean -> aiv0 (Half0) chases
            {"state4_cross_dirty_L2",  13u, 1u, 0u},  // aiv16 (Half1) writes dirty -> aiv0 (Half0) chases
            {"state5_cold_HBM_miss",   3u,  1u, 2u},  // no warm -> aiv0 (Half0) chases
        };
        for (const auto& sc : scfgs) {
            BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
            a.placement_mode = static_cast<uint32_t>(PlacementMode::kSpreadSub0);
            a.dut_cores = sc.dut_c;
            a.sub_mode = sc.sm;
            a.l2_read_mode = sc.ld_mode;
            a.iters = 4096u;
            a.sweep_bytes = kBytes;
            a.cold_l2 = 1u;
            const auto ts = ctx.run_trials(a, 1, 5, false);
            TrialStats out_ts = ts;
            out_ts.dut_bw_gbps = (ts.dut_p50_us * 1000.0) / 4096.0;  // exact ns/hop
            print_csv_row("Step0q_Q4_State", sc.name, 1u, "ns_per_hop_4MiB",
                          1u, ProbeKind::kNone, 0u, out_ts, 0.0);
        }
    }
}

void run_step0t(BenchContext& ctx, int trials) {
    // 32-AIC copy_gm_to_l1 tile-size & pipeline-depth sweep (32K/2st, 64K/2st, 128K/2st, 32K/4st)
    struct TCfg { uint32_t cfg; const char* tag; };
    const TCfg tcfgs[] = {
        {0u, "32K_2st_128x256"},
        {1u, "64K_2st_128x512"},
        {2u, "128K_2st_256x512"},
        {3u, "32K_4st_128x256"},
    };
    // 1) Pure HBM read (NOTALLOC_DROP) on 128 MiB & 256 MiB
    for (uint32_t mib : {128u, 256u}) {
        for (const auto& tc : tcfgs) {
            BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
            a.dut_cores = 32u;
            a.sub_mode = 15u;
            a.delay_us = tc.cfg;
            a.l2_read_mode = 2u;  // NOTALLOC_DROP (pure HBM)
            a.sweep_bytes = static_cast<uint64_t>(mib) * 1024ull * 1024ull;
            a.cold_l2 = 1u;
            const auto ts = ctx.run_trials(a, 1, trials, true);
            print_csv_row("Step0t_AIC_HBM",
                          std::string("hbm_") + std::to_string(mib) + "MiB_" + tc.tag,
                          32u, tc.tag, 1u, ProbeKind::kNone, 0u, ts, 0.0);
        }
    }
    // 2) Clean L2 hit (64 MiB) vs L2 overflow (160 MiB)
    for (uint32_t mib : {64u, 160u}) {
        for (const auto& tc : tcfgs) {
            BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
            a.dut_cores = 32u;
            a.sub_mode = 15u;
            a.delay_us = tc.cfg;
            a.l2_read_mode = 0u;  // NORMAL_LAST_VICTIM
            a.sweep_bytes = static_cast<uint64_t>(mib) * 1024ull * 1024ull;
            a.cold_l2 = 1u;
            const auto ts = ctx.run_trials(a, 1, trials, true);
            print_csv_row("Step0t_AIC_L2",
                          std::string("l2_") + std::to_string(mib) + "MiB_" + tc.tag,
                          32u, tc.tag, 1u, ProbeKind::kNone, 0u, ts, 0.0);
        }
    }
}

void run_step0y(BenchContext& ctx, int trials) {
    // Group A: 100% prewarmed steady-state L2 hot-write (AuxA = avg core us, AuxB = avg-core aggregate GB/s)
    const uint32_t c_list[] = {2u, 4u, 8u, 16u, 32u};
    for (uint32_t nc : c_list) {
        BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0b_L2CapSweep);
        a.placement_mode = static_cast<uint32_t>(PlacementMode::kSpreadSub0);
        a.dut_cores = nc;
        a.sub_mode = 2u;
        a.store_mode = static_cast<uint32_t>(StoreMode::kNormalLastVictim);
        a.sweep_bytes = 4ull * 1024ull * 1024ull;  // 4 MiB total hot region
        a.iters = 64u;  // 4 MiB per core timed
        a.cold_l2 = 1u;
        const auto ts = ctx.run_trials(a, 1, trials, false);
        print_csv_row("Step0y_HotW", "hotw_4MiB_L2Last_c" + std::to_string(nc),
                      nc, "Spread_L2Last_4M", 1u, ProbeKind::kNone, 0u, ts, 0.0);
    }
    struct HotWCfg { const char* name; uint32_t pmode; uint32_t nc; StoreMode smode; uint32_t mib; const char* tag; };
    const HotWCfg hcfgs[] = {
        {"hotw_4MiB_L2First_c32",       static_cast<uint32_t>(PlacementMode::kSpreadSub0), 32u, StoreMode::kNormalFirstVictim, 4u, "Spread_L2First_4M"},
        {"hotw_32MiB_L2Last_c32",       static_cast<uint32_t>(PlacementMode::kSpreadSub0), 32u, StoreMode::kNormalLastVictim, 32u, "Spread_L2Last_32M"},
        {"hotw_32MiB_L2First_c32",      static_cast<uint32_t>(PlacementMode::kSpreadSub0), 32u, StoreMode::kNormalFirstVictim,32u, "Spread_L2First_32M"},
        {"hotw_32MiB_WTShare_c32",      static_cast<uint32_t>(PlacementMode::kSpreadSub0), 32u, StoreMode::kWriteThroughShare,32u, "Spread_WTShare_32M"},
        {"hotw_32MiB_L2Last_c64_pack",  static_cast<uint32_t>(PlacementMode::kPacked),     64u, StoreMode::kNormalLastVictim, 32u, "Packed64_L2Last_32M"},
    };
    for (const auto& hc : hcfgs) {
        BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0b_L2CapSweep);
        a.placement_mode = hc.pmode;
        a.dut_cores = hc.nc;
        a.sub_mode = 2u;
        a.store_mode = static_cast<uint32_t>(hc.smode);
        a.sweep_bytes = static_cast<uint64_t>(hc.mib) * 1024ull * 1024ull;
        a.iters = (hc.nc == 64u) ? 32u : 64u;  // Keep total 128 MiB timed
        a.cold_l2 = 1u;
        const auto ts = ctx.run_trials(a, 1, trials, false);
        print_csv_row("Step0y_HotW", hc.name, hc.nc, hc.tag, 1u, ProbeKind::kNone, 0u, ts, 0.0);
    }

    // Group B: 100% prewarmed on-chip L2 concurrent R+W duplex (AuxA = Read GB/s, AuxB = Write GB/s)
    struct RWCfg { const char* name; uint32_t pmode; uint32_t nc; StoreMode smode; uint32_t mib; uint32_t iters; const char* tag; };
    const RWCfg rwcfgs[] = {
        {"rw_32blk_16R16W_L2Last",      static_cast<uint32_t>(PlacementMode::kSpreadSub0), 32u, StoreMode::kNormalLastVictim,  32u, 64u, "Spread32_16R16W_Last"},
        {"rw_32blk_16R16W_L2First",     static_cast<uint32_t>(PlacementMode::kSpreadSub0), 32u, StoreMode::kNormalFirstVictim, 32u, 64u, "Spread32_16R16W_First"},
        {"rw_32blk_32R32W_L2Last",      static_cast<uint32_t>(PlacementMode::kPacked),     64u, StoreMode::kNormalLastVictim,  32u, 64u, "Packed64_32R32W_Last"},
        {"rw_32blk_32R32W_L2First",     static_cast<uint32_t>(PlacementMode::kPacked),     64u, StoreMode::kNormalFirstVictim, 32u, 64u, "Packed64_32R32W_First"},
        {"rw_32blk_32R32W_WTShare",     static_cast<uint32_t>(PlacementMode::kPacked),     64u, StoreMode::kWriteThroughShare, 32u, 64u, "Packed64_32R32W_WTShare"},
        {"rw_16blk_16R16W_half0_Last",  static_cast<uint32_t>(PlacementMode::kPacked),     32u, StoreMode::kNormalLastVictim,  16u, 64u, "Half0_16Blk_16R16W"},
    };
    for (const auto& rc : rwcfgs) {
        BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0b_L2CapSweep);
        a.placement_mode = rc.pmode;
        a.dut_cores = rc.nc;
        a.sub_mode = 3u;
        a.store_mode = static_cast<uint32_t>(rc.smode);
        a.sweep_bytes = static_cast<uint64_t>(rc.mib) * 1024ull * 1024ull;
        a.iters = rc.iters;
        a.cold_l2 = 1u;
        const auto ts = ctx.run_trials(a, 1, trials, false);
        print_csv_row("Step0y_Duplex", rc.name, rc.nc, rc.tag, 1u, ProbeKind::kNone, 0u, ts, 0.0);
    }
}

void run_step0z(BenchContext& ctx, int trials) {
    // Step 0z: Cross-die read Normal vs NotAlloc (Keep / Clean / Drop) on 40 MiB A (DDie0) + 40 MiB B (DDie1)
    // AuxA = Phase 2 cross-die read B BW (GB/s), AuxB = Phase 2 cross-die read B time (us)
    // dut_p50_us / dut_bw_gbps = Phase 3 verification read (CheckA on DDie0 / CheckB on DDie1 / ReReadB on DDie0)
    struct ModeCfg { uint32_t mode; const char* tag; };
    const ModeCfg modes[] = {
        {0u, "L2Last"},
        {1u, "L2First"},
        {3u, "NotAlloc_Keep"},
        {4u, "NotAlloc_Clean"},
        {2u, "NotAlloc_Drop"},
    };
    struct VerifyCfg { uint32_t vmode; const char* step_tag; const char* vtag; };
    const VerifyCfg vcfgs[] = {
        {0u, "Step0z_CheckA",  "DDie0_ReReadA"},
        {1u, "Step0z_CheckB",  "DDie1_ReReadB"},
        {2u, "Step0z_ReReadB", "DDie0_2ndReadB"},
    };
    for (uint32_t b_dirty : {0u, 1u}) {
        const std::string b_tag = (b_dirty == 1u) ? "DirtyB" : "CleanB";
        for (const auto& vc : vcfgs) {
            for (const auto& mc : modes) {
                if (vc.vmode == 2u && mc.mode != 0u && mc.mode != 3u) continue;  // ReReadB only needs L2Last vs Keep
                BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0b_L2CapSweep);
                a.placement_mode = static_cast<uint32_t>(PlacementMode::kSpreadSub0);
                a.dut_cores = 32u;
                a.sub_mode = 4u;
                a.store_mode = b_dirty;
                a.l2_read_mode = mc.mode;
                a.delay_us = vc.vmode;
                a.sweep_bytes = 40ull * 1024ull * 1024ull;  // 40 MiB A + 40 MiB B
                a.cold_l2 = 1u;
                const auto ts = ctx.run_trials(a, 1, trials, false);
                print_csv_row(vc.step_tag,
                              b_tag + "_" + mc.tag + "_" + vc.vtag,
                              16u, std::string(mc.tag) + "->" + vc.vtag, 1u,
                              ProbeKind::kNone, 0u, ts, 0.0);
            }
        }
    }
}

void run_step0r(BenchContext& ctx, int trials) {
    // Step 0r: Steady-state (150 us) pure-HBM R:W ratio, BIU scaling, and AIC+AIV 2+1 mix matrix
    //   dut_bw_gbps = Total HBM BW (GB/s), aux_a = Read BW (GB/s), aux_b = Write BW (GB/s)
    struct MixCfg {
        const char* group;
        const char* name;
        uint32_t layout;    // 0=spread, 1=16BIU paired, 2=32BIU 3-way per Block
        uint32_t smode;     // used for layout==2
        uint32_t aic_r;
        uint32_t aic_w;
        uint32_t aiv_r;
        uint32_t aiv_w;
        const char* tag;
    };
    const MixCfg cfgs[] = {
        // Group 1: Pure AIV on 32 independent BIUs — full R:W ratio sweep
        {"Step0r_AIV32", "aiv32_32R_0W",          0u, 0u,  0u,  0u, 32u,  0u, "32BIU_AIV_32R0W"},
        {"Step0r_AIV32", "aiv32_24R_8W_3to1",     0u, 0u,  0u,  0u, 24u,  8u, "32BIU_AIV_24R8W"},
        {"Step0r_AIV32", "aiv32_21R_11W_2to1",    0u, 0u,  0u,  0u, 21u, 11u, "32BIU_AIV_21R11W"},
        {"Step0r_AIV32", "aiv32_16R_16W_1to1",    0u, 0u,  0u,  0u, 16u, 16u, "32BIU_AIV_16R16W"},
        {"Step0r_AIV32", "aiv32_11R_21W_1to2",    0u, 0u,  0u,  0u, 11u, 21u, "32BIU_AIV_11R21W"},
        {"Step0r_AIV32", "aiv32_8R_24W_1to3",     0u, 0u,  0u,  0u,  8u, 24u, "32BIU_AIV_8R24W"},
        {"Step0r_AIV32", "aiv32_0R_32W",          0u, 0u,  0u,  0u,  0u, 32u, "32BIU_AIV_0R32W"},

        // Group 2: 16 BIU vs 32 BIU vs 48/64 AIV (BIU wall vs HBM bubble isolation)
        {"Step0r_BIU",   "aiv32_16BIU_16R_16W",   1u, 0u,  0u,  0u, 16u, 16u, "16BIU_Paired_16R16W"},
        {"Step0r_BIU",   "aiv64_32BIU_32R_32W",   0u, 0u,  0u,  0u, 32u, 32u, "32BIU_AIV64_32R32W"},
        {"Step0r_BIU",   "aiv48_32BIU_32R_16W",   0u, 0u,  0u,  0u, 32u, 16u, "32BIU_AIV48_32R16W"},
        {"Step0r_BIU",   "aiv48_32BIU_16R_32W",   0u, 0u,  0u,  0u, 16u, 32u, "32BIU_AIV48_16R32W"},

        // Group 3: Pure AIC on 32 independent BIUs (MTE2 read + Fixpipe L0C->GM write)
        {"Step0r_AIC32", "aic32_32R_0W",          0u, 0u, 32u,  0u,  0u,  0u, "32BIU_AIC_32R0W"},
        {"Step0r_AIC32", "aic32_21R_11W_2to1",    0u, 0u, 21u, 11u,  0u,  0u, "32BIU_AIC_21R11W"},
        {"Step0r_AIC32", "aic32_16R_16W_1to1",    0u, 0u, 16u, 16u,  0u,  0u, "32BIU_AIC_16R16W"},
        {"Step0r_AIC32", "aic32_11R_21W_1to2",    0u, 0u, 11u, 21u,  0u,  0u, "32BIU_AIC_11R21W"},
        {"Step0r_AIC32", "aic32_0R_32W",          0u, 0u,  0u, 32u,  0u,  0u, "32BIU_AIC_0R32W"},

        // Group 4: Heterogeneous AIC + AIV & Per-Block 2+1 (1 AIC + 2 AIV = 96 cores across 32 BIUs)
        {"Step0r_Mix",   "mix_aic32R_aiv32W",          0u, 0u, 32u,  0u,  0u, 32u, "32BIU_AIC32R+AIV32W"},
        {"Step0r_Mix",   "mix_aiv32R_aic32W",          0u, 0u,  0u, 32u, 32u,  0u, "32BIU_AIV32R+AIC32W"},
        {"Step0r_Mix",   "mix96_2R1W_aicR_aiv0R_aiv1W",2u, 0u, 32u,  0u, 32u, 32u, "32BIU_Blk_2R1W_AicAivR"},
        {"Step0r_Mix",   "mix96_1R2W_aicR_aiv0W_aiv1W",2u, 1u, 32u,  0u,  0u, 64u, "32BIU_Blk_1R2W_AicR_2AivW"},
        {"Step0r_Mix",   "mix96_2R1W_aiv0R_aiv1R_aicW",2u, 2u,  0u, 32u, 64u,  0u, "32BIU_Blk_2R1W_2AivR_AicW"},
        {"Step0r_Mix",   "mix96_1R2W_aiv0R_aiv1W_aicW",2u, 3u,  0u, 32u, 32u, 32u, "32BIU_Blk_1R2W_AivR_AivAicW"},
        {"Step0r_Mix",   "mix64_2R0W_aicR_aiv0R",      2u, 4u, 32u,  0u, 32u,  0u, "32BIU_Blk_2R0W_AicAivR"},
        {"Step0r_Mix",   "mix64_0R2W_aicW_aiv0W",      2u, 5u,  0u, 32u,  0u, 32u, "32BIU_Blk_0R2W_AicAivW"},
    };
    for (const auto& c : cfgs) {
        BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
        a.placement_mode = static_cast<uint32_t>(PlacementMode::kSpreadSub0);
        a.sub_mode = 16u;
        a.delay_us = c.layout;
        a.store_mode = c.smode;
        a.dut_cores = c.aic_r;
        a.dut_aux_cores = c.aic_w;
        a.int_cores = c.aiv_r;
        a.iters = c.aiv_w;
        a.cold_l2 = 1u;
        const uint32_t total_c = c.aic_r + c.aic_w + c.aiv_r + c.aiv_w;
        const auto ts = ctx.run_trials(a, 1, trials, false);
        print_csv_row(c.group, c.name, total_c, c.tag, 1u, ProbeKind::kNone, 0u, ts, 0.0);
    }
}

void run_step0k(BenchContext& ctx, int trials) {
    // Step 0k: Per-core write skew, launch-order, and TRUE StoreMode (L2First vs L2Last vs WT_Share) verification
    struct KCfg {
        const char* name;
        uint32_t nc;
        uint32_t csel;      // 0=0..n-1, 1=8..15, 2=split 4+4 (0..3+16..19)
        uint32_t flags;     // bit0=rev, bit1=no_sync, bit2=read
        StoreMode smode;
        uint32_t mib;
        const char* tag;
    };
    const KCfg cfgs[] = {
        // 1) 8-core attribution: c0..7 fwd/rev, c8..15, 4+4 split Die, across TRUE L2Last / L2First / WT_Share
        {"c0_7_L2Last_fwd",     8u, 0u, 0u, StoreMode::kNormalLastVictim,  4u, "c0..7_L2Last_Fwd"},
        {"c0_7_L2Last_rev",     8u, 0u, 1u, StoreMode::kNormalLastVictim,  4u, "c0..7_L2Last_Rev"},
        {"c0_7_L2First_fwd",    8u, 0u, 0u, StoreMode::kNormalFirstVictim, 4u, "c0..7_L2First_Fwd"},
        {"c0_7_WTShare_fwd",    8u, 0u, 0u, StoreMode::kWriteThroughShare, 4u, "c0..7_WTShare_Fwd"},
        {"c8_15_L2Last_fwd",    8u, 1u, 0u, StoreMode::kNormalLastVictim,  4u, "c8..15_L2Last_Fwd"},
        {"split4x2_L2Last_fwd", 8u, 2u, 0u, StoreMode::kNormalLastVictim,  4u, "c0..3+16..19_L2Last"},
        {"split4x2_WTShare",    8u, 2u, 0u, StoreMode::kWriteThroughShare, 4u, "c0..3+16..19_WTShare"},

        // 2) 16-core single Die: fwd vs rev vs NO-SYNC free STARS launch
        {"c0_15_L2Last_fwd",    16u, 0u, 0u, StoreMode::kNormalLastVictim, 16u, "c0..15_L2Last_Fwd"},
        {"c0_15_L2Last_rev",    16u, 0u, 1u, StoreMode::kNormalLastVictim, 16u, "c0..15_L2Last_Rev"},
        {"c0_15_L2Last_nosync", 16u, 0u, 2u, StoreMode::kNormalLastVictim, 16u, "c0..15_NoSync_Launch"},
        {"c0_15_L2First_fwd",   16u, 0u, 0u, StoreMode::kNormalFirstVictim,16u, "c0..15_L2First_Fwd"},
        {"c0_15_WTShare_fwd",   16u, 0u, 0u, StoreMode::kWriteThroughShare,16u, "c0..15_WTShare_Fwd"},

        // 3) 32-core full chip (32 MiB): TRUE L2Last vs L2First vs WT_Share (fwd & rev) + L2 Read control
        {"c0_31_L2Last_fwd",    32u, 0u, 0u, StoreMode::kNormalLastVictim, 32u, "32Blk_L2Last_Fwd"},
        {"c0_31_L2Last_rev",    32u, 0u, 1u, StoreMode::kNormalLastVictim, 32u, "32Blk_L2Last_Rev"},
        {"c0_31_L2First_fwd",   32u, 0u, 0u, StoreMode::kNormalFirstVictim,32u, "32Blk_L2First_Fwd"},
        {"c0_31_L2First_rev",   32u, 0u, 1u, StoreMode::kNormalFirstVictim,32u, "32Blk_L2First_Rev"},
        {"c0_31_WTShare_fwd",   32u, 0u, 0u, StoreMode::kWriteThroughShare,32u, "32Blk_WTShare_Fwd"},
        {"c0_31_L2Read_fwd",    32u, 0u, 4u, StoreMode::kNormalLastVictim, 32u, "32Blk_L2Read_Ctrl"},
    };
    for (const auto& kc : cfgs) {
        BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
        a.placement_mode = static_cast<uint32_t>(PlacementMode::kSpreadSub0);
        a.sub_mode = 17u;
        a.dut_cores = kc.nc;
        a.delay_us = kc.csel;
        a.l2_read_mode = kc.flags;
        a.store_mode = static_cast<uint32_t>(kc.smode);
        a.sweep_bytes = static_cast<uint64_t>(kc.mib) * 1024ull * 1024ull;
        a.iters = 64u;  // 4 MiB per core timed
        a.cold_l2 = 1u;
        const auto ts = ctx.run_trials(a, 1, trials, false);
        print_csv_row("Step0k_Core", kc.name, kc.nc, kc.tag, 1u, ProbeKind::kNone, 0u, ts, 0.0);

        // Print per-core dur_us and launch skew from last trial
        uint64_t min_entry = ~0ull, max_entry = 0ull;
        for (uint32_t i = 0u; i < 32u; ++i) {
            const auto& s = ctx.last_aiv[i];
            if (s.role != 1u) continue;
            if (s.aux_cycles_a < min_entry) min_entry = s.aux_cycles_a;
            if (s.aux_cycles_a > max_entry) max_entry = s.aux_cycles_a;
        }
        std::printf("#PERCORE,%s,entry_skew=%.2fus", kc.name,
                    (max_entry >= min_entry && min_entry != ~0ull)
                        ? static_cast<double>(max_entry - min_entry) / kCyclesPerUs : 0.0);
        for (uint32_t i = 0u; i < 32u; ++i) {
            const auto& s = ctx.last_aiv[i];
            if (s.role != 1u) continue;
            const double d_us = static_cast<double>(s.dur_cycles) / kCyclesPerUs;
            const double e_us = static_cast<double>(s.aux_cycles_a - min_entry) / kCyclesPerUs;
            std::printf(",c%u=%.2f(s%llu|+%.1f)", i, d_us,
                        static_cast<unsigned long long>(s.aux_cycles_b), e_us);
        }
        std::printf("\n");
        std::fflush(stdout);
    }

    // 4) True StoreMode 64-AIV Full-Duplex (32R + 32W on 32 Blocks) verification: L2First vs L2Last vs WT_Share
    struct DupCfg { const char* name; StoreMode smode; const char* tag; };
    const DupCfg dcfgs[] = {
        {"duplex64_TRUE_L2First",  StoreMode::kNormalFirstVictim, "Packed64_32R32W_TRUE_L2First"},
        {"duplex64_TRUE_L2Last",   StoreMode::kNormalLastVictim,  "Packed64_32R32W_TRUE_L2Last"},
        {"duplex64_TRUE_WTShare",  StoreMode::kWriteThroughShare, "Packed64_32R32W_TRUE_WTShare"},
    };
    for (const auto& dc : dcfgs) {
        BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0b_L2CapSweep);
        a.placement_mode = static_cast<uint32_t>(PlacementMode::kPacked);
        a.dut_cores = 64u;
        a.sub_mode = 3u;
        a.store_mode = static_cast<uint32_t>(dc.smode);
        a.sweep_bytes = 32ull * 1024ull * 1024ull;
        a.iters = 64u;
        a.cold_l2 = 1u;
        const auto ts = ctx.run_trials(a, 1, trials, false);
        print_csv_row("Step0k_Duplex", dc.name, 64u, dc.tag, 1u, ProbeKind::kNone, 0u, ts, 0.0);
    }
}

void run_step0m(BenchContext& ctx, int trials) {
    // Step 0m: Intra-DDie0 ring topology probe via arbitrary 32-bit physical-core masks
    struct MaskCfg { const char* name; uint32_t mask; const char* desc; };
    const MaskCfg mcfgs[] = {
        {"m_c0_3",          0x000Fu, "c0..3(4c)"},
        {"m_c0_4",          0x001Fu, "c0..4(5c)"},
        {"m_c0_5",          0x003Fu, "c0..5(6c)"},
        {"m_c0_6",          0x007Fu, "c0..6(7c)"},
        {"m_c0_7",          0x00FFu, "c0..7(8c)"},
        {"m_0_3_and_8_11",  0x0F0Fu, "c0..3+c8..11(8c)"},
        {"m_0_3_and_12_15", 0xF00Fu, "c0..3+c12..15(8c)"},
        {"m_4_7_and_8_11",  0x0FF0u, "c4..7+c8..11(8c)"},
        {"m_4_7_and_12_15", 0xF0F0u, "c4..7+c12..15(8c)"},
        {"m_even8",         0x5555u, "even_c0,2..14(8c)"},
        {"m_odd8",          0xAAAAu, "odd_c1,3..15(8c)"},
        {"m_8fast_only",    0x718Eu, "8fast_c1,2,3,7,8,12,13,14"},
        {"m_8slow_only",    0x8E71u, "8slow_c0,4,5,6,9,10,11,15"},
    };
    for (const auto& mc : mcfgs) {
        uint32_t nc = 0u;
        for (uint32_t b = 0u; b < 32u; ++b) if ((mc.mask >> b) & 1u) ++nc;
        BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
        a.placement_mode = static_cast<uint32_t>(PlacementMode::kSpreadSub0);
        a.sub_mode = 18u;
        a.dut_cores = nc;
        a.delay_us = mc.mask;
        a.cold_l2 = 1u;
        const auto ts = ctx.run_trials(a, 1, trials, false);
        print_csv_row("Step0m_Ring", mc.name, nc, mc.desc, 1u, ProbeKind::kNone, 0u, ts, 0.0);
        std::printf("#PERCORE,%s", mc.name);
        for (uint32_t i = 0u; i < 32u; ++i) {
            const auto& s = ctx.last_aiv[i];
            if (s.role != 1u) continue;
            std::printf(",c%u=%.2f", i, static_cast<double>(s.dur_cycles) / kCyclesPerUs);
        }
        std::printf("\n");
        std::fflush(stdout);
    }
}

void run_step0v(BenchContext& ctx, int trials) {
    // Step 0v: Decouple Clean Read (48 MiB / 6-way) vs Dirty Write (64 MiB / 8-way) across AIV vs AIC & Victim Hint
    //   flags: b0=prod_aic, b1=prod_write, b2=cons_aic, b3=stride_16m, b4=two_pass_warm
    struct VCfg {
        const char* group;
        const char* name;
        uint32_t nc;
        uint32_t flags;
        StoreMode smode;
        uint32_t lmode;   // 0=L2Last, 1=L2First
        uint32_t mib;
        const char* tag;
    };
    const VCfg cfgs[] = {
        // Group 1: Pure AIV (16 AIV0 on DDie 0): Clean Read vs Dirty Write
        {"Step0v_AIV_Clean", "aiv16_cleanR_48M",        16u, 0u,      StoreMode::kNormalLastVictim,  0u, 48u, "AIV16_CleanR->AIV16_R"},
        {"Step0v_AIV_Clean", "aiv16_cleanR_52M",        16u, 0u,      StoreMode::kNormalLastVictim,  0u, 52u, "AIV16_CleanR->AIV16_R"},
        {"Step0v_AIV_Clean", "aiv16_cleanR_56M",        16u, 0u,      StoreMode::kNormalLastVictim,  0u, 56u, "AIV16_CleanR->AIV16_R"},
        {"Step0v_AIV_Clean", "aiv16_cleanR_60M",        16u, 0u,      StoreMode::kNormalLastVictim,  0u, 60u, "AIV16_CleanR->AIV16_R"},
        {"Step0v_AIV_Clean", "aiv16_cleanR_64M",        16u, 0u,      StoreMode::kNormalLastVictim,  0u, 64u, "AIV16_CleanR->AIV16_R"},
        {"Step0v_AIV_Clean", "aiv16_cleanR_64M_2pass",  16u, 16u,     StoreMode::kNormalLastVictim,  0u, 64u, "AIV16_CleanR2x->AIV16_R"},
        {"Step0v_AIV_Clean", "aiv16_cleanR_64M_L2First",16u, 0u,      StoreMode::kNormalFirstVictim, 1u, 64u, "AIV16_CleanR_First"},
        {"Step0v_AIV_Clean", "aiv16_cleanR_72M",        16u, 0u,      StoreMode::kNormalLastVictim,  0u, 72u, "AIV16_CleanR->AIV16_R"},

        {"Step0v_AIV_Dirty", "aiv16_dirtyW_48M",        16u, 2u,      StoreMode::kNormalLastVictim,  0u, 48u, "AIV16_DirtyW->AIV16_R"},
        {"Step0v_AIV_Dirty", "aiv16_dirtyW_56M",        16u, 2u,      StoreMode::kNormalLastVictim,  0u, 56u, "AIV16_DirtyW->AIV16_R"},
        {"Step0v_AIV_Dirty", "aiv16_dirtyW_64M",        16u, 2u,      StoreMode::kNormalLastVictim,  0u, 64u, "AIV16_DirtyW->AIV16_R"},
        {"Step0v_AIV_Dirty", "aiv16_dirtyW_64M_L2First",16u, 2u,      StoreMode::kNormalFirstVictim, 1u, 64u, "AIV16_DirtyW_First"},
        {"Step0v_AIV_Dirty", "aiv16_dirtyW_72M",        16u, 2u,      StoreMode::kNormalLastVictim,  0u, 72u, "AIV16_DirtyW->AIV16_R"},

        // Group 2: Pure AIC (16 AIC on DDie 0, 64 KiB tiles): Clean Read vs Fixpipe Dirty Write
        {"Step0v_AIC_Clean", "aic16_cleanR_48M",        16u, 1u|4u,   StoreMode::kNormalLastVictim,  0u, 48u, "AIC16_CleanR->AIC16_R"},
        {"Step0v_AIC_Clean", "aic16_cleanR_56M",        16u, 1u|4u,   StoreMode::kNormalLastVictim,  0u, 56u, "AIC16_CleanR->AIC16_R"},
        {"Step0v_AIC_Clean", "aic16_cleanR_64M",        16u, 1u|4u,   StoreMode::kNormalLastVictim,  0u, 64u, "AIC16_CleanR->AIC16_R"},
        {"Step0v_AIC_Clean", "aic16_cleanR_64M_L2First",16u, 1u|4u,   StoreMode::kNormalFirstVictim, 1u, 64u, "AIC16_CleanR_First"},
        {"Step0v_AIC_Clean", "aic16_cleanR_72M",        16u, 1u|4u,   StoreMode::kNormalLastVictim,  0u, 72u, "AIC16_CleanR->AIC16_R"},

        {"Step0v_AIC_Dirty", "aic16_dirtyW_48M",        16u, 1u|2u|4u,StoreMode::kNormalLastVictim,  0u, 48u, "AIC16_FixW->AIC16_R"},
        {"Step0v_AIC_Dirty", "aic16_dirtyW_56M",        16u, 1u|2u|4u,StoreMode::kNormalLastVictim,  0u, 56u, "AIC16_FixW->AIC16_R"},
        {"Step0v_AIC_Dirty", "aic16_dirtyW_64M",        16u, 1u|2u|4u,StoreMode::kNormalLastVictim,  0u, 64u, "AIC16_FixW->AIC16_R"},
        {"Step0v_AIC_Dirty", "aic16_dirtyW_72M",        16u, 1u|2u|4u,StoreMode::kNormalLastVictim,  0u, 72u, "AIC16_FixW->AIC16_R"},

        // Group 3: Cross-engine check (AIV16 CleanR -> AIC16 R, AIV16 DirtyW -> AIC16 R at 64M)
        {"Step0v_Cross",     "aiv16_cleanR_to_aic16_64M",16u, 4u,     StoreMode::kNormalLastVictim,  0u, 64u, "AIV16_CleanR->AIC16_R"},
        {"Step0v_Cross",     "aiv16_dirtyW_to_aic16_64M",16u, 2u|4u,  StoreMode::kNormalLastVictim,  0u, 64u, "AIV16_DirtyW->AIC16_R"},

        // Group 4: Single-core c0 Stride 16 MiB (G=3=6/8way, G=4=8/8way, G=5=10/8way) — Clean Read vs Dirty Write!
        {"Step0v_1Core_S16M","c0_aiv_S16M_cleanR_G3",    1u, 8u,      StoreMode::kNormalLastVictim,  0u, 12u, "1AIV_S16M_CleanR_G3"},
        {"Step0v_1Core_S16M","c0_aiv_S16M_cleanR_G4",    1u, 8u,      StoreMode::kNormalLastVictim,  0u, 16u, "1AIV_S16M_CleanR_G4"},
        {"Step0v_1Core_S16M","c0_aiv_S16M_cleanR_G4_2x", 1u, 8u|16u,  StoreMode::kNormalLastVictim,  0u, 16u, "1AIV_S16M_CleanR2x_G4"},
        {"Step0v_1Core_S16M","c0_aiv_S16M_cleanR_G5",    1u, 8u,      StoreMode::kNormalLastVictim,  0u, 20u, "1AIV_S16M_CleanR_G5"},
        {"Step0v_1Core_S16M","c0_aiv_S16M_dirtyW_G3",    1u, 2u|8u,   StoreMode::kNormalLastVictim,  0u, 12u, "1AIV_S16M_DirtyW_G3"},
        {"Step0v_1Core_S16M","c0_aiv_S16M_dirtyW_G4",    1u, 2u|8u,   StoreMode::kNormalLastVictim,  0u, 16u, "1AIV_S16M_DirtyW_G4"},
        {"Step0v_1Core_S16M","c0_aiv_S16M_dirtyW_G5",    1u, 2u|8u,   StoreMode::kNormalLastVictim,  0u, 20u, "1AIV_S16M_DirtyW_G5"},
        {"Step0v_1Core_S16M","c0_aic_S16M_cleanR_G3",    1u, 1u|4u|8u,StoreMode::kNormalLastVictim,  0u, 12u, "1AIC_S16M_CleanR_G3"},
        {"Step0v_1Core_S16M","c0_aic_S16M_cleanR_G4",    1u, 1u|4u|8u,StoreMode::kNormalLastVictim,  0u, 16u, "1AIC_S16M_CleanR_G4"},
        {"Step0v_1Core_S16M","c0_aic_S16M_dirtyW_G3",    1u, 1u|2u|4u|8u,StoreMode::kNormalLastVictim,0u,12u,"1AIC_S16M_DirtyW_G3"},
        {"Step0v_1Core_S16M","c0_aic_S16M_dirtyW_G4",    1u, 1u|2u|4u|8u,StoreMode::kNormalLastVictim,0u,16u,"1AIC_S16M_DirtyW_G4"},
    };
    for (const auto& vc : cfgs) {
        BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
        a.placement_mode = static_cast<uint32_t>(PlacementMode::kSpreadSub0);
        a.sub_mode = 19u;
        a.dut_cores = vc.nc;
        a.delay_us = vc.flags;
        a.store_mode = static_cast<uint32_t>(vc.smode);
        a.l2_read_mode = vc.lmode;
        a.sweep_bytes = static_cast<uint64_t>(vc.mib) * 1024ull * 1024ull;
        a.cold_l2 = 1u;
        const bool cons_is_aic = ((vc.flags & 4u) != 0u);
        const auto ts = ctx.run_trials(a, 1, trials, cons_is_aic);
        print_csv_row(vc.group, vc.name, vc.nc, vc.tag, 1u, ProbeKind::kNone, 0u, ts, 0.0);
    }
}

void run_step0n(BenchContext& ctx, int trials) {
    // Step 0n: Complete VRING verification suite (all 4 remaining gaps on a 2nd physical card):
    //   1) Full 32-core & per-Die AIV hot write -> auto-fit 3x6 physical VRING grid (P0..P17 minus 2 PG cores)
    //   2) Isolated 3-core single-VRING hit vs 3-core swap-mid vs 2-core outer vs <=2/ring 8-core vs 8-slow-only (both DDie0 & DDie1!)
    //   3) AIC Fixpipe 32-core / per-Die / 3-core VRING write + AIC 32-core L2 read control
    //   4) 64-AIV L2 Full-Duplex per-Block Read & Write durations
    auto popcnt32 = [](uint32_t m) -> uint32_t {
        uint32_t c = 0u;
        for (uint32_t b = 0u; b < 32u; ++b) if ((m >> b) & 1u) ++c;
        return c;
    };

    auto run_aiv_mask = [&](const char* step, const std::string& name, uint32_t mask, const std::string& desc) {
        const uint32_t nc = popcnt32(mask);
        BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
        a.placement_mode = static_cast<uint32_t>(PlacementMode::kSpreadSub0);
        a.sub_mode = 18u;
        a.dut_cores = nc;
        a.delay_us = mask;
        a.cold_l2 = 1u;
        const auto ts = ctx.run_trials(a, 1, trials, false);
        print_csv_row(step, name, nc, desc, 1u, ProbeKind::kNone, 0u, ts, 0.0);
        std::array<double, 32> durs{};
        std::printf("#PERCORE,%s", name.c_str());
        for (uint32_t i = 0u; i < 32u; ++i) {
            const auto& s = ctx.last_aiv[i];
            if (s.role != 1u) continue;
            durs[i] = static_cast<double>(s.dur_cycles) / kCyclesPerUs;
            std::printf(",c%u=%.2f", i, durs[i]);
        }
        std::printf("\n");
        std::fflush(stdout);
        return durs;
    };

    auto run_aic_mask = [&](const char* step, const std::string& name, uint32_t mask, bool is_read, const std::string& desc) {
        const uint32_t nc = popcnt32(mask);
        BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
        a.placement_mode = static_cast<uint32_t>(PlacementMode::kSpreadSub0);
        a.sub_mode = 20u;
        a.dut_cores = nc;
        a.delay_us = mask;
        a.l2_read_mode = is_read ? 1u : 0u;
        a.cold_l2 = 1u;
        const auto ts = ctx.run_trials(a, 1, trials, true);
        print_csv_row(step, name, nc, desc, 1u, ProbeKind::kNone, 0u, ts, 0.0);
        std::printf("#PERCORE,%s", name.c_str());
        for (uint32_t i = 0u; i < 32u; ++i) {
            const auto& s = ctx.last_aic[i];
            if (s.role != 3u) continue;
            std::printf(",c%u=%.2f", i, static_cast<double>(s.dur_cycles) / kCyclesPerUs);
        }
        std::printf("\n");
        std::fflush(stdout);
    };

    struct DieFit {
        uint32_t slow_mask = 0u;       // 16-bit local mask
        int pg_a = -1, pg_b = -1;
        int best_match = 0;
        std::vector<std::vector<uint32_t>> vrings;  // 6 VRINGs, global core IDs
    };

    auto fit_die = [](const std::array<double, 32>& durs, uint32_t die_id) -> DieFit {
        DieFit f;
        const uint32_t base = die_id * 16u;
        double min_d = 1e9;
        for (uint32_t i = 0u; i < 16u; ++i) {
            if (durs[base + i] > 0.0 && durs[base + i] < min_d) min_d = durs[base + i];
        }
        for (uint32_t i = 0u; i < 16u; ++i) {
            if (durs[base + i] > min_d + 1.5) f.slow_mask |= (1u << i);
        }

        // Physical 3x6 VRING grid before PG binning:
        // VRING0=[0,2,4], VRING1=[1,3,5], VRING2=[6,8,10], VRING3=[7,9,11], VRING4=[12,14,16], VRING5=[13,15,17]
        static constexpr int kPhys[6][3] = {
            {0, 2, 4}, {1, 3, 5}, {6, 8, 10}, {7, 9, 11}, {12, 14, 16}, {13, 15, 17}
        };
        for (int a = 0; a < 18; ++a) {
            for (int b = a + 1; b < 18; ++b) {
                int p2l[18];
                int cur = 0;
                for (int p = 0; p < 18; ++p) p2l[p] = (p == a || p == b) ? -1 : cur++;
                uint32_t pred_slow = 0u;
                std::vector<std::vector<uint32_t>> cand_vr(6);
                for (int v = 0; v < 6; ++v) {
                    for (int r = 0; r < 3; ++r) {
                        int lid = p2l[kPhys[v][r]];
                        if (lid >= 0) cand_vr[v].push_back(base + static_cast<uint32_t>(lid));
                    }
                    if (cand_vr[v].size() == 3u) {
                        // Outer 2 cores (row 0 and row 2) are slow
                        pred_slow |= (1u << (cand_vr[v][0] - base));
                        pred_slow |= (1u << (cand_vr[v][2] - base));
                    }
                }
                int match = 0;
                for (uint32_t i = 0u; i < 16u; ++i) {
                    if (((pred_slow >> i) & 1u) == ((f.slow_mask >> i) & 1u)) ++match;
                }
                if (match > f.best_match) {
                    f.best_match = match;
                    f.pg_a = a;
                    f.pg_b = b;
                    f.vrings = std::move(cand_vr);
                }
            }
        }
        std::printf("#FIT,DDie%u,best_match=%d/16,pg=(P%d,P%d),slow_mask=0x%04x",
                    die_id, f.best_match, f.pg_a, f.pg_b, f.slow_mask);
        for (int v = 0; v < 6; ++v) {
            std::printf(",V%d=[", v);
            for (size_t j = 0; j < f.vrings[v].size(); ++j) {
                std::printf("%s%u", j ? "," : "", f.vrings[v][j]);
            }
            std::printf("]");
        }
        std::printf("\n");
        std::fflush(stdout);
        return f;
    };

    // 1) Cross-card full 32-core & per-Die AIV hot write
    (void)run_aiv_mask("Step0n_Full", "n_aiv32_all", 0xFFFFFFFFu, "AIV32_HotW_All");
    const auto d0_durs = run_aiv_mask("Step0n_Full", "n_aiv16_d0", 0x0000FFFFu, "AIV16_HotW_DDie0");
    const auto d1_durs = run_aiv_mask("Step0n_Full", "n_aiv16_d1", 0xFFFF0000u, "AIV16_HotW_DDie1");

    const DieFit fit0 = fit_die(d0_durs, 0u);
    const DieFit fit1 = fit_die(d1_durs, 1u);

    auto run_die_isolated = [&](const DieFit& fit, uint32_t die_id) {
        const std::string pfx = "n_d" + std::to_string(die_id) + "_";
        // Find first two 3-core VRINGs and one core from a different VRING
        std::vector<int> full3;
        for (int v = 0; v < 6; ++v) if (fit.vrings[v].size() == 3u) full3.push_back(v);
        if (full3.empty()) return;

        const auto& vr0 = fit.vrings[full3[0]];
        uint32_t alt_core = 999u;
        for (int v = 0; v < 6; ++v) {
            if (v != full3[0] && !fit.vrings[v].empty()) { alt_core = fit.vrings[v][0]; break; }
        }

        // a) Isolated 3-core single-VRING hit (ONLY 3 cores on the entire chip!)
        const uint32_t m_3hit0 = (1u << vr0[0]) | (1u << vr0[1]) | (1u << vr0[2]);
        (void)run_aiv_mask("Step0n_Iso3", pfx + "3core_vringA_hit", m_3hit0,
                           "3c_SameVRING_" + std::to_string(vr0[0]) + "_" + std::to_string(vr0[1]) + "_" + std::to_string(vr0[2]));

        if (full3.size() >= 2u) {
            const auto& vr1 = fit.vrings[full3[1]];
            const uint32_t m_3hit1 = (1u << vr1[0]) | (1u << vr1[1]) | (1u << vr1[2]);
            (void)run_aiv_mask("Step0n_Iso3", pfx + "3core_vringB_hit", m_3hit1,
                               "3c_SameVRING_" + std::to_string(vr1[0]) + "_" + std::to_string(vr1[1]) + "_" + std::to_string(vr1[2]));
        }

        // b) Isolated 3-core swap-mid (replace middle core with alt_core from another VRING -> expect ZERO skew!)
        if (alt_core < 32u) {
            const uint32_t m_3miss = (1u << vr0[0]) | (1u << alt_core) | (1u << vr0[2]);
            (void)run_aiv_mask("Step0n_Iso3", pfx + "3core_swap_mid", m_3miss,
                               "3c_DiffVRING_" + std::to_string(vr0[0]) + "_" + std::to_string(alt_core) + "_" + std::to_string(vr0[2]));
        }

        // c) Isolated 2-core outer pair of that 3-core VRING (expect ZERO skew!)
        const uint32_t m_2out = (1u << vr0[0]) | (1u << vr0[2]);
        (void)run_aiv_mask("Step0n_Iso3", pfx + "2core_outer", m_2out,
                           "2c_SameVRING_" + std::to_string(vr0[0]) + "_" + std::to_string(vr0[2]));

        // d) 8 cores on this Die with <= 2 cores per VRING (pick up to 2 from first 4 non-empty VRINGs)
        uint32_t m_8le2 = 0u;
        uint32_t picked = 0u;
        for (int v = 0; v < 6 && picked < 8u; ++v) {
            for (size_t j = 0; j < fit.vrings[v].size() && j < 2u && picked < 8u; ++j) {
                m_8le2 |= (1u << fit.vrings[v][j]);
                ++picked;
            }
        }
        (void)run_aiv_mask("Step0n_Sub8", pfx + "8core_le2perring", m_8le2, "8c_Max2PerVRING");

        // e) All 8 slow cores ONLY (2 per 3-core VRING -> expect fast recovery!)
        const uint32_t m_8slow = fit.slow_mask << (die_id * 16u);
        if (m_8slow != 0u) {
            (void)run_aiv_mask("Step0n_Sub8", pfx + "8slow_only", m_8slow, "8c_SlowOnly_2PerVRING");
        }
    };

    run_die_isolated(fit0, 0u);
    run_die_isolated(fit1, 1u);

    // 4) AIC Fixpipe hot L2 write & AIC L2 read control
    run_aic_mask("Step0n_AIC", "n_aic32_fixw_all", 0xFFFFFFFFu, false, "AIC32_FixpipeW_All");
    run_aic_mask("Step0n_AIC", "n_aic16_fixw_d0",  0x0000FFFFu, false, "AIC16_FixpipeW_DDie0");
    run_aic_mask("Step0n_AIC", "n_aic16_fixw_d1",  0xFFFF0000u, false, "AIC16_FixpipeW_DDie1");
    for (int v = 0; v < 6; ++v) {
        if (fit0.vrings[v].size() == 3u) {
            const auto& vr0 = fit0.vrings[v];
            uint32_t alt = 999u;
            for (int u = 0; u < 6; ++u) if (u != v && !fit0.vrings[u].empty()) { alt = fit0.vrings[u][0]; break; }
            run_aic_mask("Step0n_AIC", "n_aic3_d0_vring_hit",
                         (1u << vr0[0]) | (1u << vr0[1]) | (1u << vr0[2]), false, "AIC3_FixW_SameVRING");
            if (alt < 32u) {
                run_aic_mask("Step0n_AIC", "n_aic3_d0_swap_mid",
                             (1u << vr0[0]) | (1u << alt) | (1u << vr0[2]), false, "AIC3_FixW_DiffVRING");
            }
            break;
        }
    }
    run_aic_mask("Step0n_AIC", "n_aic32_read_ctrl", 0xFFFFFFFFu, true, "AIC32_L2Read_Ctrl");

    // 5) 64-AIV L2 Full-Duplex (32R + 32W on 32 Blocks) per-Block R & W durations!
    {
        BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0b_L2CapSweep);
        a.placement_mode = static_cast<uint32_t>(PlacementMode::kPacked);
        a.dut_cores = 64u;
        a.sub_mode = 3u;
        a.store_mode = static_cast<uint32_t>(StoreMode::kNormalLastVictim);
        a.sweep_bytes = 32ull * 1024ull * 1024ull;
        a.iters = 64u;
        a.cold_l2 = 1u;
        const auto ts = ctx.run_trials(a, 1, trials, false);
        print_csv_row("Step0n_Duplex", "n_duplex64_L2Last", 64u, "Packed64_32R32W_L2Last",
                      1u, ProbeKind::kNone, 0u, ts, 0.0);
        std::printf("#PERCORE,n_duplex64_R");
        for (uint32_t i = 0u; i < 64u; ++i) {
            const auto& s = ctx.last_aiv[i];
            if (s.role != 1u || s.aux_cycles_a != 0ull) continue;
            std::printf(",c%uR=%.2f", i >> 1u, static_cast<double>(s.dur_cycles) / kCyclesPerUs);
        }
        std::printf("\n#PERCORE,n_duplex64_W");
        for (uint32_t i = 0u; i < 64u; ++i) {
            const auto& s = ctx.last_aiv[i];
            if (s.role != 1u || s.aux_cycles_a != 1ull) continue;
            std::printf(",c%uW=%.2f", i >> 1u, static_cast<double>(s.dur_cycles) / kCyclesPerUs);
        }
        std::printf("\n");
        std::fflush(stdout);
    }
}

void run_step0f(BenchContext& ctx, int trials) {
    // Step 0f: 2x2 Factorial Decoupling (Engine: AIV vs AIC) x (Pattern: 1D Linear vs 2D 256B vs ColStrip vs ND2NZ/Fixpipe)
    //   patterns: 0=AIV_1D_R, 1=AIV_2D_256B_R, 2=AIV_ColStrip_R, 3=AIV_ColStrip_W,
    //             4=AIC_1D_R, 5=AIC_2D_256B_R, 6=AIC_ND2NZ_512_R, 7=AIC_ND2NZ_256_R,
    //             8=AIC_Fixpipe_W, 9=AIC_ColStrip_R
    struct FCfg {
        const char* group;
        const char* name;
        uint32_t prod_pat;
        uint32_t cons_pat;
        uint32_t two_pass;
        uint32_t lmode;   // 0=L2Last, 1=L2First
        StoreMode smode;
        uint32_t mib;
        const char* tag;
    };
    const FCfg cfgs[] = {
        // 1) AIV 1D Linear control (48/56/64M)
        {"Step0f_AIV_1D",      "aiv_1d_48M",                0u, 0u, 0u, 0u, StoreMode::kNormalLastVictim, 48u, "AIV_1D->AIV_1D"},
        {"Step0f_AIV_1D",      "aiv_1d_56M",                0u, 0u, 0u, 0u, StoreMode::kNormalLastVictim, 56u, "AIV_1D->AIV_1D"},
        {"Step0f_AIV_1D",      "aiv_1d_64M",                0u, 0u, 0u, 0u, StoreMode::kNormalLastVictim, 64u, "AIV_1D->AIV_1D"},

        // 2) AIC 1D Linear (gm2l1_align 1x64K, ZERO ND2NZ!) — Smoking Gun #1!
        {"Step0f_AIC_1D",      "aic_1d_48M",                4u, 4u, 0u, 0u, StoreMode::kNormalLastVictim, 48u, "AIC_1D->AIC_1D"},
        {"Step0f_AIC_1D",      "aic_1d_56M",                4u, 4u, 0u, 0u, StoreMode::kNormalLastVictim, 56u, "AIC_1D->AIC_1D"},
        {"Step0f_AIC_1D",      "aic_1d_64M",                4u, 4u, 0u, 0u, StoreMode::kNormalLastVictim, 64u, "AIC_1D->AIC_1D"},
        {"Step0f_AIC_1D",      "aic_1d_64M_2pass",          4u, 4u, 1u, 0u, StoreMode::kNormalLastVictim, 64u, "AIC_1D2x->AIC_1D"},
        {"Step0f_AIC_1D",      "aic_1d_64M_L2First",        4u, 4u, 0u, 1u, StoreMode::kNormalFirstVictim,64u, "AIC_1D_L2First"},

        // 3) Contiguous 2D 256x256B bursts (NO stride gap, NO ND2NZ): AIV vs AIC
        {"Step0f_2D_256B",     "aiv_2d_256B_48M",           1u, 1u, 0u, 0u, StoreMode::kNormalLastVictim, 48u, "AIV_256B->AIV_256B"},
        {"Step0f_2D_256B",     "aiv_2d_256B_56M",           1u, 1u, 0u, 0u, StoreMode::kNormalLastVictim, 56u, "AIV_256B->AIV_256B"},
        {"Step0f_2D_256B",     "aiv_2d_256B_64M",           1u, 1u, 0u, 0u, StoreMode::kNormalLastVictim, 64u, "AIV_256B->AIV_256B"},
        {"Step0f_2D_256B",     "aic_2d_256B_48M",           5u, 5u, 0u, 0u, StoreMode::kNormalLastVictim, 48u, "AIC_256B->AIC_256B"},
        {"Step0f_2D_256B",     "aic_2d_256B_56M",           5u, 5u, 0u, 0u, StoreMode::kNormalLastVictim, 56u, "AIC_256B->AIC_256B"},
        {"Step0f_2D_256B",     "aic_2d_256B_64M",           5u, 5u, 0u, 0u, StoreMode::kNormalLastVictim, 64u, "AIC_256B->AIC_256B"},

        // 4) Emulated Fractal Column-Strip (8 cols x 128x64B, stride 512B -> hits every 512B line 8 times!) -> AIV 1D Readback
        {"Step0f_ColStrip",    "aiv_colstripR_to_1d_48M",   2u, 0u, 0u, 0u, StoreMode::kNormalLastVictim, 48u, "AIV_ColR->AIV_1D"},
        {"Step0f_ColStrip",    "aiv_colstripR_to_1d_56M",   2u, 0u, 0u, 0u, StoreMode::kNormalLastVictim, 56u, "AIV_ColR->AIV_1D"},
        {"Step0f_ColStrip",    "aiv_colstripR_to_1d_64M",   2u, 0u, 0u, 0u, StoreMode::kNormalLastVictim, 64u, "AIV_ColR->AIV_1D"},
        {"Step0f_ColStrip",    "aiv_colstripW_to_1d_48M",   3u, 0u, 0u, 0u, StoreMode::kNormalLastVictim, 48u, "AIV_ColW->AIV_1D"},
        {"Step0f_ColStrip",    "aiv_colstripW_to_1d_56M",   3u, 0u, 0u, 0u, StoreMode::kNormalLastVictim, 56u, "AIV_ColW->AIV_1D"},
        {"Step0f_ColStrip",    "aiv_colstripW_to_1d_64M",   3u, 0u, 0u, 0u, StoreMode::kNormalLastVictim, 64u, "AIV_ColW->AIV_1D"},
        {"Step0f_ColStrip",    "aic_colstripR_to_1d_48M",   9u, 0u, 0u, 0u, StoreMode::kNormalLastVictim, 48u, "AIC_ColR->AIV_1D"},
        {"Step0f_ColStrip",    "aic_colstripR_to_1d_56M",   9u, 0u, 0u, 0u, StoreMode::kNormalLastVictim, 56u, "AIC_ColR->AIV_1D"},
        {"Step0f_ColStrip",    "aic_colstripR_to_1d_64M",   9u, 0u, 0u, 0u, StoreMode::kNormalLastVictim, 64u, "AIC_ColR->AIV_1D"},

        // 5) Real AIC ND2NZ & Fixpipe -> AIV 1D Readback (pure Phase-1 L2 residency check!) vs AIV 1D -> AIC ND2NZ (Phase-2 check!)
        {"Step0f_CrossPhase",  "aic_1d_to_aiv1d_64M",       4u, 0u, 0u, 0u, StoreMode::kNormalLastVictim, 64u, "AIC_1D->AIV_1D"},
        {"Step0f_CrossPhase",  "aic_nd2nz512_to_aiv1d_48M", 6u, 0u, 0u, 0u, StoreMode::kNormalLastVictim, 48u, "AIC_ND512->AIV_1D"},
        {"Step0f_CrossPhase",  "aic_nd2nz512_to_aiv1d_56M", 6u, 0u, 0u, 0u, StoreMode::kNormalLastVictim, 56u, "AIC_ND512->AIV_1D"},
        {"Step0f_CrossPhase",  "aic_nd2nz512_to_aiv1d_64M", 6u, 0u, 0u, 0u, StoreMode::kNormalLastVictim, 64u, "AIC_ND512->AIV_1D"},
        {"Step0f_CrossPhase",  "aic_nd2nz256_to_aiv1d_48M", 7u, 0u, 0u, 0u, StoreMode::kNormalLastVictim, 48u, "AIC_ND256->AIV_1D"},
        {"Step0f_CrossPhase",  "aic_nd2nz256_to_aiv1d_56M", 7u, 0u, 0u, 0u, StoreMode::kNormalLastVictim, 56u, "AIC_ND256->AIV_1D"},
        {"Step0f_CrossPhase",  "aic_nd2nz256_to_aiv1d_64M", 7u, 0u, 0u, 0u, StoreMode::kNormalLastVictim, 64u, "AIC_ND256->AIV_1D"},
        {"Step0f_CrossPhase",  "aic_fixw_to_aiv1d_48M",     8u, 0u, 0u, 0u, StoreMode::kNormalLastVictim, 48u, "AIC_FixW->AIV_1D"},
        {"Step0f_CrossPhase",  "aic_fixw_to_aiv1d_56M",     8u, 0u, 0u, 0u, StoreMode::kNormalLastVictim, 56u, "AIC_FixW->AIV_1D"},
        {"Step0f_CrossPhase",  "aic_fixw_to_aiv1d_64M",     8u, 0u, 0u, 0u, StoreMode::kNormalLastVictim, 64u, "AIC_FixW->AIV_1D"},
        {"Step0f_CrossPhase",  "aiv1d_to_aic1d_64M",        0u, 4u, 0u, 0u, StoreMode::kNormalLastVictim, 64u, "AIV_1D->AIC_1D"},
        {"Step0f_CrossPhase",  "aiv1d_to_aic_nd512_64M",    0u, 6u, 0u, 0u, StoreMode::kNormalLastVictim, 64u, "AIV_1D->AIC_ND512"},
        {"Step0f_CrossPhase",  "aiv1d_to_aic_nd256_64M",    0u, 7u, 0u, 0u, StoreMode::kNormalLastVictim, 64u, "AIV_1D->AIC_ND256"},
        {"Step0f_CrossPhase",  "aic_nd256_to_aic_nd256_64M",7u, 7u, 0u, 0u, StoreMode::kNormalLastVictim, 64u, "AIC_ND256->AIC_ND256"},
    };
    for (const auto& fc : cfgs) {
        BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
        a.placement_mode = static_cast<uint32_t>(PlacementMode::kSpreadSub0);
        a.sub_mode = 21u;
        a.dut_cores = 16u;
        a.delay_us = (fc.prod_pat & 0xFu) | ((fc.cons_pat & 0xFu) << 4u) | ((fc.two_pass & 1u) << 8u);
        a.store_mode = static_cast<uint32_t>(fc.smode);
        a.l2_read_mode = fc.lmode;
        a.sweep_bytes = static_cast<uint64_t>(fc.mib) * 1024ull * 1024ull;
        a.cold_l2 = 1u;
        const bool cons_is_aic = (fc.cons_pat >= 4u);
        const auto ts = ctx.run_trials(a, 1, trials, cons_is_aic);
        print_csv_row(fc.group, fc.name, 16u, fc.tag, 1u, ProbeKind::kNone, 0u, ts, 0.0);
    }
}

void run_step0e(BenchContext& ctx, int trials) {
    // Step 0e: Exhaustive ALL-12-VRING isolated verification + 2-core PG-ring negative controls
    //          + Pigeonhole cliff (12c vs 13c per Die, 24c vs 25c whole chip, AIV & AIC Fixpipe)
    auto popcnt32 = [](uint32_t m) -> uint32_t {
        uint32_t c = 0u;
        for (uint32_t b = 0u; b < 32u; ++b) if ((m >> b) & 1u) ++c;
        return c;
    };

    auto run_aiv_mask = [&](const char* step, const std::string& name, uint32_t mask, const std::string& desc) {
        const uint32_t nc = popcnt32(mask);
        BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
        a.placement_mode = static_cast<uint32_t>(PlacementMode::kSpreadSub0);
        a.sub_mode = 18u;
        a.dut_cores = nc;
        a.delay_us = mask;
        a.cold_l2 = 1u;
        const auto ts = ctx.run_trials(a, 1, trials, false);
        print_csv_row(step, name, nc, desc, 1u, ProbeKind::kNone, 0u, ts, 0.0);
        std::array<double, 32> durs{};
        durs.fill(0.0);
        std::printf("#PERCORE,%s", name.c_str());
        for (uint32_t b = 0u; b < 32u; ++b) {
            if (((mask >> b) & 1u) == 0u) continue;
            const auto& s = ctx.last_aiv[b];
            const double us = static_cast<double>(s.dur_cycles) / kCyclesPerUs;
            durs[b] = us;
            std::printf(",c%u=%.2f", b, us);
        }
        std::printf("\n");
        std::fflush(stdout);
        return durs;
    };

    auto run_aic_mask = [&](const char* step, const std::string& name, uint32_t mask, const std::string& desc) {
        const uint32_t nc = popcnt32(mask);
        BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
        a.placement_mode = static_cast<uint32_t>(PlacementMode::kSpreadSub0);
        a.sub_mode = 20u;
        a.dut_cores = nc;
        a.delay_us = mask;
        a.l2_read_mode = 0u;
        a.cold_l2 = 1u;
        const auto ts = ctx.run_trials(a, 1, trials, true);
        print_csv_row(step, name, nc, desc, 1u, ProbeKind::kNone, 0u, ts, 0.0);
        std::printf("#PERCORE,%s", name.c_str());
        for (uint32_t b = 0u; b < 32u; ++b) {
            if (((mask >> b) & 1u) == 0u) continue;
            const auto& s = ctx.last_aic[b];
            std::printf(",c%u=%.2f", b, static_cast<double>(s.dur_cycles) / kCyclesPerUs);
        }
        std::printf("\n");
        std::fflush(stdout);
    };

    struct DieFit {
        int pg_a = -1, pg_b = -1, best_match = -1;
        uint32_t slow_mask = 0u;
        std::vector<std::vector<uint32_t>> vrings;
    };
    auto fit_die = [](const std::array<double, 32>& durs, uint32_t die_id) -> DieFit {
        const uint32_t base = die_id * 16u;
        DieFit f;
        for (uint32_t i = 0u; i < 16u; ++i) {
            if (durs[base + i] > 21.5) f.slow_mask |= (1u << i);
        }
        static constexpr int kPhys[6][3] = {
            {0, 2, 4}, {1, 3, 5}, {6, 8, 10}, {7, 9, 11}, {12, 14, 16}, {13, 15, 17}
        };
        for (int a = 0; a < 18; ++a) {
            for (int b = a + 1; b < 18; ++b) {
                int p2l[18], cur = 0;
                for (int p = 0; p < 18; ++p) p2l[p] = (p == a || p == b) ? -1 : cur++;
                uint32_t pred_slow = 0u;
                std::vector<std::vector<uint32_t>> cand_vr(6);
                for (int v = 0; v < 6; ++v) {
                    for (int r = 0; r < 3; ++r) {
                        int lid = p2l[kPhys[v][r]];
                        if (lid >= 0) cand_vr[v].push_back(base + static_cast<uint32_t>(lid));
                    }
                    if (cand_vr[v].size() == 3u) {
                        pred_slow |= (1u << (cand_vr[v][0] - base));
                        pred_slow |= (1u << (cand_vr[v][2] - base));
                    }
                }
                int match = 0;
                for (uint32_t i = 0u; i < 16u; ++i) {
                    if (((pred_slow >> i) & 1u) == ((f.slow_mask >> i) & 1u)) ++match;
                }
                if (match > f.best_match) {
                    f.best_match = match; f.pg_a = a; f.pg_b = b; f.vrings = std::move(cand_vr);
                }
            }
        }
        std::printf("#FIT,DDie%u,best_match=%d/16,pg=(P%d,P%d),slow_mask=0x%04x",
                    die_id, f.best_match, f.pg_a, f.pg_b, f.slow_mask);
        for (int v = 0; v < 6; ++v) {
            std::printf(",V%d=[", v);
            for (size_t j = 0; j < f.vrings[v].size(); ++j) std::printf("%s%u", j ? "," : "", f.vrings[v][j]);
            std::printf("]");
        }
        std::printf("\n");
        std::fflush(stdout);
        return f;
    };

    const auto d0_durs = run_aiv_mask("Step0e_Base", "e_aiv16_d0", 0x0000FFFFu, "AIV16_DDie0");
    const auto d1_durs = run_aiv_mask("Step0e_Base", "e_aiv16_d1", 0xFFFF0000u, "AIV16_DDie1");
    const DieFit fit[2] = { fit_die(d0_durs, 0u), fit_die(d1_durs, 1u) };

    uint32_t mask12_r01[2] = {0u, 0u};
    uint32_t mask12_r02[2] = {0u, 0u};
    uint32_t mask13_add1[2] = {0u, 0u};

    for (uint32_t d = 0u; d < 2u; ++d) {
        const std::string dp = "e_d" + std::to_string(d) + "_";
        std::vector<int> v3_list, v2_list;
        for (int v = 0; v < 6; ++v) {
            if (fit[d].vrings[v].size() == 3u) v3_list.push_back(v);
            else if (fit[d].vrings[v].size() == 2u) v2_list.push_back(v);
        }

        // 1) Exhaustive isolated 3-core test on EVERY 3-core VRING (all 4 on DDie0 + all 4 on DDie1 = 8/8!)
        for (int v : v3_list) {
            const auto& vr = fit[d].vrings[v];
            const uint32_t m = (1u << vr[0]) | (1u << vr[1]) | (1u << vr[2]);
            const std::string tag = "V" + std::to_string(v) + "_" + std::to_string(vr[0]) + "_" +
                                    std::to_string(vr[1]) + "_" + std::to_string(vr[2]);
            (void)run_aiv_mask("Step0e_AllV3", dp + "v" + std::to_string(v) + "_3c_aiv", m, "AIV_3c_" + tag);
            if (d == 0u) {
                run_aic_mask("Step0e_AllV3_AIC", dp + "v" + std::to_string(v) + "_3c_aic", m, "AIC_3c_" + tag);
            }
        }

        // 2) Cross-ring swap negative controls across all 3-core VRING pairs (V0<->V1, V2<->V3, V0<->V2)
        if (v3_list.size() >= 4u) {
            const auto& a = fit[d].vrings[v3_list[0]];
            const auto& b = fit[d].vrings[v3_list[1]];
            const auto& c = fit[d].vrings[v3_list[2]];
            const auto& e = fit[d].vrings[v3_list[3]];
            (void)run_aiv_mask("Step0e_CrossNeg", dp + "swap_vA_vB",
                               (1u << a[0]) | (1u << b[1]) | (1u << a[2]), "Swap_V0_V1");
            (void)run_aiv_mask("Step0e_CrossNeg", dp + "swap_vC_vD",
                               (1u << c[0]) | (1u << e[1]) | (1u << c[2]), "Swap_V2_V3");
            (void)run_aiv_mask("Step0e_CrossNeg", dp + "swap_vA_vC",
                               (1u << a[0]) | (1u << c[1]) | (1u << a[2]), "Swap_V0_V2");
            if (d == 0u) {
                // All 3 two-core pairs of V0: {r0,r1}, {r1,r2}, {r0,r2}
                (void)run_aiv_mask("Step0e_PairsV0", dp + "v0_pair_r0r1", (1u << a[0]) | (1u << a[1]), "V0_r0_r1");
                (void)run_aiv_mask("Step0e_PairsV0", dp + "v0_pair_r1r2", (1u << a[1]) | (1u << a[2]), "V0_r1_r2");
                (void)run_aiv_mask("Step0e_PairsV0", dp + "v0_pair_r0r2", (1u << a[0]) | (1u << a[2]), "V0_r0_r2");
            }
        }

        // 3) Exhaustive 2-core PG-ring negative controls (prove V4 & V5 have ONLY 2 cores and never saturate with any 3rd core)
        if (v2_list.size() >= 2u && v3_list.size() >= 3u) {
            const auto& u0 = fit[d].vrings[v2_list[0]];
            const auto& u1 = fit[d].vrings[v2_list[1]];
            const uint32_t m_u0 = (1u << u0[0]) | (1u << u0[1]);
            const uint32_t m_u1 = (1u << u1[0]) | (1u << u1[1]);
            (void)run_aiv_mask("Step0e_V2Neg", dp + "v2A_plus_v2B0", m_u0 | (1u << u1[0]), "2cRingA+RingB0");
            (void)run_aiv_mask("Step0e_V2Neg", dp + "v2B_plus_v2A0", m_u1 | (1u << u0[0]), "2cRingB+RingA0");
            (void)run_aiv_mask("Step0e_V2Neg", dp + "v2A_plus_v3A0", m_u0 | (1u << fit[d].vrings[v3_list[0]][0]), "2cRingA+V0_0");
            (void)run_aiv_mask("Step0e_V2Neg", dp + "v2A_plus_v3C0", m_u0 | (1u << fit[d].vrings[v3_list[2]][0]), "2cRingA+V2_0");
            (void)run_aiv_mask("Step0e_V2Neg", dp + "v2A_plus_v2B_all4", m_u0 | m_u1, "Both2cRings_4c");
        }

        // 4) Build 12-core (exact 2 cores on EVERY one of 6 VRINGs) vs 13-core (pigeonhole forces 1 VRING to 3 cores!)
        for (int v = 0; v < 6; ++v) {
            const auto& vr = fit[d].vrings[v];
            if (vr.size() == 3u) {
                mask12_r01[d] |= (1u << vr[0]) | (1u << vr[1]);
                mask12_r02[d] |= (1u << vr[0]) | (1u << vr[2]);
            } else if (vr.size() == 2u) {
                mask12_r01[d] |= (1u << vr[0]) | (1u << vr[1]);
                mask12_r02[d] |= (1u << vr[0]) | (1u << vr[1]);
            }
        }
        if (!v3_list.empty()) {
            mask13_add1[d] = mask12_r01[d] | (1u << fit[d].vrings[v3_list[0]][2]);
        }
        (void)run_aiv_mask("Step0e_Pigeon", dp + "12c_2perring_r01", mask12_r01[d], "12c_6x2_r0r1");
        (void)run_aiv_mask("Step0e_Pigeon", dp + "12c_2perring_r02", mask12_r02[d], "12c_6x2_r0r2_Slows");
        (void)run_aiv_mask("Step0e_Pigeon", dp + "13c_pigeon_1ring3", mask13_add1[d], "13c_Pigeonhole_1V3");
    }

    // 5) Whole-chip Pigeonhole Cliff: 24 cores (12 VRINGs x 2) vs 25 cores (1 VRING hits 3) vs 32 cores (AIV & AIC!)
    const uint32_t m24_r01 = mask12_r01[0] | mask12_r01[1];
    const uint32_t m24_r02 = mask12_r02[0] | mask12_r02[1];
    const uint32_t m25_p1  = mask13_add1[0] | mask12_r01[1];
    (void)run_aiv_mask("Step0e_WholeChip", "e_aiv24_12x2_r01",  m24_r01,      "AIV24_12x2_r0r1");
    (void)run_aiv_mask("Step0e_WholeChip", "e_aiv24_12x2_r02",  m24_r02,      "AIV24_12x2_r0r2");
    (void)run_aiv_mask("Step0e_WholeChip", "e_aiv25_pigeon1",   m25_p1,       "AIV25_Pigeonhole");
    (void)run_aiv_mask("Step0e_WholeChip", "e_aiv32_all",       0xFFFFFFFFu,  "AIV32_All");
    run_aic_mask("Step0e_WholeChip",       "e_aic24_12x2_r01",  m24_r01,      "AIC24_12x2_r0r1");
    run_aic_mask("Step0e_WholeChip",       "e_aic25_pigeon1",   m25_p1,       "AIC25_Pigeonhole");
    run_aic_mask("Step0e_WholeChip",       "e_aic32_all",       0xFFFFFFFFu,  "AIC32_All");
}

void run_step0w1(BenchContext& ctx, int trials) {
    // =========================================================================
    // Module A (Item 1): NORMAL_PERSISTENT (2) way watermark + Hidden 4-bit L2 modes
    // =========================================================================
    // A1: Persistent watermark on DDie 0 (16 AIV, 32 KiB chunks)
    {
        const uint32_t pmibs[] = {8u, 16u, 24u, 32u, 48u, 64u};
        struct PCfg { const char* tag; uint32_t m1; uint32_t m2; uint32_t m3; };
        const PCfg pcfgs[] = {
            {"Pers2_FlushFV", 2u, 0u, 1u},
            {"Pers2_FlushLV", 2u, 1u, 1u},
            {"CtrlLV_FlushFV",1u, 0u, 1u},
            {"L2Hit_NoFlush", 1u, 15u,1u},
            {"HBM_Floor",     1u, 15u,6u},
        };
        for (uint32_t mib : pmibs) {
            for (const auto& pc : pcfgs) {
                BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
                a.placement_mode = static_cast<uint32_t>(PlacementMode::kSpreadSub0);
                a.sub_mode = 22u;
                a.dut_cores = 16u;
                a.delay_us = 0u | (pc.m1 << 4u) | (pc.m2 << 8u) | (pc.m3 << 12u);
                a.sweep_bytes = static_cast<uint64_t>(mib) * 1024ull * 1024ull;
                a.cold_l2 = 1u;
                const auto ts = ctx.run_trials(a, 1, trials, false);
                print_csv_row("Step0w1_Pers", std::string(pc.tag) + "_" + std::to_string(mib) + "M",
                              16u, pc.tag, 1u, ProbeKind::kNone, 0u, ts, 0.0);
            }
        }
    }

    // A2: Hidden Write-Back-Home (WBH 8/9/10) vs NORMAL_LV (1) vs WT_SHARE (12) on 32 MiB
    {
        struct WbhCfg { const char* name; uint32_t st_raw; };
        const WbhCfg cfgs[] = {
            {"st1_NORM_LV", 1u},
            {"st8_WBH_FV",  8u},
            {"st9_WBH_LV",  9u},
            {"st12_WTS_FV", 12u},
        };
        for (const auto& wc : cfgs) {
            for (uint32_t cd : {0u, 1u}) {
                BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
                a.placement_mode = static_cast<uint32_t>(PlacementMode::kSpreadSub0);
                a.sub_mode = 22u;
                a.dut_cores = 16u;
                a.delay_us = 1u | (wc.st_raw << 4u) | (cd << 8u);
                a.sweep_bytes = 32ull * 1024ull * 1024ull;
                a.cold_l2 = 1u;
                const auto ts = ctx.run_trials(a, 1, trials, false);
                print_csv_row("Step0w1_WBH", std::string(wc.name) + (cd ? "_R_DDie1" : "_R_DDie0"),
                              16u, cd ? "DDie0W->DDie1R" : "DDie0W->DDie0R", 1u, ProbeKind::kNone, 0u, ts, 0.0);
            }
        }
    }

    // A3: Hidden Inter-Domain-Share (IDS 8/9) & EXCLUSIVE (12/13) read vs NORMAL_LV (1) on 32 MiB
    {
        struct IdsCfg { const char* name; uint32_t ld_raw; };
        const IdsCfg cfgs[] = {
            {"ld1_NORM_LV",  1u},
            {"ld8_IDS_FV",   8u},
            {"ld9_IDS_LV",   9u},
            {"ld12_EXCL_FV", 12u},
            {"ld13_EXCL_LV", 13u},
        };
        for (const auto& ic : cfgs) {
            for (uint32_t cd : {0u, 1u}) {
                BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
                a.placement_mode = static_cast<uint32_t>(PlacementMode::kSpreadSub0);
                a.sub_mode = 22u;
                a.dut_cores = 16u;
                a.delay_us = 2u | (ic.ld_raw << 4u) | (cd << 8u);
                a.sweep_bytes = 32ull * 1024ull * 1024ull;
                a.cold_l2 = 1u;
                const auto ts = ctx.run_trials(a, 1, trials, false);
                print_csv_row("Step0w1_IDS", std::string(ic.name) + (cd ? "_R_DDie1" : "_R_DDie0"),
                              16u, cd ? "DDie0R->DDie1R" : "DDie0R->DDie0R", 1u, ProbeKind::kNone, 0u, ts, 0.0);
            }
        }
    }

    // A4: Overwriting existing 32 MiB dirty L2: NORMAL_LV (1) vs NOTALLOC_CI (4) vs PW (5) vs PI (6) vs WTS (12)
    {
        struct OvCfg { const char* name; uint32_t st_raw; };
        const OvCfg cfgs[] = {
            {"ov1_NORM_LV",    1u},
            {"ov4_NOTALLOC_CI",4u},
            {"ov5_NOTALLOC_PW",5u},
            {"ov6_NOTALLOC_PI",6u},
            {"ov12_WTS_FV",    12u},
        };
        for (const auto& oc : cfgs) {
            BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
            a.placement_mode = static_cast<uint32_t>(PlacementMode::kSpreadSub0);
            a.sub_mode = 22u;
            a.dut_cores = 16u;
            a.delay_us = 3u | (oc.st_raw << 4u);
            a.sweep_bytes = 32ull * 1024ull * 1024ull;
            a.cold_l2 = 1u;
            const auto ts = ctx.run_trials(a, 1, trials, false);
            print_csv_row("Step0w1_OverW", oc.name, 16u, "Dirty32M_Overwrite", 1u, ProbeKind::kNone, 0u, ts, 0.0);
        }
    }

    // =========================================================================
    // Module B (Item 3): 950DT CMO Preload (aclrtCmoAsync + ACL_RT_CMO_TYPE_PREFETCH)
    // =========================================================================
    {
        auto run_cmo_case = [&](const char* grp, const std::string& name, bool do_cmo,
                                uint32_t op, uint32_t die_sel, uint32_t raw_ld, uint32_t passes,
                                uint32_t mib, const char* tag) {
            const uint64_t sz = static_cast<uint64_t>(mib) * 1024ull * 1024ull;
            BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
            a.placement_mode = static_cast<uint32_t>(PlacementMode::kSpreadSub0);
            a.sub_mode = 23u;
            a.dut_cores = (op == 1u) ? 16u : ((die_sel == 2u) ? 32u : 16u);
            a.delay_us = (op & 0xFu) | ((die_sel & 0xFu) << 4u) | ((raw_ld & 0xFu) << 8u) | ((passes & 0xFu) << 12u);
            a.sweep_bytes = sz;
            a.cold_l2 = 0u;  // manual flush + optional CMO before each trial!

            std::vector<WorkerOutSlot> h_aiv(kMaxAIVCores);
            BenchSyncCtrl zero_ctrl{};
            std::vector<double> wall_us, skew_us, bw_gbps, aux_a, aux_b;
            uint64_t bytes_tot = 0ull;
            for (int r = 0; r < 1 + trials; ++r) {
                ctx.flush_l2();
                if (do_cmo) {
#if HAS_ACLRT_CMO
                    const aclError crc = aclrtCmoAsync(ctx.d_int_b, static_cast<size_t>(sz), ACL_RT_CMO_TYPE_PREFETCH, ctx.stream);
                    if (crc != ACL_SUCCESS) {
                        std::printf("#CMO_ERR,%s,rc=%d\n", name.c_str(), static_cast<int>(crc));
                        std::fflush(stdout);
                        return;
                    }
                    CHECK_ACL(aclrtSynchronizeStream(ctx.stream));
#else
                    std::printf("#CMO_UNSUPPORTED,%s\n", name.c_str());
                    return;
#endif
                }
                CHECK_ACL(aclrtMemcpy(ctx.d_ctrl, sizeof(BenchSyncCtrl), &zero_ctrl, sizeof(BenchSyncCtrl), ACL_MEMCPY_HOST_TO_DEVICE));
                CHECK_ACL(aclrtMemset(ctx.d_aiv_out, kMaxAIVCores * sizeof(WorkerOutSlot), 0, kMaxAIVCores * sizeof(WorkerOutSlot)));
                CHECK_ACL(aclrtMemcpy(ctx.d_args, sizeof(BenchArgs), &a, sizeof(BenchArgs), ACL_MEMCPY_HOST_TO_DEVICE));
                struct { void* p; } kargs{ctx.d_args};
                CHECK_ACL(aclrtLaunchKernelWithHostArgs(ctx.fn_bench, kMaxAICores, ctx.stream, nullptr, &kargs, sizeof(kargs), nullptr, 0));
                CHECK_ACL(aclrtSynchronizeStream(ctx.stream));
                if (r == 0) continue;
                CHECK_ACL(aclrtMemcpy(h_aiv.data(), kMaxAIVCores * sizeof(WorkerOutSlot), ctx.d_aiv_out, kMaxAIVCores * sizeof(WorkerOutSlot), ACL_MEMCPY_DEVICE_TO_HOST));
                uint64_t min_d = ~0ull, max_d = 0ull, s_b = 0ull, max_a = 0ull, max_b = 0ull;
                for (const auto& s : h_aiv) {
                    if (s.role != 1u) continue;
                    if (s.dur_cycles < min_d) min_d = s.dur_cycles;
                    if (s.dur_cycles > max_d) max_d = s.dur_cycles;
                    s_b += s.bytes_moved;
                    if (s.aux_cycles_a > max_a) max_a = s.aux_cycles_a;
                    if (s.aux_cycles_b > max_b) max_b = s.aux_cycles_b;
                }
                const double w = static_cast<double>(max_d) / kCyclesPerUs;
                wall_us.push_back(w);
                skew_us.push_back(static_cast<double>(max_d - min_d) / kCyclesPerUs);
                bw_gbps.push_back(w > 0.0 ? (static_cast<double>(s_b) / (w * 1e3)) : 0.0);
                aux_a.push_back(static_cast<double>(max_a) / kCyclesPerUs);
                aux_b.push_back(static_cast<double>(max_b) / kCyclesPerUs);
                bytes_tot = s_b;
            }
            TrialStats ts;
            ts.dut_p50_us = percentile(wall_us, 0.50);
            ts.dut_p95_us = percentile(wall_us, 0.95);
            ts.dut_max_us = percentile(wall_us, 1.00);
            ts.core_skew_us = percentile(skew_us, 0.50);
            ts.dut_bw_gbps = percentile(bw_gbps, 0.50);
            ts.aux_a_p50 = percentile(aux_a, 0.50);
            ts.aux_b_p50 = percentile(aux_b, 0.50);
            ts.dut_bytes_total = bytes_tot;
            print_csv_row(grp, name, a.dut_cores, tag, 1u, ProbeKind::kNone, (op == 1u) ? 16u : 0u, ts, 0.0);
        };

        // B1: Where does CMO preload land? (32 MiB -> DDie0 16c vs DDie1 16c vs Both 32c)
        run_cmo_case("Step0w1_CMO", "cmo32M_nocmo_d0_KEEP", false, 0u, 0u, 4u, 1u, 32u, "NoCMO_D0_KEEP");
        run_cmo_case("Step0w1_CMO", "cmo32M_cmo_d0_KEEP",   true,  0u, 0u, 4u, 1u, 32u, "CMO_D0_KEEP");
        run_cmo_case("Step0w1_CMO", "cmo32M_cmo_d1_KEEP",   true,  0u, 1u, 4u, 1u, 32u, "CMO_D1_KEEP");
        run_cmo_case("Step0w1_CMO", "cmo32M_cmo_d0_LV",     true,  0u, 0u, 1u, 1u, 32u, "CMO_D0_LV");
        run_cmo_case("Step0w1_CMO", "cmo32M_cmo_d0_DROP",   true,  0u, 0u, 6u, 1u, 32u, "CMO_D0_DROP");

        // B2: Whole-chip 32-AIV CMO one-shot vs 2-pass across 64 / 96 / 112 / 128 MiB
        for (uint32_t mib : {64u, 96u, 112u, 128u}) {
            const std::string ms = std::to_string(mib) + "M";
            run_cmo_case("Step0w1_CMO", "cmo" + ms + "_nocmo_32c_LV_1p",  false, 0u, 2u, 1u, 1u, mib, "NoCMO_32c_LV_1p");
            run_cmo_case("Step0w1_CMO", "cmo" + ms + "_cmo_32c_LV_1p",    true,  0u, 2u, 1u, 1u, mib, "CMO_32c_LV_1p");
            run_cmo_case("Step0w1_CMO", "cmo" + ms + "_cmo_32c_KEEP_1p",  true,  0u, 2u, 4u, 1u, mib, "CMO_32c_KEEP_1p");
            run_cmo_case("Step0w1_CMO", "cmo" + ms + "_cmo_32c_DROP_1p",  true,  0u, 2u, 6u, 1u, mib, "CMO_32c_DROP_1p");
        }
        // 2-pass multi-reuse on 64M & 96M
        for (uint32_t mib : {64u, 96u}) {
            const std::string ms = std::to_string(mib) + "M";
            run_cmo_case("Step0w1_CMO", "cmo" + ms + "_cmo_32c_LV_2p",    true,  0u, 2u, 1u, 2u, mib, "CMO_32c_LV_2p");
            run_cmo_case("Step0w1_CMO", "cmo" + ms + "_cmo_32c_KEEP_2p",  true,  0u, 2u, 4u, 2u, mib, "CMO_32c_KEEP_2p");
            run_cmo_case("Step0w1_CMO", "cmo" + ms + "_cmo_32c_DROP_2p",  true,  0u, 2u, 6u, 2u, mib, "CMO_32c_DROP_2p");
        }
        // B3: Concurrent Read-B (96 MiB) + Write-C (48 MiB) GMM+CMO contention (one-shot & 2-pass)
        for (uint32_t passes : {1u, 2u}) {
            const std::string ps = std::to_string(passes) + "p";
            run_cmo_case("Step0w1_CMO_GMM", "gmm96M_nocmo_LV_" + ps,  false, 1u, 2u, 1u, passes, 96u, "GMM_NoCMO_LV");
            run_cmo_case("Step0w1_CMO_GMM", "gmm96M_cmo_FV_" + ps,    true,  1u, 2u, 0u, passes, 96u, "GMM_CMO_FV");
            run_cmo_case("Step0w1_CMO_GMM", "gmm96M_cmo_LV_" + ps,    true,  1u, 2u, 1u, passes, 96u, "GMM_CMO_LV");
            run_cmo_case("Step0w1_CMO_GMM", "gmm96M_cmo_KEEP_" + ps,  true,  1u, 2u, 4u, passes, 96u, "GMM_CMO_KEEP");
            run_cmo_case("Step0w1_CMO_GMM", "gmm96M_cmo_DROP_" + ps,  true,  1u, 2u, 6u, passes, 96u, "GMM_CMO_DROP");
        }
    }

    // =========================================================================
    // Module C (Item 4): Cross-Die Write Ping-Pong & 128 B Sector vs 512 B Line False Sharing
    // =========================================================================
    {
        const uint64_t offs[] = {0ull, 64ull, 128ull, 256ull, 512ull, 4096ull};
        for (uint32_t same_die : {0u, 1u}) {
            for (uint32_t multi16 : {0u, 1u}) {
                for (uint64_t off : offs) {
                    BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
                    a.placement_mode = static_cast<uint32_t>(PlacementMode::kSpreadSub0);
                    a.sub_mode = 24u;
                    a.dut_cores = multi16 ? 16u : 2u;
                    a.delay_us = (same_die & 1u) | ((multi16 & 1u) << 1u);
                    a.sweep_bytes = off;
                    a.iters = 4096u;
                    a.cold_l2 = 0u;
                    const auto ts = ctx.run_trials(a, 1, trials, false);
                    const std::string tag = std::string(same_die ? "SameDie_" : "CrossDie_") +
                                            (multi16 ? "16c" : "2c") + "_off" + std::to_string(off) + "B";
                    print_csv_row("Step0w1_PingPong", tag, a.dut_cores, tag, 0u, ProbeKind::kNone, 0u, ts, 0.0);
                }
            }
        }
    }

    // =========================================================================
    // Module D1 (Item 5a): Partial-Line / Unaligned Cold Write RMW (32 AIV, 16,000 lines/core)
    // =========================================================================
    {
        struct RmwCfg { const char* name; uint32_t burst; uint32_t stride; uint32_t misalign; StoreMode sm; };
        const RmwCfg cfgs[] = {
            {"rmw_L2LV_512B_al0",    512u, 512u, 0u,  StoreMode::kNormalLastVictim},
            {"rmw_L2LV_512B_mis32",  512u, 512u, 32u, StoreMode::kNormalLastVictim},
            {"rmw_L2LV_256B_s512",   256u, 512u, 0u,  StoreMode::kNormalLastVictim},
            {"rmw_L2LV_128B_s512",   128u, 512u, 0u,  StoreMode::kNormalLastVictim},
            {"rmw_L2LV_64B_s512",     64u, 512u, 0u,  StoreMode::kNormalLastVictim},
            {"rmw_L2LV_32B_s512",     32u, 512u, 0u,  StoreMode::kNormalLastVictim},
            {"rmw_HBM_512B_al0",     512u, 512u, 0u,  StoreMode::kNotAllocClean},
            {"rmw_HBM_512B_mis32",   512u, 512u, 32u, StoreMode::kNotAllocClean},
            {"rmw_HBM_256B_s512",    256u, 512u, 0u,  StoreMode::kNotAllocClean},
            {"rmw_HBM_128B_s512",    128u, 512u, 0u,  StoreMode::kNotAllocClean},
            {"rmw_HBM_64B_s512",      64u, 512u, 0u,  StoreMode::kNotAllocClean},
            {"rmw_HBM_32B_s512",      32u, 512u, 0u,  StoreMode::kNotAllocClean},
        };
        for (const auto& rc : cfgs) {
            BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
            a.placement_mode = static_cast<uint32_t>(PlacementMode::kSpreadSub0);
            a.sub_mode = 25u;
            a.dut_cores = 32u;
            a.delay_us = 0u | ((rc.stride & 0xFFFFu) << 4u) | ((rc.misalign & 0xFFu) << 20u);
            a.iters = rc.burst;
            a.store_mode = static_cast<uint32_t>(rc.sm);
            a.cold_l2 = 1u;
            const auto ts = ctx.run_trials(a, 1, trials, false);
            print_csv_row("Step0w1_RMW", rc.name, 32u, rc.name, 1u, ProbeKind::kNone, 0u, ts, 0.0);
        }
    }

    // =========================================================================
    // Module D2 (Item 5b): ATOM.G vs RED.G & Same-Address vs Scattered Multi-Address Atomics
    // =========================================================================
    {
        struct AtCfg { const char* name; uint32_t nc; uint32_t kind; uint32_t ops; };
        const AtCfg cfgs[] = {
            {"sc_ATOM_same_1c",    1u,  0u, 256u},
            {"sc_RED_same_1c",     1u,  1u, 256u},
            {"sc_ATOM_same_16c",  16u,  0u, 128u},
            {"sc_RED_same_16c",   16u,  1u, 128u},
            {"sc_ATOM_same_32c",  32u,  0u, 128u},
            {"sc_RED_same_32c",   32u,  1u, 128u},
            {"sc_ATOM_scat_1c",    1u,  2u, 256u},
            {"sc_RED_scat_1c",     1u,  3u, 256u},
            {"sc_ATOM_scat_32c",  32u,  2u, 256u},
            {"sc_RED_scat_32c",   32u,  3u, 256u},
            {"simt_ATOM_scat_32c",32u,  4u, 128u},
            {"simt_RED_scat_32c", 32u,  5u, 128u},
            {"simt_ATOM_same_32c",32u,  6u,   4u},
            {"simt_RED_same_32c", 32u,  7u,   4u},
        };
        for (const auto& ac : cfgs) {
            BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
            a.placement_mode = static_cast<uint32_t>(PlacementMode::kSpreadSub0);
            a.sub_mode = 25u;
            a.dut_cores = ac.nc;
            a.delay_us = 1u | ((ac.kind & 0xFu) << 4u);
            a.iters = ac.ops;
            a.cold_l2 = 0u;
            const auto ts = ctx.run_trials(a, 1, trials, false);
            print_csv_row("Step0w1_Atom", ac.name, ac.nc, ac.name, 0u, ProbeKind::kNone, 0u, ts, 0.0);
        }
    }
}

void run_step0pmu(BenchContext& ctx) {
    // 1-trial, 0-warmup surgical cases for msprof --aic-metrics=L2Cache / Memory PMU attribution:
    //   Group A: Cold write 32-AIV Contig (32M & 192M) + 16-AIV D0 (96M): L2First vs L2Last vs NotAlloc!
    //   Group B: 64 MiB DDie0 L2 capacity: AIV 1D vs AIV ColStrip R vs AIV ColStrip W vs AIC Fixpipe W!
    //   Group C: Hidden WBH (9) vs NORM_LV (1) on 32M DDie0->DDie1!
    int idx = 0;
    auto run_one = [&](const char* name, BenchArgs a, bool is_aic) {
        std::printf("#PMU_CASE,%d,%s\n", idx++, name);
        std::fflush(stdout);
        const auto ts = ctx.run_trials(a, 0, 1, is_aic);
        print_csv_row("Step0pmu", name, a.dut_cores, name, a.cold_l2, ProbeKind::kNone, 0u, ts, 0.0);
    };

    // Group A: Cold write L2First vs L2Last vs NotAlloc
    struct CW { const char* name; uint32_t nc; uint32_t mib; StoreMode sm; };
    const CW cws[] = {
        {"cw32_32M_L2First",  32u,  32u, StoreMode::kNormalFirstVictim},
        {"cw32_32M_L2Last",   32u,  32u, StoreMode::kNormalLastVictim},
        {"cw32_32M_NotAlloc", 32u,  32u, StoreMode::kNotAllocClean},
        {"cw32_192M_L2First", 32u, 192u, StoreMode::kNormalFirstVictim},
        {"cw32_192M_L2Last",  32u, 192u, StoreMode::kNormalLastVictim},
        {"cw16_96M_L2First",  16u,  96u, StoreMode::kNormalFirstVictim},
        {"cw16_96M_L2Last",   16u,  96u, StoreMode::kNormalLastVictim},
    };
    for (const auto& c : cws) {
        BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0b_L2CapSweep);
        a.placement_mode = static_cast<uint32_t>(PlacementMode::kSpreadSub0);
        a.dut_cores = c.nc;
        a.sub_mode = 1u;
        a.same_addr = 1u;
        a.store_mode = static_cast<uint32_t>(c.sm);
        a.sweep_bytes = static_cast<uint64_t>(c.mib) * 1024ull * 1024ull;
        a.cold_l2 = 1u;
        run_one(c.name, a, false);
    }

    // Group B: 64 MiB DDie0 AIV 1D vs ColStrip R vs ColStrip W vs AIC Fixpipe
    struct FC { const char* name; uint32_t prod; uint32_t cons; uint32_t mib; };
    const FC fcs[] = {
        {"f_aiv1d_64M",      0u, 0u, 64u},
        {"f_colR_48M",       2u, 0u, 48u},
        {"f_colR_64M",       2u, 0u, 64u},
        {"f_colW_48M",       3u, 0u, 48u},
        {"f_colW_64M",       3u, 0u, 64u},
        {"f_fixW_64M",       8u, 0u, 64u},
    };
    for (const auto& f : fcs) {
        BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
        a.placement_mode = static_cast<uint32_t>(PlacementMode::kSpreadSub0);
        a.sub_mode = 21u;
        a.dut_cores = 16u;
        a.delay_us = (f.prod & 0xFu) | ((f.cons & 0xFu) << 4u);
        a.store_mode = static_cast<uint32_t>(StoreMode::kNormalLastVictim);
        a.l2_read_mode = 0u;
        a.sweep_bytes = static_cast<uint64_t>(f.mib) * 1024ull * 1024ull;
        a.cold_l2 = 1u;
        run_one(f.name, a, false);
    }
}

void run_step0audit(BenchContext& ctx) {
    // Audit verification:
    //   1) Cold write L2First vs L2Last vs NotAlloc (for soc_pmu + l2_cache + op_summary raw counters)
    //   2) WBH (9) vs NORM_LV (1) and IDS (9) vs NORM_LV (1) on 32 MiB DDie0/DDie1 (for exact L2 PMU landing!)
    //   3) Standalone aclrtCmoAsync prefetch latency & effective BW (32 / 64 / 96 / 128 MiB)
    int idx = 0;
    auto run_one = [&](const char* name, BenchArgs a) {
        std::printf("#PMU_CASE,%d,%s\n", idx++, name);
        std::fflush(stdout);
        const auto ts = ctx.run_trials(a, 0, 1, false);
        print_csv_row("Step0audit", name, a.dut_cores, name, a.cold_l2, ProbeKind::kNone, 0u, ts, 0.0);
    };

    // 1) Cold write L2First vs L2Last vs NotAlloc
    struct CW { const char* name; uint32_t nc; uint32_t mib; StoreMode sm; };
    const CW cws[] = {
        {"cw32_32M_L2First",  32u,  32u, StoreMode::kNormalFirstVictim},
        {"cw32_32M_L2Last",   32u,  32u, StoreMode::kNormalLastVictim},
        {"cw32_32M_NotAlloc", 32u,  32u, StoreMode::kNotAllocClean},
        {"cw32_192M_L2First", 32u, 192u, StoreMode::kNormalFirstVictim},
        {"cw32_192M_L2Last",  32u, 192u, StoreMode::kNormalLastVictim},
        {"cw16_96M_L2First",  16u,  96u, StoreMode::kNormalFirstVictim},
        {"cw16_96M_L2Last",   16u,  96u, StoreMode::kNormalLastVictim},
    };
    for (const auto& c : cws) {
        BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0b_L2CapSweep);
        a.placement_mode = static_cast<uint32_t>(PlacementMode::kSpreadSub0);
        a.dut_cores = c.nc;
        a.sub_mode = 1u;
        a.same_addr = 1u;
        a.store_mode = static_cast<uint32_t>(c.sm);
        a.sweep_bytes = static_cast<uint64_t>(c.mib) * 1024ull * 1024ull;
        a.cold_l2 = 1u;
        run_one(c.name, a);
    }

    // 2) WBH (9) vs NORM_LV (1) and IDS (9) vs NORM_LV (1) on 32 MiB
    struct WI { const char* name; uint32_t op; uint32_t m1; uint32_t cd; };
    const WI wis[] = {
        {"wbh1_NORM_LV_R_D0", 1u, 1u, 0u},
        {"wbh1_NORM_LV_R_D1", 1u, 1u, 1u},
        {"wbh9_WBH_LV_R_D0",  1u, 9u, 0u},
        {"wbh9_WBH_LV_R_D1",  1u, 9u, 1u},
        {"ids1_NORM_LV_R_D0", 2u, 1u, 0u},
        {"ids1_NORM_LV_R_D1", 2u, 1u, 1u},
        {"ids9_IDS_LV_R_D0",  2u, 9u, 0u},
        {"ids9_IDS_LV_R_D1",  2u, 9u, 1u},
    };
    for (const auto& w : wis) {
        BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
        a.placement_mode = static_cast<uint32_t>(PlacementMode::kSpreadSub0);
        a.sub_mode = 22u;
        a.dut_cores = 16u;
        a.delay_us = w.op | (w.m1 << 4u) | (w.cd << 8u);
        a.sweep_bytes = 32ull * 1024ull * 1024ull;
        a.cold_l2 = 1u;
        run_one(w.name, a);
    }

    // 3) Standalone aclrtCmoAsync prefetch latency (host wall time, 5 trials median)
    using clk = std::chrono::steady_clock;
    auto measure_sync_us = [&]() -> double {
        std::vector<double> v;
        for (int i = 0; i < 7; ++i) {
            auto t0 = clk::now();
            CHECK_ACL(aclrtSynchronizeStream(ctx.stream));
            auto t1 = clk::now();
            if (i >= 2) v.push_back(std::chrono::duration<double, std::micro>(t1 - t0).count());
        }
        return percentile(v, 0.50);
    };
    const double sync_base = measure_sync_us();
    std::printf("#CMO_TIME,empty_sync_us=%.2f\n", sync_base);
    for (uint32_t mib : {32u, 64u, 96u, 128u}) {
        const size_t sz = static_cast<size_t>(mib) * 1024ull * 1024ull;
        std::vector<double> v;
        for (int i = 0; i < 6; ++i) {
            ctx.flush_l2();
            auto t0 = clk::now();
#if HAS_ACLRT_CMO
            const aclError rc = aclrtCmoAsync(ctx.d_int_b, sz, ACL_RT_CMO_TYPE_PREFETCH, ctx.stream);
#else
            const aclError rc = static_cast<aclError>(-1);
#endif
            CHECK_ACL(aclrtSynchronizeStream(ctx.stream));
            auto t1 = clk::now();
            if (rc != ACL_SUCCESS) {
                std::printf("#CMO_TIME,%uMiB,ERR=%d\n", mib, static_cast<int>(rc));
                break;
            }
            if (i >= 1) v.push_back(std::chrono::duration<double, std::micro>(t1 - t0).count());
        }
        if (!v.empty()) {
            const double p50 = percentile(v, 0.50);
            const double bw = (p50 > 0.0) ? (static_cast<double>(sz) / (p50 * 1e3)) : 0.0;
            std::printf("#CMO_TIME,%uMiB,p50_us=%.2f,bw_gbps=%.1f\n", mib, p50, bw);
        }
        std::fflush(stdout);
    }
}

void run_step0rev(BenchContext& ctx, int trials) {
    // =========================================================================
    // Module 1: MIX (block_idx, sub_id) uniqueness + clock sync + write data check
    // =========================================================================
    {
        BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
        a.placement_mode = static_cast<uint32_t>(PlacementMode::kSpreadSub0);
        a.sub_mode = 26u;
        a.delay_us = 0u;
        BenchSyncCtrl zero_ctrl{};
        std::vector<WorkerOutSlot> h_aiv(kMaxAIVCores), h_aic(kMaxAICores);
        CHECK_ACL(aclrtMemcpy(ctx.d_ctrl, sizeof(BenchSyncCtrl), &zero_ctrl, sizeof(BenchSyncCtrl), ACL_MEMCPY_HOST_TO_DEVICE));
        CHECK_ACL(aclrtMemset(ctx.d_aiv_out, kMaxAIVCores * sizeof(WorkerOutSlot), 0, kMaxAIVCores * sizeof(WorkerOutSlot)));
        CHECK_ACL(aclrtMemset(ctx.d_aic_out, kMaxAICores * sizeof(WorkerOutSlot), 0, kMaxAICores * sizeof(WorkerOutSlot)));
        CHECK_ACL(aclrtMemcpy(ctx.d_args, sizeof(BenchArgs), &a, sizeof(BenchArgs), ACL_MEMCPY_HOST_TO_DEVICE));
        struct { void* p; } kargs{ctx.d_args};
        CHECK_ACL(aclrtLaunchKernelWithHostArgs(ctx.fn_bench, kMaxAICores, ctx.stream, nullptr, &kargs, sizeof(kargs), nullptr, 0));
        CHECK_ACL(aclrtSynchronizeStream(ctx.stream));
        CHECK_ACL(aclrtMemcpy(h_aiv.data(), kMaxAIVCores * sizeof(WorkerOutSlot), ctx.d_aiv_out, kMaxAIVCores * sizeof(WorkerOutSlot), ACL_MEMCPY_DEVICE_TO_HOST));
        CHECK_ACL(aclrtMemcpy(h_aic.data(), kMaxAICores * sizeof(WorkerOutSlot), ctx.d_aic_out, kMaxAICores * sizeof(WorkerOutSlot), ACL_MEMCPY_DEVICE_TO_HOST));

        int aic_seen[32] = {}, aiv_seen[32][2] = {};
        int aic_cnt = 0, aiv_cnt = 0;
        uint64_t tmin = ~0ull, tmax = 0ull;
        for (const auto& s : h_aic) {
            if (s.role == 3u) {
                ++aic_cnt;
                if (s.aux_cycles_a < 32u) aic_seen[s.aux_cycles_a]++;
                if (s.t_start < tmin) tmin = s.t_start;
                if (s.t_start > tmax) tmax = s.t_start;
            }
        }
        for (const auto& s : h_aiv) {
            if (s.role == 1u) {
                ++aiv_cnt;
                if (s.aux_cycles_a < 32u && s.aux_cycles_b < 2u) aiv_seen[s.aux_cycles_a][s.aux_cycles_b]++;
                if (s.t_start < tmin) tmin = s.t_start;
                if (s.t_start > tmax) tmax = s.t_start;
            }
        }
        int aic_uniq = 0, aiv_uniq = 0;
        for (int b = 0; b < 32; ++b) {
            if (aic_seen[b] == 1) ++aic_uniq;
            if (aiv_seen[b][0] == 1) ++aiv_uniq;
            if (aiv_seen[b][1] == 1) ++aiv_uniq;
        }
        std::printf("#SANITY_MIX,aic_cnt=%d,aic_uniq=%d,aiv_cnt=%d,aiv_uniq=%d,sync_spread_ns=%llu,status=%s\n",
                    aic_cnt, aic_uniq, aiv_cnt, aiv_uniq,
                    static_cast<unsigned long long>(tmax - tmin),
                    (aic_cnt == 32 && aic_uniq == 32 && aiv_cnt == 64 && aiv_uniq == 64) ? "PASS" : "FAIL");
        std::fflush(stdout);
    }

    // =========================================================================
    // Module 2: Zero-cheat HBM Read/Write/Bidir Full Saturation + 2:1 Proof
    //   Exact per-trial accounting: picks median trial by tot_bw so r_bw + w_bw == tot_bw EXACTLY!
    // =========================================================================
    {
        std::printf("#REV_HBM_HDR,group,case_name,cores,ck_kb,st,tot_bw_gbps,r_bw_gbps,w_bw_gbps,r_share_pct,w_us,r_bytes,w_bytes,assert_ok\n");
        struct HbmCfg {
            const char* group;
            const char* name;
            uint32_t layout;   // 0=balanced fixed-role, 1=96c 2+1, 2=per-core MTE2+MTE3
            uint32_t ck_code;  // 0=32K, 1=48K, 2=64K, 3=128K(AIC only)
            uint32_t n_st;     // 2, 3, 4
            uint32_t r_rat;    // layout==2
            uint32_t w_rat;    // layout==2
            uint32_t ld_sel;   // 0=DROP, 1=KEEP
            uint32_t smode;    // layout==1
            uint32_t aic_r;
            uint32_t aic_w;
            uint32_t aiv_r;
            uint32_t aiv_w;
        };
        const HbmCfg cfgs[] = {
            // A) Pure Read & Pure Write legitimate saturation sweep (pipeline depth, chunk size, engine, KEEP vs DROP)
            {"RevHBM_SatR", "aiv32_R_2x64K_drop",    0u, 2u, 2u, 1u, 1u, 0u, 0u,  0u,  0u, 32u,  0u},
            {"RevHBM_SatR", "aiv32_R_3x64K_drop",    0u, 2u, 3u, 1u, 1u, 0u, 0u,  0u,  0u, 32u,  0u},
            {"RevHBM_SatR", "aiv32_R_3x64K_keep",    0u, 2u, 3u, 1u, 1u, 1u, 0u,  0u,  0u, 32u,  0u},
            {"RevHBM_SatR", "aiv32_R_4x48K_drop",    0u, 1u, 4u, 1u, 1u, 0u, 0u,  0u,  0u, 32u,  0u},
            {"RevHBM_SatR", "aiv64_R_3x64K_drop",    0u, 2u, 3u, 1u, 1u, 0u, 0u,  0u,  0u, 64u,  0u},
            {"RevHBM_SatR", "aic32_1D_R_2x64K",      0u, 2u, 2u, 1u, 1u, 0u, 0u, 32u,  0u,  0u,  0u},
            {"RevHBM_SatR", "aic32_1D_R_4x64K",      0u, 2u, 4u, 1u, 1u, 0u, 0u, 32u,  0u,  0u,  0u},
            {"RevHBM_SatR", "aic32_1D_R_4x128K",     0u, 3u, 4u, 1u, 1u, 0u, 0u, 32u,  0u,  0u,  0u},
            {"RevHBM_SatR", "mix64_aic32_aiv32_R",   0u, 2u, 3u, 1u, 1u, 0u, 0u, 32u,  0u, 32u,  0u},
            {"RevHBM_SatR", "mix96_all_R_3x64K",     1u, 2u, 3u, 1u, 1u, 0u, 4u, 32u,  0u, 64u,  0u},

            {"RevHBM_SatW", "aiv32_W_2x64K",         0u, 2u, 2u, 1u, 1u, 0u, 0u,  0u,  0u,  0u, 32u},
            {"RevHBM_SatW", "aiv32_W_4x64K",         0u, 2u, 4u, 1u, 1u, 0u, 0u,  0u,  0u,  0u, 32u},
            {"RevHBM_SatW", "aiv64_W_4x64K",         0u, 2u, 4u, 1u, 1u, 0u, 0u,  0u,  0u,  0u, 64u},
            {"RevHBM_SatW", "aic32_W_2x64K",         0u, 2u, 2u, 1u, 1u, 0u, 0u,  0u, 32u,  0u,  0u},
            {"RevHBM_SatW", "aic32_W_4x64K",         0u, 2u, 4u, 1u, 1u, 0u, 0u,  0u, 32u,  0u,  0u},
            {"RevHBM_SatW", "mix96_all_W_4x64K",     1u, 2u, 4u, 1u, 1u, 0u, 5u,  0u, 32u,  0u, 64u},

            // B) Full Die-Balanced Fixed-Role R:W Ratio Matrix at max legitimate depth (3x64K R / 4x64K W)
            {"RevHBM_AIV32", "aiv32_24R_8W_3to1",    0u, 2u, 3u, 1u, 1u, 0u, 0u,  0u,  0u, 24u,  8u},
            {"RevHBM_AIV32", "aiv32_21R_11W_2to1",   0u, 2u, 3u, 1u, 1u, 0u, 0u,  0u,  0u, 21u, 11u},
            {"RevHBM_AIV32", "aiv32_16R_16W_1to1",   0u, 2u, 3u, 1u, 1u, 0u, 0u,  0u,  0u, 16u, 16u},
            {"RevHBM_AIV32", "aiv32_11R_21W_1to2",   0u, 2u, 3u, 1u, 1u, 0u, 0u,  0u,  0u, 11u, 21u},
            {"RevHBM_AIV32", "aiv32_8R_24W_1to3",    0u, 2u, 3u, 1u, 1u, 0u, 0u,  0u,  0u,  8u, 24u},

            // C) 48 / 64 AIV Full-Core R:W Ratio Sweep (3x64K)
            {"RevHBM_AIV64", "aiv64_48R_16W_3to1",   0u, 2u, 3u, 1u, 1u, 0u, 0u,  0u,  0u, 48u, 16u},
            {"RevHBM_AIV64", "aiv48_32R_16W_2to1",   0u, 2u, 3u, 1u, 1u, 0u, 0u,  0u,  0u, 32u, 16u},
            {"RevHBM_AIV64", "aiv64_32R_32W_1to1",   0u, 2u, 3u, 1u, 1u, 0u, 0u,  0u,  0u, 32u, 32u},
            {"RevHBM_AIV64", "aiv48_16R_32W_1to2",   0u, 2u, 3u, 1u, 1u, 0u, 0u,  0u,  0u, 16u, 32u},
            {"RevHBM_AIV64", "aiv64_16R_48W_1to3",   0u, 2u, 3u, 1u, 1u, 0u, 0u,  0u,  0u, 16u, 48u},

            // D) 64c / 96c Heterogeneous AIC(1D)+AIV 2:1 vs 1:1 vs 1:2 (3x64K)
            {"RevHBM_Mix",   "mix64_aic32R_aiv32W",  0u, 2u, 3u, 1u, 1u, 0u, 0u, 32u,  0u,  0u, 32u},
            {"RevHBM_Mix",   "mix64_aiv32R_aic32W",  0u, 2u, 3u, 1u, 1u, 0u, 0u,  0u, 32u, 32u,  0u},
            {"RevHBM_Mix",   "mix96_2R1W_aicAivR",   1u, 2u, 3u, 1u, 1u, 0u, 0u, 32u,  0u, 32u, 32u},
            {"RevHBM_Mix",   "mix96_2R1W_2aivR_aicW",1u, 2u, 3u, 1u, 1u, 0u, 2u,  0u, 32u, 64u,  0u},
            {"RevHBM_Mix",   "mix96_1R2W_aicR_2aivW",1u, 2u, 3u, 1u, 1u, 0u, 1u, 32u,  0u,  0u, 64u},
            {"RevHBM_Mix",   "mix96_1R2W_aivR_aivAicW",1u,2u,3u, 1u, 1u, 0u, 3u,  0u, 32u, 32u, 32u},

            // E) Per-Core Concurrent MTE2+MTE3 (EVERY core does R+W simultaneously at controlled burst ratio!)
            {"RevHBM_PerCore", "pc32_3R1W_3x48K",    2u, 1u, 3u, 3u, 1u, 0u, 0u,  0u,  0u, 32u,  0u},
            {"RevHBM_PerCore", "pc32_2R1W_3x48K",    2u, 1u, 3u, 2u, 1u, 0u, 0u,  0u,  0u, 32u,  0u},
            {"RevHBM_PerCore", "pc32_1R1W_3x48K",    2u, 1u, 3u, 1u, 1u, 0u, 0u,  0u,  0u, 32u,  0u},
            {"RevHBM_PerCore", "pc32_1R2W_3x48K",    2u, 1u, 3u, 1u, 2u, 0u, 0u,  0u,  0u, 32u,  0u},
            {"RevHBM_PerCore", "pc32_2R1W_2x64K",    2u, 2u, 2u, 2u, 1u, 0u, 0u,  0u,  0u, 32u,  0u},
            {"RevHBM_PerCore", "pc32_1R1W_2x64K",    2u, 2u, 2u, 1u, 1u, 0u, 0u,  0u,  0u, 32u,  0u},
            {"RevHBM_PerCore", "pc64_2R1W_2x64K",    2u, 2u, 2u, 2u, 1u, 0u, 0u,  0u,  0u, 64u,  0u},
            {"RevHBM_PerCore", "pc64_1R1W_2x64K",    2u, 2u, 2u, 1u, 1u, 0u, 0u,  0u,  0u, 64u,  0u},
        };

        std::vector<WorkerOutSlot> h_aiv(kMaxAIVCores), h_aic(kMaxAICores);
        BenchSyncCtrl zero_ctrl{};
        bool did_data_check = false;

        for (const auto& c : cfgs) {
            const uint32_t exp_cores = (c.layout == 2u) ? c.aiv_r : (c.aic_r + c.aic_w + c.aiv_r + c.aiv_w);
            BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
            a.placement_mode = static_cast<uint32_t>(PlacementMode::kSpreadSub0);
            a.sub_mode = 26u;
            a.delay_us = 1u | ((c.layout & 0xFu) << 4u) | ((c.ck_code & 0xFu) << 8u) |
                         ((c.n_st & 0xFu) << 12u) | ((c.r_rat & 0xFu) << 16u) |
                         ((c.w_rat & 0xFu) << 20u) | ((c.ld_sel & 0xFu) << 24u);
            a.store_mode = c.smode;
            a.dut_cores = c.aic_r;
            a.dut_aux_cores = c.aic_w;
            a.int_cores = c.aiv_r;
            a.iters = c.aiv_w;

            // Zero a sample of d_int_b before first pure AIV write to verify real 0x3c writeback
            const bool do_check_now = (!did_data_check && std::strcmp(c.name, "aiv32_W_2x64K") == 0);
            if (do_check_now) {
                CHECK_ACL(aclrtMemset(ctx.d_int_b, 65536u, 0, 65536u));
            }

            struct Rec { double tot_bw, r_bw, w_bw, w_us; uint64_t rb, wb; bool ok; };
            std::vector<Rec> recs;
            for (int r = 0; r < 1 + trials; ++r) {
                ctx.flush_l2();
                CHECK_ACL(aclrtMemcpy(ctx.d_ctrl, sizeof(BenchSyncCtrl), &zero_ctrl, sizeof(BenchSyncCtrl), ACL_MEMCPY_HOST_TO_DEVICE));
                CHECK_ACL(aclrtMemset(ctx.d_aiv_out, kMaxAIVCores * sizeof(WorkerOutSlot), 0, kMaxAIVCores * sizeof(WorkerOutSlot)));
                CHECK_ACL(aclrtMemset(ctx.d_aic_out, kMaxAICores * sizeof(WorkerOutSlot), 0, kMaxAICores * sizeof(WorkerOutSlot)));
                CHECK_ACL(aclrtMemcpy(ctx.d_args, sizeof(BenchArgs), &a, sizeof(BenchArgs), ACL_MEMCPY_HOST_TO_DEVICE));
                struct { void* p; } kargs{ctx.d_args};
                CHECK_ACL(aclrtLaunchKernelWithHostArgs(ctx.fn_bench, kMaxAICores, ctx.stream, nullptr, &kargs, sizeof(kargs), nullptr, 0));
                CHECK_ACL(aclrtSynchronizeStream(ctx.stream));
                if (r == 0) continue;

                CHECK_ACL(aclrtMemcpy(h_aiv.data(), kMaxAIVCores * sizeof(WorkerOutSlot), ctx.d_aiv_out, kMaxAIVCores * sizeof(WorkerOutSlot), ACL_MEMCPY_DEVICE_TO_HOST));
                CHECK_ACL(aclrtMemcpy(h_aic.data(), kMaxAICores * sizeof(WorkerOutSlot), ctx.d_aic_out, kMaxAICores * sizeof(WorkerOutSlot), ACL_MEMCPY_DEVICE_TO_HOST));

                uint64_t min_s = ~0ull, max_e = 0ull, tot_b = 0ull, rb = 0ull, wb = 0ull;
                uint32_t act = 0u;
                auto acc = [&](const WorkerOutSlot& s, bool is_aic) {
                    if (is_aic && s.role != 3u) return;
                    if (!is_aic && s.role != 1u && s.role != 7u) return;
                    ++act;
                    if (s.t_start > 0ull && s.t_start < min_s) min_s = s.t_start;
                    if (s.t_end > max_e) max_e = s.t_end;
                    tot_b += s.bytes_moved;
                    if (s.role == 7u) {
                        rb += s.aux_cycles_a;
                        wb += s.aux_cycles_b;
                    } else {
                        if (s.aux_cycles_a == 0ull) rb += s.bytes_moved;
                        else wb += s.bytes_moved;
                    }
                };
                for (const auto& s : h_aiv) acc(s, false);
                for (const auto& s : h_aic) acc(s, true);
                const double w_us = (max_e > min_s) ? static_cast<double>(max_e - min_s) / kCyclesPerUs : 0.0;
                const double tbw = (w_us > 0.0) ? (static_cast<double>(tot_b) / (w_us * 1e3)) : 0.0;
                const double rbw = (w_us > 0.0) ? (static_cast<double>(rb) / (w_us * 1e3)) : 0.0;
                const double wbw = (w_us > 0.0) ? (static_cast<double>(wb) / (w_us * 1e3)) : 0.0;
                const bool ok = (act == exp_cores) && (rb + wb == tot_b) &&
                                (std::fabs((rbw + wbw) - tbw) < 1e-6);
                recs.push_back({tbw, rbw, wbw, w_us, rb, wb, ok});
            }
            if (do_check_now) {
                did_data_check = true;
                std::vector<uint8_t> h_chk(4096u, 0u);
                CHECK_ACL(aclrtMemcpy(h_chk.data(), 4096u, ctx.d_int_b, 4096u, ACL_MEMCPY_DEVICE_TO_HOST));
                int match = 0;
                for (uint8_t v : h_chk) if (v == 0x3cu) ++match;
                std::printf("#DATA_CHECK,aiv32_W_2x64K,matched=%d/4096,status=%s\n", match, (match == 4096) ? "PASS" : "FAIL");
            }
            std::sort(recs.begin(), recs.end(), [](const Rec& x, const Rec& y) { return x.tot_bw < y.tot_bw; });
            const Rec& m = recs[recs.size() / 2];
            bool all_ok = true;
            for (const auto& rr : recs) if (!rr.ok) all_ok = false;
            const double r_pct = (m.rb + m.wb > 0ull) ? (100.0 * static_cast<double>(m.rb) / static_cast<double>(m.rb + m.wb)) : 0.0;
            const uint32_t ck_kb = (c.ck_code == 0u) ? 32u : ((c.ck_code == 1u) ? 48u : ((c.ck_code == 2u) ? 64u : 128u));
            std::printf("#REV_HBM,%s,%s,%u,%u,%u,%.1f,%.1f,%.1f,%.1f,%.2f,%llu,%llu,%s\n",
                        c.group, c.name, exp_cores, ck_kb, c.n_st,
                        m.tot_bw, m.r_bw, m.w_bw, r_pct, m.w_us,
                        static_cast<unsigned long long>(m.rb), static_cast<unsigned long long>(m.wb),
                        all_ok ? "OK" : "FAIL");
            std::fflush(stdout);
        }
    }

    // =========================================================================
    // Module 3: Clean 0% / 50% / 100% Pure Cross-Die Sweep (fixed 32-core producer, 64 KiB)
    // =========================================================================
    {
        std::printf("#REV_XDIE_HDR,case_name,mib,prod,cross_pct,cons_hint,p1_us,p2_p50_us,p2_skew_us,p2_bw_gbps\n");
        const uint32_t mibs[] = {32u, 64u, 80u, 96u, 128u};
        struct XCfg { uint32_t dirty; uint32_t cmode; uint32_t cm_hint; const char* tag; };
        const XCfg xcfgs[] = {
            {0u, 0u, 0u, "Clean_0pct_LV"},
            {0u, 1u, 0u, "Clean_50pct_LV"},
            {0u, 2u, 0u, "Clean_100pct_LV"},
            {0u, 2u, 1u, "Clean_100pct_KEEP"},
            {1u, 0u, 0u, "Dirty_0pct_LV"},
            {1u, 1u, 0u, "Dirty_50pct_LV"},
            {1u, 2u, 0u, "Dirty_100pct_LV"},
            {1u, 2u, 1u, "Dirty_100pct_KEEP"},
        };
        for (uint32_t mib : mibs) {
            for (const auto& xc : xcfgs) {
                BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
                a.placement_mode = static_cast<uint32_t>(PlacementMode::kSpreadSub0);
                a.sub_mode = 26u;
                a.dut_cores = 32u;
                a.delay_us = 2u | ((xc.dirty & 0xFu) << 4u) | ((xc.cmode & 0xFu) << 8u) | ((xc.cm_hint & 0xFu) << 12u);
                a.sweep_bytes = static_cast<uint64_t>(mib) * 1024ull * 1024ull;
                a.cold_l2 = 1u;
                const auto ts = ctx.run_trials(a, 1, trials, false);
                const uint32_t cpct = (xc.cmode == 0u) ? 0u : ((xc.cmode == 1u) ? 50u : 100u);
                std::printf("#REV_XDIE,%s_%uM,%u,%s,%u,%s,%.2f,%.2f,%.2f,%.1f\n",
                            xc.tag, mib, mib, xc.dirty ? "Dirty" : "Clean", cpct,
                            xc.cm_hint ? "KEEP" : "LV", ts.aux_a_p50, ts.dut_p50_us, ts.core_skew_us, ts.dut_bw_gbps);
                std::fflush(stdout);
            }
        }
    }

    // =========================================================================
    // Module 4: Clean CMO Controls (NoCMO+KEEP, Full Reader+Writer Wall Clock, True Dual-Stream Async E2E)
    // =========================================================================
    {
        std::printf("#REV_CMO_HDR,case_name,do_cmo,op,hint,passes,reader_us,full_wall_us,reader_bw_gbps\n");
        auto run_cmo = [&](const char* name, bool do_cmo, uint32_t op, uint32_t raw_ld, uint32_t passes) {
            const uint64_t sz = 96ull * 1024ull * 1024ull;
            BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
            a.placement_mode = static_cast<uint32_t>(PlacementMode::kSpreadSub0);
            a.sub_mode = 23u;
            a.dut_cores = (op == 1u) ? 16u : 32u;
            a.delay_us = (op & 0xFu) | (2u << 4u) | ((raw_ld & 0xFu) << 8u) | ((passes & 0xFu) << 12u);
            a.sweep_bytes = sz;
            std::vector<WorkerOutSlot> h_aiv(kMaxAIVCores);
            BenchSyncCtrl zero_ctrl{};
            std::vector<double> r_us_v, full_us_v, r_bw_v;
            for (int r = 0; r < 1 + trials; ++r) {
                ctx.flush_l2();
                if (do_cmo) {
#if HAS_ACLRT_CMO
                    CHECK_ACL(aclrtCmoAsync(ctx.d_int_b, static_cast<size_t>(sz), ACL_RT_CMO_TYPE_PREFETCH, ctx.stream));
                    CHECK_ACL(aclrtSynchronizeStream(ctx.stream));
#else
                    std::printf("#REV_CMO_UNSUPPORTED,%s\n", name);
                    return;
#endif
                }
                CHECK_ACL(aclrtMemcpy(ctx.d_ctrl, sizeof(BenchSyncCtrl), &zero_ctrl, sizeof(BenchSyncCtrl), ACL_MEMCPY_HOST_TO_DEVICE));
                CHECK_ACL(aclrtMemset(ctx.d_aiv_out, kMaxAIVCores * sizeof(WorkerOutSlot), 0, kMaxAIVCores * sizeof(WorkerOutSlot)));
                CHECK_ACL(aclrtMemcpy(ctx.d_args, sizeof(BenchArgs), &a, sizeof(BenchArgs), ACL_MEMCPY_HOST_TO_DEVICE));
                struct { void* p; } kargs{ctx.d_args};
                CHECK_ACL(aclrtLaunchKernelWithHostArgs(ctx.fn_bench, kMaxAICores, ctx.stream, nullptr, &kargs, sizeof(kargs), nullptr, 0));
                CHECK_ACL(aclrtSynchronizeStream(ctx.stream));
                if (r == 0) continue;
                CHECK_ACL(aclrtMemcpy(h_aiv.data(), kMaxAIVCores * sizeof(WorkerOutSlot), ctx.d_aiv_out, kMaxAIVCores * sizeof(WorkerOutSlot), ACL_MEMCPY_DEVICE_TO_HOST));
                uint64_t r_min = ~0ull, r_max = 0ull, f_min = ~0ull, f_max = 0ull, r_b = 0ull;
                for (const auto& s : h_aiv) {
                    if (s.role != 1u && s.role != 2u) continue;
                    if (s.t_start > 0ull && s.t_start < f_min) f_min = s.t_start;
                    if (s.t_end > f_max) f_max = s.t_end;
                    if (s.role == 1u) {
                        if (s.t_start > 0ull && s.t_start < r_min) r_min = s.t_start;
                        if (s.t_end > r_max) r_max = s.t_end;
                        r_b += s.bytes_moved;
                    }
                }
                const double ru = (r_max > r_min) ? static_cast<double>(r_max - r_min) / kCyclesPerUs : 0.0;
                const double fu = (f_max > f_min) ? static_cast<double>(f_max - f_min) / kCyclesPerUs : 0.0;
                r_us_v.push_back(ru);
                full_us_v.push_back(fu);
                r_bw_v.push_back((ru > 0.0) ? (static_cast<double>(r_b) / (ru * 1e3)) : 0.0);
            }
            const char* hname = (raw_ld == 1u) ? "LV" : ((raw_ld == 4u) ? "KEEP" : "DROP");
            std::printf("#REV_CMO,%s,%d,%s,%s,%u,%.2f,%.2f,%.1f\n",
                        name, do_cmo ? 1 : 0, (op == 1u) ? "Conc16R16W" : "Pure32R", hname, passes,
                        percentile(r_us_v, 0.50), percentile(full_us_v, 0.50), percentile(r_bw_v, 0.50));
            std::fflush(stdout);
        };
        for (uint32_t passes : {1u, 2u}) {
            const std::string p = std::to_string(passes) + "p";
            run_cmo(("pure96M_NoCMO_LV_" + p).c_str(),    false, 0u, 1u, passes);
            run_cmo(("pure96M_NoCMO_KEEP_" + p).c_str(),  false, 0u, 4u, passes);
            run_cmo(("pure96M_CMO_LV_" + p).c_str(),      true,  0u, 1u, passes);
            run_cmo(("pure96M_CMO_KEEP_" + p).c_str(),    true,  0u, 4u, passes);
            run_cmo(("pure96M_CMO_DROP_" + p).c_str(),    true,  0u, 6u, passes);
            run_cmo(("conc96M_NoCMO_LV_" + p).c_str(),    false, 1u, 1u, passes);
            run_cmo(("conc96M_NoCMO_KEEP_" + p).c_str(),  false, 1u, 4u, passes);
            run_cmo(("conc96M_CMO_LV_" + p).c_str(),      true,  1u, 1u, passes);
            run_cmo(("conc96M_CMO_KEEP_" + p).c_str(),    true,  1u, 4u, passes);
            run_cmo(("conc96M_CMO_DROP_" + p).c_str(),    true,  1u, 6u, passes);
        }

        // True Dual-Stream End-to-End Async CMO Overlap Test (50 us preceding spin work + 96 MiB 32-AIV KEEP read)
        using clk = std::chrono::steady_clock;
        aclrtStream stream_cmo = nullptr;
        aclrtEvent ev_cmo_done = nullptr;
        CHECK_ACL(aclrtCreateStream(&stream_cmo));
        CHECK_ACL(aclrtCreateEvent(&ev_cmo_done));

        BenchArgs a_spin = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
        a_spin.placement_mode = static_cast<uint32_t>(PlacementMode::kSpreadSub0);
        a_spin.sub_mode = 26u;
        a_spin.delay_us = 4u;
        a_spin.iters = 55u;  // 55 us preceding compute/wait phase (> 44 us CMO 96M prefetch!)

        BenchArgs a_read = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
        a_read.placement_mode = static_cast<uint32_t>(PlacementMode::kSpreadSub0);
        a_read.sub_mode = 23u;
        a_read.dut_cores = 32u;
        a_read.delay_us = 0u | (2u << 4u) | (4u << 8u) | (1u << 12u);  // Pure 32R KEEP 1-pass
        a_read.sweep_bytes = 96ull * 1024ull * 1024ull;

        void *d_args_spin = nullptr, *d_args_read = nullptr, *d_ctrl_spin = nullptr;
        CHECK_ACL(aclrtMalloc(&d_args_spin, sizeof(BenchArgs), ACL_MEM_MALLOC_HUGE_FIRST));
        CHECK_ACL(aclrtMalloc(&d_args_read, sizeof(BenchArgs), ACL_MEM_MALLOC_HUGE_FIRST));
        CHECK_ACL(aclrtMalloc(&d_ctrl_spin, sizeof(BenchSyncCtrl), ACL_MEM_MALLOC_HUGE_FIRST));
        a_spin.sync_ctrl_gm = reinterpret_cast<uintptr_t>(d_ctrl_spin);
        CHECK_ACL(aclrtMemcpy(d_args_spin, sizeof(BenchArgs), &a_spin, sizeof(BenchArgs), ACL_MEMCPY_HOST_TO_DEVICE));
        CHECK_ACL(aclrtMemcpy(d_args_read, sizeof(BenchArgs), &a_read, sizeof(BenchArgs), ACL_MEMCPY_HOST_TO_DEVICE));
        BenchSyncCtrl zero_ctrl{};
        struct { void* p; } k_spin{d_args_spin}, k_read{d_args_read};

        std::printf("#REV_CMO_E2E_HDR,mode,e2e_p50_us,e2e_p95_us\n");
        for (int mode = 0; mode < 3; ++mode) {
            std::vector<double> e2e_v;
            for (int r = 0; r < 1 + trials; ++r) {
                ctx.flush_l2();
                CHECK_ACL(aclrtMemcpy(d_ctrl_spin, sizeof(BenchSyncCtrl), &zero_ctrl, sizeof(BenchSyncCtrl), ACL_MEMCPY_HOST_TO_DEVICE));
                CHECK_ACL(aclrtMemcpy(ctx.d_ctrl, sizeof(BenchSyncCtrl), &zero_ctrl, sizeof(BenchSyncCtrl), ACL_MEMCPY_HOST_TO_DEVICE));
                CHECK_ACL(aclrtSynchronizeStream(ctx.stream));
                CHECK_ACL(aclrtSynchronizeStream(stream_cmo));
                auto t0 = clk::now();
                if (mode == 0) {
                    // NoCMO: [55us spin] -> [96M KEEP read]
                    CHECK_ACL(aclrtLaunchKernelWithHostArgs(ctx.fn_bench, kMaxAICores, ctx.stream, nullptr, &k_spin, sizeof(k_spin), nullptr, 0));
                    CHECK_ACL(aclrtLaunchKernelWithHostArgs(ctx.fn_bench, kMaxAICores, ctx.stream, nullptr, &k_read, sizeof(k_read), nullptr, 0));
                } else if (mode == 1) {
                    // Serial CMO: [55us spin] -> [CMO 96M] -> [96M KEEP read]
                    CHECK_ACL(aclrtLaunchKernelWithHostArgs(ctx.fn_bench, kMaxAICores, ctx.stream, nullptr, &k_spin, sizeof(k_spin), nullptr, 0));
#if HAS_ACLRT_CMO
                    CHECK_ACL(aclrtCmoAsync(ctx.d_int_b, 96ull * 1024ull * 1024ull, ACL_RT_CMO_TYPE_PREFETCH, ctx.stream));
#endif
                    CHECK_ACL(aclrtLaunchKernelWithHostArgs(ctx.fn_bench, kMaxAICores, ctx.stream, nullptr, &k_read, sizeof(k_read), nullptr, 0));
                } else {
                    // Overlapped CMO: [55us spin on stream] || [CMO 96M on stream_cmo] -> event wait -> [96M KEEP read]
                    CHECK_ACL(aclrtLaunchKernelWithHostArgs(ctx.fn_bench, kMaxAICores, ctx.stream, nullptr, &k_spin, sizeof(k_spin), nullptr, 0));
#if HAS_ACLRT_CMO
                    CHECK_ACL(aclrtCmoAsync(ctx.d_int_b, 96ull * 1024ull * 1024ull, ACL_RT_CMO_TYPE_PREFETCH, stream_cmo));
#endif
                    CHECK_ACL(aclrtRecordEvent(ev_cmo_done, stream_cmo));
                    CHECK_ACL(aclrtStreamWaitEvent(ctx.stream, ev_cmo_done));
                    CHECK_ACL(aclrtLaunchKernelWithHostArgs(ctx.fn_bench, kMaxAICores, ctx.stream, nullptr, &k_read, sizeof(k_read), nullptr, 0));
                }
                CHECK_ACL(aclrtSynchronizeStream(ctx.stream));
                auto t1 = clk::now();
                if (r >= 1) e2e_v.push_back(std::chrono::duration<double, std::micro>(t1 - t0).count());
            }
            const char* mname = (mode == 0) ? "E2E_NoCMO_KEEP" : ((mode == 1) ? "E2E_Serial_CMO_KEEP" : "E2E_Overlap_CMO_KEEP");
            std::printf("#REV_CMO_E2E,%s,%.2f,%.2f\n", mname, percentile(e2e_v, 0.50), percentile(e2e_v, 0.95));
            std::fflush(stdout);
        }
        aclrtFree(d_args_spin);
        aclrtFree(d_args_read);
        aclrtFree(d_ctrl_spin);
        aclrtDestroyEvent(ev_cmo_done);
        aclrtDestroyStream(stream_cmo);
    }
}

void run_step0scale(BenchContext& ctx, int trials) {
    // Full HBM Core-Count Scaling & Complete Dual-Die-Symmetric R:W Ratio Spectrum
    // Reuses Step 0rev op==1 layout==0 zero-cheat kernel (disjoint 256 MiB R/W, separate d_flush,
    // Die-balanced core rank, strict per-trial r_bw + w_bw == tot_bw assertion).
    std::printf("#SCALE_HBM_HDR,group,case_name,n_r,n_w,tot_cores,tot_bw_gbps,r_bw_gbps,w_bw_gbps,r_share_pct,w_us,assert_ok\n");
    struct ScaleCfg {
        const char* group;
        const char* name;
        uint32_t n_st;
        uint32_t aic_r;
        uint32_t aic_w;
        uint32_t aiv_r;
        uint32_t aiv_w;
    };
    const ScaleCfg cfgs[] = {
        // 1) Pure Read (1:0) core-count scaling (AIV, 3x64K)
        {"Scale_PureR", "aiv_2R_0W",   3u, 0u, 0u,  2u,  0u},
        {"Scale_PureR", "aiv_4R_0W",   3u, 0u, 0u,  4u,  0u},
        {"Scale_PureR", "aiv_6R_0W",   3u, 0u, 0u,  6u,  0u},
        {"Scale_PureR", "aiv_8R_0W",   3u, 0u, 0u,  8u,  0u},
        {"Scale_PureR", "aiv_12R_0W",  3u, 0u, 0u, 12u,  0u},
        {"Scale_PureR", "aiv_16R_0W",  3u, 0u, 0u, 16u,  0u},
        {"Scale_PureR", "aiv_20R_0W",  3u, 0u, 0u, 20u,  0u},
        {"Scale_PureR", "aiv_24R_0W",  3u, 0u, 0u, 24u,  0u},
        {"Scale_PureR", "aiv_28R_0W",  3u, 0u, 0u, 28u,  0u},
        {"Scale_PureR", "aiv_32R_0W",  3u, 0u, 0u, 32u,  0u},
        {"Scale_PureR", "aiv_40R_0W",  3u, 0u, 0u, 40u,  0u},
        {"Scale_PureR", "aiv_48R_0W",  3u, 0u, 0u, 48u,  0u},
        {"Scale_PureR", "aiv_64R_0W",  3u, 0u, 0u, 64u,  0u},

        // 2) Pure Write (0:1) core-count scaling (AIV, 3x64K)
        {"Scale_PureW", "aiv_0R_2W",   3u, 0u, 0u,  0u,  2u},
        {"Scale_PureW", "aiv_0R_4W",   3u, 0u, 0u,  0u,  4u},
        {"Scale_PureW", "aiv_0R_6W",   3u, 0u, 0u,  0u,  6u},
        {"Scale_PureW", "aiv_0R_8W",   3u, 0u, 0u,  0u,  8u},
        {"Scale_PureW", "aiv_0R_12W",  3u, 0u, 0u,  0u, 12u},
        {"Scale_PureW", "aiv_0R_16W",  3u, 0u, 0u,  0u, 16u},
        {"Scale_PureW", "aiv_0R_20W",  3u, 0u, 0u,  0u, 20u},
        {"Scale_PureW", "aiv_0R_24W",  3u, 0u, 0u,  0u, 24u},
        {"Scale_PureW", "aiv_0R_28W",  3u, 0u, 0u,  0u, 28u},
        {"Scale_PureW", "aiv_0R_32W",  3u, 0u, 0u,  0u, 32u},
        {"Scale_PureW", "aiv_0R_40W",  3u, 0u, 0u,  0u, 40u},
        {"Scale_PureW", "aiv_0R_48W",  3u, 0u, 0u,  0u, 48u},
        {"Scale_PureW", "aiv_0R_64W",  3u, 0u, 0u,  0u, 64u},

        // 3) Fixed 1:1 ratio core-count scaling (dual-Die symmetric)
        {"Scale_1to1",  "r1w1_2R_2W",   3u, 0u, 0u,  2u,  2u},
        {"Scale_1to1",  "r1w1_4R_4W",   3u, 0u, 0u,  4u,  4u},
        {"Scale_1to1",  "r1w1_6R_6W",   3u, 0u, 0u,  6u,  6u},
        {"Scale_1to1",  "r1w1_8R_8W",   3u, 0u, 0u,  8u,  8u},
        {"Scale_1to1",  "r1w1_12R_12W", 3u, 0u, 0u, 12u, 12u},
        {"Scale_1to1",  "r1w1_16R_16W", 3u, 0u, 0u, 16u, 16u},
        {"Scale_1to1",  "r1w1_20R_20W", 3u, 0u, 0u, 20u, 20u},
        {"Scale_1to1",  "r1w1_24R_24W", 3u, 0u, 0u, 24u, 24u},
        {"Scale_1to1",  "r1w1_32R_32W", 3u, 0u, 0u, 32u, 32u},

        // 4) Fixed exact 2:1 ratio core-count scaling (dual-Die symmetric)
        {"Scale_2to1",  "r2w1_4R_2W",   3u, 0u, 0u,  4u,  2u},
        {"Scale_2to1",  "r2w1_8R_4W",   3u, 0u, 0u,  8u,  4u},
        {"Scale_2to1",  "r2w1_12R_6W",  3u, 0u, 0u, 12u,  6u},
        {"Scale_2to1",  "r2w1_16R_8W",  3u, 0u, 0u, 16u,  8u},
        {"Scale_2to1",  "r2w1_20R_10W", 3u, 0u, 0u, 20u, 10u},
        {"Scale_2to1",  "r2w1_24R_12W", 3u, 0u, 0u, 24u, 12u},
        {"Scale_2to1",  "r2w1_32R_16W", 3u, 0u, 0u, 32u, 16u},
        {"Scale_2to1",  "r2w1_40R_20W", 3u, 0u, 0u, 40u, 20u},

        // 5) Fixed exact 1:2 ratio core-count scaling (dual-Die symmetric)
        {"Scale_1to2",  "r1w2_2R_4W",   3u, 0u, 0u,  2u,  4u},
        {"Scale_1to2",  "r1w2_4R_8W",   3u, 0u, 0u,  4u,  8u},
        {"Scale_1to2",  "r1w2_6R_12W",  3u, 0u, 0u,  6u, 12u},
        {"Scale_1to2",  "r1w2_8R_16W",  3u, 0u, 0u,  8u, 16u},
        {"Scale_1to2",  "r1w2_10R_20W", 3u, 0u, 0u, 10u, 20u},
        {"Scale_1to2",  "r1w2_12R_24W", 3u, 0u, 0u, 12u, 24u},
        {"Scale_1to2",  "r1w2_16R_32W", 3u, 0u, 0u, 16u, 32u},
        {"Scale_1to2",  "r1w2_20R_40W", 3u, 0u, 0u, 20u, 40u},

        // 6) Fixed exact 3:1 ratio core-count scaling (dual-Die symmetric)
        {"Scale_3to1",  "r3w1_6R_2W",   3u, 0u, 0u,  6u,  2u},
        {"Scale_3to1",  "r3w1_12R_4W",  3u, 0u, 0u, 12u,  4u},
        {"Scale_3to1",  "r3w1_18R_6W",  3u, 0u, 0u, 18u,  6u},
        {"Scale_3to1",  "r3w1_24R_8W",  3u, 0u, 0u, 24u,  8u},
        {"Scale_3to1",  "r3w1_36R_12W", 3u, 0u, 0u, 36u, 12u},
        {"Scale_3to1",  "r3w1_48R_16W", 3u, 0u, 0u, 48u, 16u},

        // 7) Fixed exact 1:3 ratio core-count scaling (dual-Die symmetric)
        {"Scale_1to3",  "r1w3_2R_6W",   3u, 0u, 0u,  2u,  6u},
        {"Scale_1to3",  "r1w3_4R_12W",  3u, 0u, 0u,  4u, 12u},
        {"Scale_1to3",  "r1w3_6R_18W",  3u, 0u, 0u,  6u, 18u},
        {"Scale_1to3",  "r1w3_8R_24W",  3u, 0u, 0u,  8u, 24u},
        {"Scale_1to3",  "r1w3_12R_36W", 3u, 0u, 0u, 12u, 36u},
        {"Scale_1to3",  "r1w3_16R_48W", 3u, 0u, 0u, 16u, 48u},

        // 8) Fixed exact 4:1 and 1:4 ratio core-count scaling (dual-Die symmetric)
        {"Scale_4to1",  "r4w1_8R_2W",   3u, 0u, 0u,  8u,  2u},
        {"Scale_4to1",  "r4w1_16R_4W",  3u, 0u, 0u, 16u,  4u},
        {"Scale_4to1",  "r4w1_24R_6W",  3u, 0u, 0u, 24u,  6u},
        {"Scale_4to1",  "r4w1_32R_8W",  3u, 0u, 0u, 32u,  8u},
        {"Scale_4to1",  "r4w1_48R_12W", 3u, 0u, 0u, 48u, 12u},
        {"Scale_1to4",  "r1w4_2R_8W",   3u, 0u, 0u,  2u,  8u},
        {"Scale_1to4",  "r1w4_4R_16W",  3u, 0u, 0u,  4u, 16u},
        {"Scale_1to4",  "r1w4_6R_24W",  3u, 0u, 0u,  6u, 24u},
        {"Scale_1to4",  "r1w4_8R_32W",  3u, 0u, 0u,  8u, 32u},
        {"Scale_1to4",  "r1w4_12R_48W", 3u, 0u, 0u, 12u, 48u},

        // 9) Complete 32-AIV (all dedicated physical AICores, step-2) remaining points
        {"Sweep_32AIV", "s32_30R_2W",   3u, 0u, 0u, 30u,  2u},
        {"Sweep_32AIV", "s32_28R_4W",   3u, 0u, 0u, 28u,  4u},
        {"Sweep_32AIV", "s32_26R_6W",   3u, 0u, 0u, 26u,  6u},
        {"Sweep_32AIV", "s32_22R_10W",  3u, 0u, 0u, 22u, 10u},
        {"Sweep_32AIV", "s32_20R_12W",  3u, 0u, 0u, 20u, 12u},
        {"Sweep_32AIV", "s32_18R_14W",  3u, 0u, 0u, 18u, 14u},
        {"Sweep_32AIV", "s32_14R_18W",  3u, 0u, 0u, 14u, 18u},
        {"Sweep_32AIV", "s32_12R_20W",  3u, 0u, 0u, 12u, 20u},
        {"Sweep_32AIV", "s32_10R_22W",  3u, 0u, 0u, 10u, 22u},
        {"Sweep_32AIV", "s32_6R_26W",   3u, 0u, 0u,  6u, 26u},
        {"Sweep_32AIV", "s32_4R_28W",   3u, 0u, 0u,  4u, 28u},
        {"Sweep_32AIV", "s32_2R_30W",   3u, 0u, 0u,  2u, 30u},

        // 10) Complete 64-AIV remaining symmetric points
        {"Sweep_64AIV", "s64_60R_4W",   3u, 0u, 0u, 60u,  4u},
        {"Sweep_64AIV", "s64_56R_8W",   3u, 0u, 0u, 56u,  8u},
        {"Sweep_64AIV", "s64_40R_24W",  3u, 0u, 0u, 40u, 24u},
        {"Sweep_64AIV", "s64_24R_40W",  3u, 0u, 0u, 24u, 40u},
        {"Sweep_64AIV", "s64_8R_56W",   3u, 0u, 0u,  8u, 56u},
        {"Sweep_64AIV", "s64_4R_60W",   3u, 0u, 0u,  4u, 60u},

        // 11) Pure AIC 1D Read & Fixpipe Write scaling (4x64K)
        {"Scale_AIC_R", "aic_4R_0W",    4u,  4u,  0u, 0u, 0u},
        {"Scale_AIC_R", "aic_8R_0W",    4u,  8u,  0u, 0u, 0u},
        {"Scale_AIC_R", "aic_12R_0W",   4u, 12u,  0u, 0u, 0u},
        {"Scale_AIC_R", "aic_16R_0W",   4u, 16u,  0u, 0u, 0u},
        {"Scale_AIC_R", "aic_24R_0W",   4u, 24u,  0u, 0u, 0u},
        {"Scale_AIC_R", "aic_32R_0W",   4u, 32u,  0u, 0u, 0u},
        {"Scale_AIC_W", "aic_0R_4W",    4u,  0u,  4u, 0u, 0u},
        {"Scale_AIC_W", "aic_0R_8W",    4u,  0u,  8u, 0u, 0u},
        {"Scale_AIC_W", "aic_0R_12W",   4u,  0u, 12u, 0u, 0u},
        {"Scale_AIC_W", "aic_0R_16W",   4u,  0u, 16u, 0u, 0u},
        {"Scale_AIC_W", "aic_0R_24W",   4u,  0u, 24u, 0u, 0u},
        {"Scale_AIC_W", "aic_0R_32W",   4u,  0u, 32u, 0u, 0u},
    };

    std::vector<WorkerOutSlot> h_aiv(kMaxAIVCores), h_aic(kMaxAICores);
    BenchSyncCtrl zero_ctrl{};

    for (const auto& c : cfgs) {
        const uint32_t nr = c.aic_r + c.aiv_r;
        const uint32_t nw = c.aic_w + c.aiv_w;
        const uint32_t exp_cores = nr + nw;
        BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
        a.placement_mode = static_cast<uint32_t>(PlacementMode::kSpreadSub0);
        a.sub_mode = 26u;
        // op=1, layout=0, ck_code=2 (64K), n_st=c.n_st, ld_sel=0 (DROP)
        a.delay_us = 1u | (0u << 4u) | (2u << 8u) | ((c.n_st & 0xFu) << 12u);
        a.dut_cores = c.aic_r;
        a.dut_aux_cores = c.aic_w;
        a.int_cores = c.aiv_r;
        a.iters = c.aiv_w;

        struct Rec { double tot_bw, r_bw, w_bw, w_us; uint64_t rb, wb; bool ok; };
        std::vector<Rec> recs;
        for (int r = 0; r < 1 + trials; ++r) {
            ctx.flush_l2();
            CHECK_ACL(aclrtMemcpy(ctx.d_ctrl, sizeof(BenchSyncCtrl), &zero_ctrl, sizeof(BenchSyncCtrl), ACL_MEMCPY_HOST_TO_DEVICE));
            CHECK_ACL(aclrtMemset(ctx.d_aiv_out, kMaxAIVCores * sizeof(WorkerOutSlot), 0, kMaxAIVCores * sizeof(WorkerOutSlot)));
            CHECK_ACL(aclrtMemset(ctx.d_aic_out, kMaxAICores * sizeof(WorkerOutSlot), 0, kMaxAICores * sizeof(WorkerOutSlot)));
            CHECK_ACL(aclrtMemcpy(ctx.d_args, sizeof(BenchArgs), &a, sizeof(BenchArgs), ACL_MEMCPY_HOST_TO_DEVICE));
            struct { void* p; } kargs{ctx.d_args};
            CHECK_ACL(aclrtLaunchKernelWithHostArgs(ctx.fn_bench, kMaxAICores, ctx.stream, nullptr, &kargs, sizeof(kargs), nullptr, 0));
            CHECK_ACL(aclrtSynchronizeStream(ctx.stream));
            if (r == 0) continue;

            CHECK_ACL(aclrtMemcpy(h_aiv.data(), kMaxAIVCores * sizeof(WorkerOutSlot), ctx.d_aiv_out, kMaxAIVCores * sizeof(WorkerOutSlot), ACL_MEMCPY_DEVICE_TO_HOST));
            CHECK_ACL(aclrtMemcpy(h_aic.data(), kMaxAICores * sizeof(WorkerOutSlot), ctx.d_aic_out, kMaxAICores * sizeof(WorkerOutSlot), ACL_MEMCPY_DEVICE_TO_HOST));

            uint64_t min_s = ~0ull, max_e = 0ull, tot_b = 0ull, rb = 0ull, wb = 0ull;
            uint32_t act = 0u;
            auto acc = [&](const WorkerOutSlot& s, bool is_aic) {
                if (is_aic && s.role != 3u) return;
                if (!is_aic && s.role != 1u) return;
                ++act;
                if (s.t_start > 0ull && s.t_start < min_s) min_s = s.t_start;
                if (s.t_end > max_e) max_e = s.t_end;
                tot_b += s.bytes_moved;
                if (s.aux_cycles_a == 0ull) rb += s.bytes_moved;
                else wb += s.bytes_moved;
            };
            for (const auto& s : h_aiv) acc(s, false);
            for (const auto& s : h_aic) acc(s, true);
            const double w_us = (max_e > min_s) ? static_cast<double>(max_e - min_s) / kCyclesPerUs : 0.0;
            const double tbw = (w_us > 0.0) ? (static_cast<double>(tot_b) / (w_us * 1e3)) : 0.0;
            const double rbw = (w_us > 0.0) ? (static_cast<double>(rb) / (w_us * 1e3)) : 0.0;
            const double wbw = (w_us > 0.0) ? (static_cast<double>(wb) / (w_us * 1e3)) : 0.0;
            const bool ok = (act == exp_cores) && (rb + wb == tot_b) &&
                            (std::fabs((rbw + wbw) - tbw) < 1e-6);
            recs.push_back({tbw, rbw, wbw, w_us, rb, wb, ok});
        }
        std::sort(recs.begin(), recs.end(), [](const Rec& x, const Rec& y) { return x.tot_bw < y.tot_bw; });
        const Rec& m = recs[recs.size() / 2];
        bool all_ok = true;
        for (const auto& rr : recs) if (!rr.ok) all_ok = false;
        const double r_pct = (m.rb + m.wb > 0ull) ? (100.0 * static_cast<double>(m.rb) / static_cast<double>(m.rb + m.wb)) : 0.0;
        std::printf("#SCALE_HBM,%s,%s,%u,%u,%u,%.1f,%.1f,%.1f,%.1f,%.2f,%s\n",
                    c.group, c.name, nr, nw, exp_cores, m.tot_bw, m.r_bw, m.w_bw, r_pct, m.w_us,
                    all_ok ? "OK" : "FAIL");
        std::fflush(stdout);
    }
}

void run_step0aicmix(BenchContext& ctx, int trials) {
    // Complete AIC & AIC+AIV Heterogeneous HBM Ratio / Scaling / BIF-Sharing Affinity Matrix:
    //   1) Pure AIC R+W scaling (1:1, 2:1 vs 1:2) & full 32-AIC ratio spectrum
    //   2) Disjoint-Core Mix (layout=3, ZERO BIF sharing): AIC_R+AIV_W vs AIV_R+AIC_W
    //   3) Same-Core BIF Mix (layout=0, shared BIF): AIC_R+AIV_W vs AIV_R+AIC_W
    //   4) Same-Core BIF Same-Dir (AIC+AIV both R, both W)
    //   5) Scalable 3N-Engine (layout=4, N=4..32 physical AICores): 2R:1W vs 1R:2W all 4 role combos
    std::printf("#AICMIX_HDR,group,case_name,aic_r,aic_w,aiv_r,aiv_w,tot_eng,tot_bw,r_bw,w_bw,r_pct,w_us,ok\n");
    struct MixCfg {
        const char* group;
        const char* name;
        uint32_t layout;  // 0=same-BIF, 3=disjoint-BIF, 4=3N-engine
        uint32_t n_st;    // 3 (64K) or 4 (64K)
        uint32_t smode;   // for layout==4: 0..3
        uint32_t aic_r;   // for layout==4: physical core count N
        uint32_t aic_w;
        uint32_t aiv_r;
        uint32_t aiv_w;
    };
    const MixCfg cfgs[] = {
        // 1) Pure AIC R+W scaling (3x64K to match AIV) & full 32-AIC spectrum
        {"PureAIC_1to1", "aic_2R_2W",     0u, 3u, 0u,  2u,  2u, 0u, 0u},
        {"PureAIC_1to1", "aic_4R_4W",     0u, 3u, 0u,  4u,  4u, 0u, 0u},
        {"PureAIC_1to1", "aic_6R_6W",     0u, 3u, 0u,  6u,  6u, 0u, 0u},
        {"PureAIC_1to1", "aic_8R_8W",     0u, 3u, 0u,  8u,  8u, 0u, 0u},
        {"PureAIC_1to1", "aic_12R_12W",   0u, 3u, 0u, 12u, 12u, 0u, 0u},
        {"PureAIC_1to1", "aic_16R_16W",   0u, 3u, 0u, 16u, 16u, 0u, 0u},
        {"PureAIC_1to1", "aic_16R_16W_4s",0u, 4u, 0u, 16u, 16u, 0u, 0u},

        {"PureAIC_2to1", "aic_4R_2W",     0u, 3u, 0u,  4u,  2u, 0u, 0u},
        {"PureAIC_2to1", "aic_8R_4W",     0u, 3u, 0u,  8u,  4u, 0u, 0u},
        {"PureAIC_2to1", "aic_12R_6W",    0u, 3u, 0u, 12u,  6u, 0u, 0u},
        {"PureAIC_2to1", "aic_16R_8W",    0u, 3u, 0u, 16u,  8u, 0u, 0u},
        {"PureAIC_2to1", "aic_20R_10W",   0u, 3u, 0u, 20u, 10u, 0u, 0u},

        {"PureAIC_1to2", "aic_2R_4W",     0u, 3u, 0u,  2u,  4u, 0u, 0u},
        {"PureAIC_1to2", "aic_4R_8W",     0u, 3u, 0u,  4u,  8u, 0u, 0u},
        {"PureAIC_1to2", "aic_6R_12W",    0u, 3u, 0u,  6u, 12u, 0u, 0u},
        {"PureAIC_1to2", "aic_8R_16W",    0u, 3u, 0u,  8u, 16u, 0u, 0u},
        {"PureAIC_1to2", "aic_10R_20W",   0u, 3u, 0u, 10u, 20u, 0u, 0u},

        {"PureAIC_32Sw", "aic_28R_4W",    0u, 3u, 0u, 28u,  4u, 0u, 0u},
        {"PureAIC_32Sw", "aic_24R_8W",    0u, 3u, 0u, 24u,  8u, 0u, 0u},
        {"PureAIC_32Sw", "aic_24R_8W_4s", 0u, 4u, 0u, 24u,  8u, 0u, 0u},
        {"PureAIC_32Sw", "aic_20R_12W",   0u, 3u, 0u, 20u, 12u, 0u, 0u},
        {"PureAIC_32Sw", "aic_12R_20W",   0u, 3u, 0u, 12u, 20u, 0u, 0u},
        {"PureAIC_32Sw", "aic_8R_24W",    0u, 3u, 0u,  8u, 24u, 0u, 0u},
        {"PureAIC_32Sw", "aic_4R_28W",    0u, 3u, 0u,  4u, 28u, 0u, 0u},

        // 2) Disjoint-Core Mix (layout=3, zero BIF sharing): strict mirror AIC_R+AIV_W vs AIV_R+AIC_W
        {"Disj_1to1", "d_aic4R_aiv4W",    3u, 3u, 0u,  4u,  0u,  0u,  4u},
        {"Disj_1to1", "d_aiv4R_aic4W",    3u, 3u, 0u,  0u,  4u,  4u,  0u},
        {"Disj_1to1", "d_aic8R_aiv8W",    3u, 3u, 0u,  8u,  0u,  0u,  8u},
        {"Disj_1to1", "d_aiv8R_aic8W",    3u, 3u, 0u,  0u,  8u,  8u,  0u},
        {"Disj_1to1", "d_aic12R_aiv12W",  3u, 3u, 0u, 12u,  0u,  0u, 12u},
        {"Disj_1to1", "d_aiv12R_aic12W",  3u, 3u, 0u,  0u, 12u, 12u,  0u},
        {"Disj_1to1", "d_aic16R_aiv16W",  3u, 3u, 0u, 16u,  0u,  0u, 16u},
        {"Disj_1to1", "d_aiv16R_aic16W",  3u, 3u, 0u,  0u, 16u, 16u,  0u},

        {"Disj_2v1",  "d_aic8R_aiv4W",    3u, 3u, 0u,  8u,  0u,  0u,  4u},
        {"Disj_2v1",  "d_aiv8R_aic4W",    3u, 3u, 0u,  0u,  4u,  8u,  0u},
        {"Disj_2v1",  "d_aic4R_aiv8W",    3u, 3u, 0u,  4u,  0u,  0u,  8u},
        {"Disj_2v1",  "d_aiv4R_aic8W",    3u, 3u, 0u,  0u,  8u,  4u,  0u},
        {"Disj_2v1",  "d_aic16R_aiv8W",   3u, 3u, 0u, 16u,  0u,  0u,  8u},
        {"Disj_2v1",  "d_aiv16R_aic8W",   3u, 3u, 0u,  0u,  8u, 16u,  0u},
        {"Disj_2v1",  "d_aic8R_aiv16W",   3u, 3u, 0u,  8u,  0u,  0u, 16u},
        {"Disj_2v1",  "d_aiv8R_aic16W",   3u, 3u, 0u,  0u, 16u,  8u,  0u},
        {"Disj_2v1",  "d_aic20R_aiv10W",  3u, 3u, 0u, 20u,  0u,  0u, 10u},
        {"Disj_2v1",  "d_aiv20R_aic10W",  3u, 3u, 0u,  0u, 10u, 20u,  0u},
        {"Disj_2v1",  "d_aic10R_aiv20W",  3u, 3u, 0u, 10u,  0u,  0u, 20u},
        {"Disj_2v1",  "d_aiv10R_aic20W",  3u, 3u, 0u,  0u, 20u, 10u,  0u},

        {"Disj_3v1",  "d_aic24R_aiv8W",   3u, 3u, 0u, 24u,  0u,  0u,  8u},
        {"Disj_3v1",  "d_aiv24R_aic8W",   3u, 3u, 0u,  0u,  8u, 24u,  0u},
        {"Disj_3v1",  "d_aic8R_aiv24W",   3u, 3u, 0u,  8u,  0u,  0u, 24u},
        {"Disj_3v1",  "d_aiv8R_aic24W",   3u, 3u, 0u,  0u, 24u,  8u,  0u},

        // 3) Same-Core Shared-BIF Mix (layout=0): strict mirror AIC_R+AIV_W vs AIV_R+AIC_W
        {"SameBIF_1to1", "s_aic4R_aiv4W",   0u, 3u, 0u,  4u,  0u,  0u,  4u},
        {"SameBIF_1to1", "s_aiv4R_aic4W",   0u, 3u, 0u,  0u,  4u,  4u,  0u},
        {"SameBIF_1to1", "s_aic8R_aiv8W",   0u, 3u, 0u,  8u,  0u,  0u,  8u},
        {"SameBIF_1to1", "s_aiv8R_aic8W",   0u, 3u, 0u,  0u,  8u,  8u,  0u},
        {"SameBIF_1to1", "s_aic12R_aiv12W", 0u, 3u, 0u, 12u,  0u,  0u, 12u},
        {"SameBIF_1to1", "s_aiv12R_aic12W", 0u, 3u, 0u,  0u, 12u, 12u,  0u},
        {"SameBIF_1to1", "s_aic16R_aiv16W", 0u, 3u, 0u, 16u,  0u,  0u, 16u},
        {"SameBIF_1to1", "s_aiv16R_aic16W", 0u, 3u, 0u,  0u, 16u, 16u,  0u},
        {"SameBIF_1to1", "s_aic24R_aiv24W", 0u, 3u, 0u, 24u,  0u,  0u, 24u},
        {"SameBIF_1to1", "s_aiv24R_aic24W", 0u, 3u, 0u,  0u, 24u, 24u,  0u},
        {"SameBIF_1to1", "s_aic32R_aiv32W", 0u, 3u, 0u, 32u,  0u,  0u, 32u},
        {"SameBIF_1to1", "s_aiv32R_aic32W", 0u, 3u, 0u,  0u, 32u, 32u,  0u},

        {"SameBIF_2v1",  "s_aic16R_aiv8W",  0u, 3u, 0u, 16u,  0u,  0u,  8u},
        {"SameBIF_2v1",  "s_aiv16R_aic8W",  0u, 3u, 0u,  0u,  8u, 16u,  0u},
        {"SameBIF_2v1",  "s_aic8R_aiv16W",  0u, 3u, 0u,  8u,  0u,  0u, 16u},
        {"SameBIF_2v1",  "s_aiv8R_aic16W",  0u, 3u, 0u,  0u, 16u,  8u,  0u},
        {"SameBIF_2v1",  "s_aic32R_aiv16W", 0u, 3u, 0u, 32u,  0u,  0u, 16u},
        {"SameBIF_2v1",  "s_aiv32R_aic16W", 0u, 3u, 0u,  0u, 16u, 32u,  0u},
        {"SameBIF_2v1",  "s_aic16R_aiv32W", 0u, 3u, 0u, 16u,  0u,  0u, 32u},
        {"SameBIF_2v1",  "s_aiv16R_aic32W", 0u, 3u, 0u,  0u, 32u, 16u,  0u},

        // 4) Same-Core Shared-BIF Same-Direction (AIC + AIV both R, or both W)
        {"SameBIF_BothR", "sb_4R_4R",   0u, 3u, 0u,  4u,  0u,  4u,  0u},
        {"SameBIF_BothR", "sb_8R_8R",   0u, 3u, 0u,  8u,  0u,  8u,  0u},
        {"SameBIF_BothR", "sb_12R_12R", 0u, 3u, 0u, 12u,  0u, 12u,  0u},
        {"SameBIF_BothR", "sb_16R_16R", 0u, 3u, 0u, 16u,  0u, 16u,  0u},
        {"SameBIF_BothR", "sb_24R_24R", 0u, 3u, 0u, 24u,  0u, 24u,  0u},
        {"SameBIF_BothR", "sb_32R_32R", 0u, 3u, 0u, 32u,  0u, 32u,  0u},
        {"SameBIF_BothW", "sb_4W_4W",   0u, 3u, 0u,  0u,  4u,  0u,  4u},
        {"SameBIF_BothW", "sb_8W_8W",   0u, 3u, 0u,  0u,  8u,  0u,  8u},
        {"SameBIF_BothW", "sb_12W_12W", 0u, 3u, 0u,  0u, 12u,  0u, 12u},
        {"SameBIF_BothW", "sb_16W_16W", 0u, 3u, 0u,  0u, 16u,  0u, 16u},
        {"SameBIF_BothW", "sb_24W_24W", 0u, 3u, 0u,  0u, 24u,  0u, 24u},
        {"SameBIF_BothW", "sb_32W_32W", 0u, 3u, 0u,  0u, 32u,  0u, 32u},

        // 5) Scalable 3N-Engine (N = 4, 8, 12, 16, 24, 32 physical cores -> 12..96 engines)
        {"Mix3N_2R1W_AAv", "m3N4_2aivR_aicW",  4u, 3u, 2u,  4u, 0u, 0u, 0u},
        {"Mix3N_2R1W_AAv", "m3N8_2aivR_aicW",  4u, 3u, 2u,  8u, 0u, 0u, 0u},
        {"Mix3N_2R1W_AAv", "m3N12_2aivR_aicW", 4u, 3u, 2u, 12u, 0u, 0u, 0u},
        {"Mix3N_2R1W_AAv", "m3N16_2aivR_aicW", 4u, 3u, 2u, 16u, 0u, 0u, 0u},
        {"Mix3N_2R1W_AAv", "m3N24_2aivR_aicW", 4u, 3u, 2u, 24u, 0u, 0u, 0u},
        {"Mix3N_2R1W_AAv", "m3N32_2aivR_aicW", 4u, 3u, 2u, 32u, 0u, 0u, 0u},

        {"Mix3N_2R1W_CAv", "m3N4_aicAivR_W",   4u, 3u, 0u,  4u, 0u, 0u, 0u},
        {"Mix3N_2R1W_CAv", "m3N8_aicAivR_W",   4u, 3u, 0u,  8u, 0u, 0u, 0u},
        {"Mix3N_2R1W_CAv", "m3N12_aicAivR_W",  4u, 3u, 0u, 12u, 0u, 0u, 0u},
        {"Mix3N_2R1W_CAv", "m3N16_aicAivR_W",  4u, 3u, 0u, 16u, 0u, 0u, 0u},
        {"Mix3N_2R1W_CAv", "m3N24_aicAivR_W",  4u, 3u, 0u, 24u, 0u, 0u, 0u},
        {"Mix3N_2R1W_CAv", "m3N32_aicAivR_W",  4u, 3u, 0u, 32u, 0u, 0u, 0u},

        {"Mix3N_1R2W_C_2A","m3N4_aicR_2aivW",  4u, 3u, 1u,  4u, 0u, 0u, 0u},
        {"Mix3N_1R2W_C_2A","m3N8_aicR_2aivW",  4u, 3u, 1u,  8u, 0u, 0u, 0u},
        {"Mix3N_1R2W_C_2A","m3N12_aicR_2aivW", 4u, 3u, 1u, 12u, 0u, 0u, 0u},
        {"Mix3N_1R2W_C_2A","m3N16_aicR_2aivW", 4u, 3u, 1u, 16u, 0u, 0u, 0u},
        {"Mix3N_1R2W_C_2A","m3N24_aicR_2aivW", 4u, 3u, 1u, 24u, 0u, 0u, 0u},
        {"Mix3N_1R2W_C_2A","m3N32_aicR_2aivW", 4u, 3u, 1u, 32u, 0u, 0u, 0u},

        {"Mix3N_1R2W_A_CA","m3N4_aivR_aivAicW", 4u, 3u, 3u,  4u, 0u, 0u, 0u},
        {"Mix3N_1R2W_A_CA","m3N8_aivR_aivAicW", 4u, 3u, 3u,  8u, 0u, 0u, 0u},
        {"Mix3N_1R2W_A_CA","m3N12_aivR_aivAicW",4u, 3u, 3u, 12u, 0u, 0u, 0u},
        {"Mix3N_1R2W_A_CA","m3N16_aivR_aivAicW",4u, 3u, 3u, 16u, 0u, 0u, 0u},
        {"Mix3N_1R2W_A_CA","m3N24_aivR_aivAicW",4u, 3u, 3u, 24u, 0u, 0u, 0u},
        {"Mix3N_1R2W_A_CA","m3N32_aivR_aivAicW",4u, 3u, 3u, 32u, 0u, 0u, 0u},
    };

    std::vector<WorkerOutSlot> h_aiv(kMaxAIVCores), h_aic(kMaxAICores);
    BenchSyncCtrl zero_ctrl{};

    for (const auto& c : cfgs) {
        uint32_t d_aic_r = c.aic_r, d_aic_w = c.aic_w, d_aiv_r = c.aiv_r, d_aiv_w = c.aiv_w;
        uint32_t exp_cores = d_aic_r + d_aic_w + d_aiv_r + d_aiv_w;
        if (c.layout == 4u) {
            const uint32_t N = c.aic_r;
            exp_cores = 3u * N;
            if (c.smode == 0u)      { d_aic_r = N;  d_aic_w = 0u; d_aiv_r = N;     d_aiv_w = N; }
            else if (c.smode == 1u) { d_aic_r = N;  d_aic_w = 0u; d_aiv_r = 0u;    d_aiv_w = 2u*N; }
            else if (c.smode == 2u) { d_aic_r = 0u; d_aic_w = N;  d_aiv_r = 2u*N;  d_aiv_w = 0u; }
            else                    { d_aic_r = 0u; d_aic_w = N;  d_aiv_r = N;     d_aiv_w = N; }
        }
        BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0c_L2CapReadback);
        a.placement_mode = static_cast<uint32_t>(PlacementMode::kSpreadSub0);
        a.sub_mode = 26u;
        a.delay_us = 1u | ((c.layout & 0xFu) << 4u) | (2u << 8u) | ((c.n_st & 0xFu) << 12u);
        a.store_mode = c.smode;
        a.dut_cores = c.aic_r;
        a.dut_aux_cores = c.aic_w;
        a.int_cores = c.aiv_r;
        a.iters = c.aiv_w;

        struct Rec { double tot_bw, r_bw, w_bw, w_us; uint64_t rb, wb; bool ok; };
        std::vector<Rec> recs;
        for (int r = 0; r < 1 + trials; ++r) {
            ctx.flush_l2();
            CHECK_ACL(aclrtMemcpy(ctx.d_ctrl, sizeof(BenchSyncCtrl), &zero_ctrl, sizeof(BenchSyncCtrl), ACL_MEMCPY_HOST_TO_DEVICE));
            CHECK_ACL(aclrtMemset(ctx.d_aiv_out, kMaxAIVCores * sizeof(WorkerOutSlot), 0, kMaxAIVCores * sizeof(WorkerOutSlot)));
            CHECK_ACL(aclrtMemset(ctx.d_aic_out, kMaxAICores * sizeof(WorkerOutSlot), 0, kMaxAICores * sizeof(WorkerOutSlot)));
            CHECK_ACL(aclrtMemcpy(ctx.d_args, sizeof(BenchArgs), &a, sizeof(BenchArgs), ACL_MEMCPY_HOST_TO_DEVICE));
            struct { void* p; } kargs{ctx.d_args};
            CHECK_ACL(aclrtLaunchKernelWithHostArgs(ctx.fn_bench, kMaxAICores, ctx.stream, nullptr, &kargs, sizeof(kargs), nullptr, 0));
            CHECK_ACL(aclrtSynchronizeStream(ctx.stream));
            if (r == 0) continue;

            CHECK_ACL(aclrtMemcpy(h_aiv.data(), kMaxAIVCores * sizeof(WorkerOutSlot), ctx.d_aiv_out, kMaxAIVCores * sizeof(WorkerOutSlot), ACL_MEMCPY_DEVICE_TO_HOST));
            CHECK_ACL(aclrtMemcpy(h_aic.data(), kMaxAICores * sizeof(WorkerOutSlot), ctx.d_aic_out, kMaxAICores * sizeof(WorkerOutSlot), ACL_MEMCPY_DEVICE_TO_HOST));

            uint64_t min_s = ~0ull, max_e = 0ull, tot_b = 0ull, rb = 0ull, wb = 0ull;
            uint32_t act = 0u;
            auto acc = [&](const WorkerOutSlot& s, bool is_aic) {
                if (is_aic && s.role != 3u) return;
                if (!is_aic && s.role != 1u) return;
                ++act;
                if (s.t_start > 0ull && s.t_start < min_s) min_s = s.t_start;
                if (s.t_end > max_e) max_e = s.t_end;
                tot_b += s.bytes_moved;
                if (s.aux_cycles_a == 0ull) rb += s.bytes_moved;
                else wb += s.bytes_moved;
            };
            for (const auto& s : h_aiv) acc(s, false);
            for (const auto& s : h_aic) acc(s, true);
            const double w_us = (max_e > min_s) ? static_cast<double>(max_e - min_s) / kCyclesPerUs : 0.0;
            const double tbw = (w_us > 0.0) ? (static_cast<double>(tot_b) / (w_us * 1e3)) : 0.0;
            const double rbw = (w_us > 0.0) ? (static_cast<double>(rb) / (w_us * 1e3)) : 0.0;
            const double wbw = (w_us > 0.0) ? (static_cast<double>(wb) / (w_us * 1e3)) : 0.0;
            const bool ok = (act == exp_cores) && (rb + wb == tot_b) &&
                            (std::fabs((rbw + wbw) - tbw) < 1e-6);
            recs.push_back({tbw, rbw, wbw, w_us, rb, wb, ok});
        }
        std::sort(recs.begin(), recs.end(), [](const Rec& x, const Rec& y) { return x.tot_bw < y.tot_bw; });
        const Rec& m = recs[recs.size() / 2];
        bool all_ok = true;
        for (const auto& rr : recs) if (!rr.ok) all_ok = false;
        const double r_pct = (m.rb + m.wb > 0ull) ? (100.0 * static_cast<double>(m.rb) / static_cast<double>(m.rb + m.wb)) : 0.0;
        std::printf("#AICMIX,%s,%s,%u,%u,%u,%u,%u,%.1f,%.1f,%.1f,%.1f,%.2f,%s\n",
                    c.group, c.name, d_aic_r, d_aic_w, d_aiv_r, d_aiv_w, exp_cores,
                    m.tot_bw, m.r_bw, m.w_bw, r_pct, m.w_us, all_ok ? "OK" : "FAIL");
        std::fflush(stdout);
    }
}

void run_step1(BenchContext& ctx, int trials) {
    const uint32_t n_list[] = {1u, 2u, 4u, 8u, 12u, 16u, 22u, 32u};
    const uint32_t same_list[] = {1u, 0u};
    for (uint32_t cold = 0u; cold <= 1u; ++cold) {
        for (uint32_t same : same_list) {
            double base_n1 = 0.0;
            for (uint32_t n : n_list) {
                BenchArgs a = ctx.make_base_args(BenchCaseId::kStep1_TopkBcast);
                a.dut_cores = n;
                a.same_addr = same;
                a.cold_l2 = cold;
                a.l2_read_mode = 1u;
                a.iters = 1u;
                const auto ts = ctx.run_trials(a, cold ? 1 : 3, trials, false);
                if (n == 1u) base_n1 = ts.dut_p50_us;
                print_csv_row("Step1a",
                              std::string(same ? "same48K" : "dist48K") + (cold ? "_cold" : "_hot"),
                              n, same ? "SameAddr_48K" : "Distinct_48K", cold,
                              ProbeKind::kNone, 0u, ts, base_n1);
            }
        }
    }

    // SpreadSub0 (1 AIV per physical Block across 32 Blocks, no intra-Block BIU sharing)
    for (uint32_t same : same_list) {
        double base_n1 = 0.0;
        for (uint32_t n : n_list) {
            BenchArgs a = ctx.make_base_args(BenchCaseId::kStep1_TopkBcast);
            a.placement_mode = static_cast<uint32_t>(PlacementMode::kSpreadSub0);
            a.dut_cores = n;
            a.same_addr = same;
            a.cold_l2 = 0u;
            a.l2_read_mode = 1u;
            a.iters = 1u;
            const auto ts = ctx.run_trials(a, 3, trials, false);
            if (n == 1u) base_n1 = ts.dut_p50_us;
            print_csv_row("Step1a",
                          std::string(same ? "same48K_hot_sub0" : "dist48K_hot_sub0"),
                          n, same ? "SameAddr_Sub0" : "Distinct_Sub0", 0u,
                          ProbeKind::kNone, 0u, ts, base_n1);
        }
    }

    const ProbeKind probes[] = {
        ProbeKind::kProbeA_HbmRead, ProbeKind::kProbeC_L2HotRead, ProbeKind::kProbeD_L2WriteEvict
    };
    const uint32_t int_list[] = {4u, 8u, 16u, 24u, 32u};
    for (uint32_t cold = 0u; cold <= 1u; ++cold) {
        BenchArgs ab = ctx.make_base_args(BenchCaseId::kStep1_TopkBcast);
        ab.dut_cores = 16u;
        ab.same_addr = 1u;
        ab.cold_l2 = cold;
        ab.l2_read_mode = 1u;
        ab.iters = 1u;
        const auto base_ts = ctx.run_trials(ab, cold ? 1 : 3, trials, false);
        print_csv_row("Step1b", std::string("tx16_base") + (cold ? "_cold" : "_hot"),
                      16u, "SameAddr_48K", cold, ProbeKind::kNone, 0u, base_ts, base_ts.dut_p50_us);

        for (auto p : probes) {
            for (uint32_t ni : int_list) {
                BenchArgs a = ab;
                a.int_probe = static_cast<uint32_t>(p);
                a.int_cores = ni;
                const auto ts = ctx.run_trials(a, cold ? 1 : 2, trials, false);
                print_csv_row("Step1b", std::string("tx16_") + (cold ? "cold" : "hot"),
                              16u, "SameAddr_48K", cold, p, ni, ts, base_ts.dut_p50_us);
            }
        }
    }
}

void run_step2(BenchContext& ctx, int trials) {
    ctx.seed_step2_channels();
    const char* mode_names[6] = {
        "0_FullOverlap", "1_MTE2_VF_Only", "2_BindAll_34",
        "3_BindCached_28", "4_BindDev_6", "5_BindLdcgWarp_6"
    };

    for (uint32_t cold = 0u; cold <= 1u; ++cold) {
        double mte_base = 0.0;
        for (uint32_t m = 0u; m < 6u; ++m) {
            BenchArgs a = ctx.make_base_args(BenchCaseId::kStep2a_OverlapDecomp);
            a.dut_cores = 16u;
            a.sub_mode = m;
            a.cold_l2 = cold;
            const auto ts = ctx.run_trials(a, cold ? 1 : 3, trials, false);
            if (m == 1u) mte_base = ts.dut_p50_us;
            print_csv_row("Step2a", std::string("decomp_") + (cold ? "cold" : "hot"),
                          16u, mode_names[m], cold, ProbeKind::kNone, 0u, ts,
                          (m == 0u || m == 1u) ? mte_base : 0.0);
        }
    }

    const uint32_t test_modes[] = {0u, 2u, 4u, 5u};
    const ProbeKind probes[] = {
        ProbeKind::kProbeA_HbmRead, ProbeKind::kProbeC_L2HotRead, ProbeKind::kProbeD_L2WriteEvict
    };
    const uint32_t int_list[] = {8u, 16u, 32u};
    for (uint32_t m : test_modes) {
        BenchArgs ab = ctx.make_base_args(BenchCaseId::kStep2b_BindUnderProbe);
        ab.dut_cores = 16u;
        ab.sub_mode = m;
        ab.cold_l2 = 0u;
        const auto base_ts = ctx.run_trials(ab, 2, trials, false);
        print_csv_row("Step2b", "bind_base", 16u, mode_names[m], 0u,
                      ProbeKind::kNone, 0u, base_ts, base_ts.dut_p50_us);
        for (auto p : probes) {
            for (uint32_t ni : int_list) {
                BenchArgs a = ab;
                a.int_probe = static_cast<uint32_t>(p);
                a.int_cores = ni;
                const auto ts = ctx.run_trials(a, 2, trials, false);
                print_csv_row("Step2b", "bind_probe", 16u, mode_names[m], 0u,
                              p, ni, ts, base_ts.dut_p50_us);
            }
        }
    }

    // Cold-L2 Step 2b: verify whether high HBM load pushes cold bind() past the 4.8 us overlap window!
    struct ColdProbeCfg { ProbeKind p; uint32_t nc; };
    const ColdProbeCfg cold_probes[] = {
        {ProbeKind::kProbeA_HbmRead, 16u},
        {ProbeKind::kProbeA_HbmRead, 32u},
        {ProbeKind::kProbeN_NicSim,  8u},
        {ProbeKind::kProbeN_NicSim,  16u},
        {ProbeKind::kProbeD_L2WriteEvict, 16u},
        {ProbeKind::kProbeD_L2WriteEvict, 32u},
    };
    for (uint32_t m : {0u, 2u}) {
        BenchArgs ab = ctx.make_base_args(BenchCaseId::kStep2b_BindUnderProbe);
        ab.dut_cores = 16u;
        ab.sub_mode = m;
        ab.cold_l2 = 1u;
        const auto base_ts = ctx.run_trials(ab, 1, trials, false);
        print_csv_row("Step2b", "bind_cold_base", 16u, mode_names[m], 1u,
                      ProbeKind::kNone, 0u, base_ts, base_ts.dut_p50_us);
        for (const auto& cp : cold_probes) {
            BenchArgs a = ab;
            a.int_probe = static_cast<uint32_t>(cp.p);
            a.int_cores = cp.nc;
            const auto ts = ctx.run_trials(a, 1, trials, false);
            print_csv_row("Step2b", "bind_cold_probe", 16u, mode_names[m], 1u,
                          cp.p, cp.nc, ts, base_ts.dut_p50_us);
        }
    }
}

void run_step3(BenchContext& ctx, int trials) {
    // Step 3a: 4-AIV victim X1 copy (4 reps) under RX Helper asc_load_dev polling storms
    BenchArgs base = ctx.make_base_args(BenchCaseId::kStep3a_HelperPoll);
    base.dut_cores = 4u;
    base.dut_aux_cores = 0u;
    base.store_mode = static_cast<uint32_t>(StoreMode::kWriteThroughShare);
    base.iters = 4u;
    const auto base_ts = ctx.run_trials(base, 2, trials, false);
    print_csv_row("Step3a", "victim4_nopoll", 4u, "M0_WTShare_4rep", 0u,
                  ProbeKind::kNone, 0u, base_ts, base_ts.dut_p50_us);

    // 1) Sweep N_poll (4, 8, 10, 16, 26) at backoff=0: private vs shared single line
    const uint32_t np_list[] = {4u, 8u, 10u, 16u, 26u};
    for (uint32_t same : {0u, 1u}) {
        for (uint32_t np : np_list) {
            BenchArgs a = base;
            a.dut_aux_cores = np;
            a.same_addr = same;
            a.int_backoff_cyc = 0u;
            const auto ts = ctx.run_trials(a, 2, trials, false);
            print_csv_row("Step3a",
                          std::string(same ? "shared_bk0_P" : "priv_bk0_P") + std::to_string(np),
                          4u, same ? "Shared1Line" : "PrivateLines", 0u,
                          ProbeKind::kNone, np, ts, base_ts.dut_p50_us);
        }
    }

    // 2) Fixed 10 RX helpers (real 8c5164f vs 7e80032): sweep backoff & shared_mask
    struct PollCfg { const char* name; uint32_t bk; uint32_t mask; };
    const PollCfg pcfgs[] = {
        {"hybrid10_bk0_m0_7e80",   0u,  0u},
        {"hybrid10_bk16_m0",      16u,  0u},
        {"hybrid10_bk64_m0",      64u,  0u},
        {"hybrid10_bk0_m15",       0u, 15u},
        {"hybrid10_bk64_m15_8c5", 64u, 15u},
        {"hybrid10_bk256_m15",   256u, 15u},
        {"hybrid10_bk64_m63",     64u, 63u},
    };
    for (const auto& pc : pcfgs) {
        BenchArgs a = base;
        a.dut_aux_cores = 10u;
        a.same_addr = 2u;
        a.int_backoff_cyc = pc.bk;
        a.flush_during_gap = pc.mask;
        const auto ts = ctx.run_trials(a, 2, trials, false);
        print_csv_row("Step3a", pc.name, 4u, "Hybrid_10P", 0u,
                      ProbeKind::kNone, 10u, ts, base_ts.dut_p50_us);
    }

    // 3) HBM vs L2 queue attribution: 10 pollers (bk=0 m=0 vs bk=64 m=15) + ProbeA / ProbeN / ProbeC
    const ProbeKind attr_probes[] = {
        ProbeKind::kProbeA_HbmRead, ProbeKind::kProbeN_NicSim, ProbeKind::kProbeC_L2HotRead
    };
    for (auto p : attr_probes) {
        // Probe-only baseline (0 pollers)
        BenchArgs ap = base;
        ap.int_probe = static_cast<uint32_t>(p);
        ap.int_cores = 16u;
        const auto p_base = ctx.run_trials(ap, 2, trials, false);
        print_csv_row("Step3a", std::string("attr_0P_") + probe_name(p), 4u, "NoPoll_Base", 0u,
                      p, 16u, p_base, p_base.dut_p50_us);

        // + 10 pollers zero-backoff (7e80032)
        BenchArgs a0 = ap;
        a0.dut_aux_cores = 10u;
        a0.same_addr = 2u;
        a0.int_backoff_cyc = 0u;
        a0.flush_during_gap = 0u;
        const auto t0 = ctx.run_trials(a0, 2, trials, false);
        print_csv_row("Step3a", std::string("attr_10P_7e80_") + probe_name(p), 4u, "Poll10_bk0_m0", 0u,
                      p, 16u, t0, p_base.dut_p50_us);

        // + 10 pollers throttled (8c5164f)
        BenchArgs a1 = ap;
        a1.dut_aux_cores = 10u;
        a1.same_addr = 2u;
        a1.int_backoff_cyc = 64u;
        a1.flush_during_gap = 15u;
        const auto t1 = ctx.run_trials(a1, 2, trials, false);
        print_csv_row("Step3a", std::string("attr_10P_8c5_") + probe_name(p), 4u, "Poll10_bk64_m15", 0u,
                      p, 16u, t1, p_base.dut_p50_us);
    }

    // 4) Same-Block Paired Pollers (SpreadSub0: Victims on core 0..3 AIV0, Pollers on SAME core 0..3 AIV1!)
    //    Tests intra-Block BIU sharing + mixed atomic-write & asc_load_dev read on the same 64 B line.
    {
        BenchArgs sb_base = base;
        sb_base.placement_mode = static_cast<uint32_t>(PlacementMode::kSpreadSub0);
        sb_base.sub_mode = 1u;
        sb_base.dut_aux_cores = 0u;
        const auto sb_ts = ctx.run_trials(sb_base, 2, trials, false);
        print_csv_row("Step3a", "sameblk_nopoll", 4u, "SpreadSub0_4rep", 0u,
                      ProbeKind::kNone, 0u, sb_ts, sb_ts.dut_p50_us);

        struct SameBlkCfg { const char* name; uint32_t sub_mode; uint32_t same_addr; uint32_t bk; const char* tag; };
        const SameBlkCfg sb_cfgs[] = {
            {"sameblk_priv_bk0_P4",    1u, 0u,  0u, "SameBlk_Priv"},
            {"sameblk_shared_bk0_P4",  1u, 1u,  0u, "SameBlk_Shared"},
            {"sameblk_shared_bk64_P4", 1u, 1u, 64u, "SameBlk_Shared"},
            {"sameblk_atomicW_bk0_P4", 2u, 1u,  0u, "SameBlk_AtomW+R"},
            {"sameblk_atomicW_bk64_P4",2u, 1u, 64u, "SameBlk_AtomW+R"},
        };
        for (const auto& sc : sb_cfgs) {
            BenchArgs a = sb_base;
            a.sub_mode = sc.sub_mode;
            a.dut_aux_cores = 4u;
            a.same_addr = sc.same_addr;
            a.int_backoff_cyc = sc.bk;
            const auto ts = ctx.run_trials(a, 2, trials, false);
            print_csv_row("Step3a", sc.name, 4u, sc.tag, 0u,
                          ProbeKind::kNone, 4u, ts, sb_ts.dut_p50_us);
        }
    }

    // Step 3b: 6 RX Owners 32-thread SIMT asc_ldcg polling 64 ready_gm lines (hit vs writer invalidation)
    for (uint32_t writer : {0u, 1u}) {
        for (uint32_t bk : {0u, 16u, 64u, 256u}) {
            BenchArgs a = ctx.make_base_args(BenchCaseId::kStep3b_OwnerProbe);
            a.dut_cores = 4u;
            a.dut_aux_cores = 6u;
            a.sub_mode = writer;
            a.int_backoff_cyc = bk;
            a.store_mode = static_cast<uint32_t>(StoreMode::kWriteThroughShare);
            a.iters = 4u;
            const auto ts = ctx.run_trials(a, 2, trials, false);
            print_csv_row("Step3b",
                          std::string(writer ? "owner6_inv_bk" : "owner6_hit_bk") + std::to_string(bk),
                          4u, writer ? "Ldcg64_Writer" : "Ldcg64_Hit", 0u,
                          ProbeKind::kNone, 6u, ts, base_ts.dut_p50_us);
        }
    }
}

void run_step4d(BenchContext& ctx, int trials) {
    // Block A: Faithful fused_dc32 (t=36~47 us, NO concurrent Combine16!) composite ladder.
    // Combine runs strictly AFTER DEnd (~171 us) in fused_dc32; real concurrent HBM load at b=8 is:
    //   1) Pool W W1[1] L2-overflow dirty writeback (prewarm 72 MiB + 24 MiB Pool G = 96 MiB > 64-80 MiB L2 cap!)
    //   2) Pool G 32-AIC SharedGMM1 (~4-5 TB/s L2 read)
    //   3) Dispatch's own URMA NIC full-duplex DMA burst (4 AIV ~600 GB/s mean, 8 AIV ~1.2 TB/s peak burst)
    //   4) 10 RX helpers polling + Frag1 (run_len=1)
    struct CompCfg {
        const char* name;
        uint32_t mask;
        uint32_t w_cores;
        uint32_t w_prewarm_mib;
        uint32_t nic_cores;
    };
    const CompCfg ladder[] = {
        {"0_Base_Contig",               0u,                                                                         0u,  0u, 0u},
        {"1_W16_NoOvfl_24M",            kCompBitPoolW,                                                             16u, 24u, 0u},
        {"2_W16_Ovfl_72M",              kCompBitPoolW,                                                             16u, 72u, 0u},
        {"3_G32_Only",                  kCompBitPoolG,                                                              0u,  0u, 0u},
        {"4_W16_24M_plus_G32",          kCompBitPoolW | kCompBitPoolG,                                             16u, 24u, 0u},
        {"5_W16_72M_plus_G32",          kCompBitPoolW | kCompBitPoolG,                                             16u, 72u, 0u},
        {"6_NIC4_600G_Only",            kCompBitCombine,                                                            0u,  0u, 4u},
        {"7_NIC8_1200G_Only",           kCompBitCombine,                                                            0u,  0u, 8u},
        {"8_Fused_W72M_G32_NIC4",       kCompBitPoolW | kCompBitPoolG | kCompBitCombine,                           16u, 72u, 4u},
        {"9_Fused_W72M_G32_NIC8",       kCompBitPoolW | kCompBitPoolG | kCompBitCombine,                           16u, 72u, 8u},
        {"10_Fused_All_Poll10_Frag1",   kCompBitPoolW | kCompBitPoolG | kCompBitCombine | kCompBitPoll10 | kCompBitFrag1, 16u, 72u, 8u},
    };
    const StoreMode smodes[] = {
        StoreMode::kWriteThroughShare, StoreMode::kNormalLastVictim, StoreMode::kNotAllocClean
    };

    // Run with kRealFull5 placement so Pool W sits on core 0..15 AIV0, NIC sim sits on core 0..15 AIV1,
    // Pool D DUT + Poll10 sit on core 16..31, and Pool G sits on all 32 AICs.
    for (auto sm : smodes) {
        double sm_base = 0.0;
        for (const auto& cc : ladder) {
            BenchArgs a = ctx.make_base_args(BenchCaseId::kStep4d_X1Composite);
            a.placement_mode = static_cast<uint32_t>(PlacementMode::kRealFull5);
            a.dut_cores = 4u;
            a.dut_aux_cores = cc.w_cores;
            a.int_cores = cc.nic_cores;
            a.sweep_bytes = static_cast<uint64_t>(cc.w_prewarm_mib) * 1024ull * 1024ull;
            a.sub_mode = cc.mask;
            a.store_mode = static_cast<uint32_t>(sm);
            a.cold_l2 = 1u;
            const uint32_t total_int = cc.w_cores + ((cc.mask & kCompBitPoolG) ? 32u : 0u) +
                                       cc.nic_cores + ((cc.mask & kCompBitPoll10) ? 10u : 0u);
            const auto ts = ctx.run_trials(a, 1, trials, false);
            if (cc.mask == 0u) sm_base = ts.dut_p50_us;
            print_csv_row("Step4d", cc.name, 4u, std::string(store_name(sm)) + "_FusedDC32", 1u,
                          (cc.mask & kCompBitPoolW) ? ProbeKind::kProbeW_WeightSim :
                          ((cc.mask & kCompBitCombine) ? ProbeKind::kProbeN_NicSim : ProbeKind::kNone),
                          total_int, ts, sm_base);
        }
    }

    // Block B: Pool W core-count sweep (4 / 8 / 12 / 16 AIV0) vs 32-AIC Pool G + 4-AIV Pool D (M0_WTShare)
    // Directly gives optimal Pool W pacing (--gmm-opt) under both W1[0] (24 MiB) and W1[1] overflow (72 MiB)!
    struct WSweepCfg { const char* tag; uint32_t prewarm_mib; uint32_t nic_cores; };
    const WSweepCfg wcfgs[] = {
        {"W_NoOvfl24M_G32",       24u, 0u},
        {"W_Ovfl72M_G32",         72u, 0u},
        {"W_Ovfl72M_G32_NIC4",    72u, 4u},
        {"W_Ovfl72M_G32_NIC8",    72u, 8u},
    };
    const uint32_t w_list[] = {4u, 8u, 12u, 16u};
    for (const auto& wc : wcfgs) {
        double base_4c = 0.0;
        for (uint32_t nw : w_list) {
            BenchArgs a = ctx.make_base_args(BenchCaseId::kStep4d_X1Composite);
            a.placement_mode = static_cast<uint32_t>(PlacementMode::kRealFull5);
            a.dut_cores = 4u;
            a.dut_aux_cores = nw;
            a.int_cores = wc.nic_cores;
            a.sweep_bytes = static_cast<uint64_t>(wc.prewarm_mib) * 1024ull * 1024ull;
            a.sub_mode = kCompBitPoolW | kCompBitPoolG | ((wc.nic_cores > 0u) ? kCompBitCombine : 0u);
            a.store_mode = static_cast<uint32_t>(StoreMode::kWriteThroughShare);
            a.cold_l2 = 1u;
            const auto ts = ctx.run_trials(a, 1, trials, false);
            if (nw == 4u) base_4c = ts.dut_p50_us;
            print_csv_row("Step4d_WSweep",
                          std::string(wc.tag) + "_W" + std::to_string(nw),
                          4u, "M0_WTShare_FusedDC32", 1u,
                          ProbeKind::kProbeW_WeightSim, nw + 32u + wc.nic_cores, ts, base_4c);
        }
    }
}

void run_step4(BenchContext& ctx, int trials) {
    // Step 4a
    {
        const uint32_t ks[] = {1u, 2u, 4u, 8u};
        double base_k4 = 0.0;
        for (uint32_t k : ks) {
            BenchArgs a = ctx.make_base_args(BenchCaseId::kStep4a_X1Copy);
            a.dut_cores = k;
            a.num_blocks = 1u;
            a.store_mode = static_cast<uint32_t>(StoreMode::kWriteThroughShare);
            const auto ts = ctx.run_trials(a, 2, trials, false);
            if (k == 4u) base_k4 = ts.dut_p50_us;
            print_csv_row("Step4a", "1blk_K" + std::to_string(k), k, "M0_WTShare",
                          0u, ProbeKind::kNone, 0u, ts, base_k4);
        }
        const uint32_t blks[] = {1u, 2u, 4u, 6u};
        for (uint32_t nb : blks) {
            BenchArgs a = ctx.make_base_args(BenchCaseId::kStep4a_X1Copy);
            a.dut_cores = nb * 4u;
            a.num_blocks = nb;
            a.store_mode = static_cast<uint32_t>(StoreMode::kWriteThroughShare);
            const auto ts = ctx.run_trials(a, 2, trials, false);
            print_csv_row("Step4a", std::to_string(nb) + "blks_4each", nb * 4u, "M0_WTShare",
                          0u, ProbeKind::kNone, 0u, ts, base_k4);
        }
    }

    // Step 4b
    {
        const StoreMode smodes[] = {
            StoreMode::kWriteThroughShare, StoreMode::kNormalLastVictim,
            StoreMode::kNotAllocClean, StoreMode::kNormalFirstVictim
        };
        struct ProbeCfg { ProbeKind p; uint32_t cores; };
        const ProbeCfg pcfgs[] = {
            {ProbeKind::kNone, 0u},
            {ProbeKind::kProbeN_NicSim, 8u},
            {ProbeKind::kProbeA_HbmRead, 16u},
            {ProbeKind::kProbeB_HbmWrite, 16u},
            {ProbeKind::kProbeC_L2HotRead, 16u},
            {ProbeKind::kProbeD_L2WriteEvict, 16u},
            {ProbeKind::kProbeD_L2WriteEvict, 24u},
        };
        for (auto sm : smodes) {
            double sm_base = 0.0;
            for (const auto& pc : pcfgs) {
                BenchArgs a = ctx.make_base_args(BenchCaseId::kStep4a_X1Copy);
                a.dut_cores = 4u;
                a.num_blocks = 1u;
                a.store_mode = static_cast<uint32_t>(sm);
                a.int_probe = static_cast<uint32_t>(pc.p);
                a.int_cores = pc.cores;
                a.cold_l2 = (pc.p == ProbeKind::kProbeD_L2WriteEvict) ? 1u : 0u;
                const auto ts = ctx.run_trials(a, 2, trials, false);
                if (pc.p == ProbeKind::kNone) sm_base = ts.dut_p50_us;
                print_csv_row("Step4b", "x1_4core_probe", 4u, store_name(sm),
                              a.cold_l2, pc.p, pc.cores, ts, sm_base);
            }
        }
    }

    // Step 4c
    {
        const uint32_t kaic_list[] = {1u, 2u, 4u, 8u, 9u, 16u, 32u};
        struct HandoffCfg {
            const char* name; StoreMode st; uint32_t ld_mode; uint32_t sub_mode;
            uint32_t delay_us; uint32_t flush_gap; uint32_t int_cores;
        };
        const HandoffCfg hcfgs[] = {
            {"L2Write_AllHit_0us",      StoreMode::kNormalLastVictim, 0u, 0u,  0u, 0u,  0u},
            {"WTShare_AllHit_0us",      StoreMode::kWriteThroughShare,0u, 0u,  0u, 0u,  0u},
            {"L2Write_25us_ProbeD16",   StoreMode::kNormalLastVictim, 0u, 0u, 25u, 1u, 16u},
            {"HBMWrite_ConcL2Fill_0us", StoreMode::kNotAllocClean,    0u, 0u,  0u, 0u,  0u},
            {"HBMWrite_Prefetch1_0us",  StoreMode::kNotAllocClean,    0u, 1u,  0u, 0u,  0u},
            {"HBMWrite_DirectHBM_0us",  StoreMode::kNotAllocClean,    2u, 0u,  0u, 0u,  0u},
        };
        for (const auto& hc : hcfgs) {
            double base_k1 = 0.0;
            for (uint32_t ka : kaic_list) {
                BenchArgs a = ctx.make_base_args(BenchCaseId::kStep4c_X1HandoffGmm);
                a.dut_cores = ka;
                a.dut_aux_cores = 4u;
                a.store_mode = static_cast<uint32_t>(hc.st);
                a.l2_read_mode = hc.ld_mode;
                a.sub_mode = hc.sub_mode;
                a.delay_us = hc.delay_us;
                a.flush_during_gap = hc.flush_gap;
                a.int_probe = hc.flush_gap ? static_cast<uint32_t>(ProbeKind::kProbeD_L2WriteEvict)
                                           : static_cast<uint32_t>(ProbeKind::kNone);
                a.int_cores = hc.int_cores;
                a.cold_l2 = 1u;
                const auto ts = ctx.run_trials(a, 1, trials, true);
                if (ka == 1u) base_k1 = ts.dut_p50_us;
                print_csv_row("Step4c", hc.name, ka, store_name(hc.st), 1u,
                              static_cast<ProbeKind>(a.int_probe), a.int_cores, ts, base_k1);
            }
        }
    }

    run_step4d(ctx, trials);
}

void run_step5(BenchContext& ctx, int trials) {
    // Step 5a: 16 TX AIV reading 24 KiB topk_weights (cached scatter vs 24K MTE2->UB vs uncached)
    const char* wgt_modes[3] = {"0_CachedScatter_384", "1_MTE2_24K_to_UB", "2_UncachedDev_384"};
    for (uint32_t cold : {0u, 1u}) {
        double base_m0 = 0.0;
        for (uint32_t m = 0u; m < 3u; ++m) {
            BenchArgs a = ctx.make_base_args(BenchCaseId::kStep5a_TopkWeights);
            a.dut_cores = 16u;
            a.sub_mode = m;
            a.cold_l2 = cold;
            const auto ts = ctx.run_trials(a, cold ? 1 : 2, trials, false);
            if (m == 0u) base_m0 = ts.dut_p50_us;
            print_csv_row("Step5a", std::string("wgt24K_") + (cold ? "cold" : "hot"),
                          16u, wgt_modes[m], cold, ProbeKind::kNone, 0u, ts, base_m0);
        }
    }

    // Step 5b: Multi-core GM atomic_add & atomic_cas duration scaling on a single 64 B line
    const uint32_t n_list[] = {1u, 2u, 4u, 8u, 16u, 26u};
    for (uint32_t sm : {0u, 1u}) {
        const char* label = (sm == 0u) ? "AtomicAdd32" : "AtomicCAS_Loop";
        double base_n1 = 0.0;
        for (uint32_t n : n_list) {
            BenchArgs a = ctx.make_base_args(BenchCaseId::kStep5b_AtomicScale);
            a.dut_cores = n;
            a.sub_mode = sm;
            a.iters = 32u;  // 32 ops/core (so 26 cores = 832 total contended ops)
            const auto ts = ctx.run_trials(a, 2, trials, false);
            if (n == 1u) base_n1 = ts.dut_p50_us;
            print_csv_row("Step5b", std::string(label) + "_N" + std::to_string(n),
                          n, label, 0u, ProbeKind::kNone, 0u, ts, base_n1);
        }
        // Also test N=8 under ProbeA (HBM) and ProbeC (L2)
        for (auto p : {ProbeKind::kProbeA_HbmRead, ProbeKind::kProbeC_L2HotRead}) {
            BenchArgs a = ctx.make_base_args(BenchCaseId::kStep5b_AtomicScale);
            a.dut_cores = 8u;
            a.sub_mode = sm;
            a.iters = 32u;
            a.int_probe = static_cast<uint32_t>(p);
            a.int_cores = 16u;
            const auto ts = ctx.run_trials(a, 2, trials, false);
            print_csv_row("Step5b", std::string(label) + "_N8_" + probe_name(p),
                          8u, label, 0u, p, 16u, ts, base_n1);
        }
    }
}

void run_step6(BenchContext& ctx, int trials) {
    // Step 6a (A1): TX Wave-0 e0 WQE build + kWriteThroughShare flush + DSB_DDR + sq_head under W1[0]/W1[1]+G32
    // AuxA = VF build us, AuxB = WQE WT flush + DSB_DDR + sq_head us
    {
        struct TxE0Cfg { const char* name; uint32_t mask; uint32_t prewarm_mib; uint32_t int_cores; };
        const TxE0Cfg cfgs[] = {
            {"tx_e0_base",          0u,                             0u,  0u},
            {"tx_e0_W16_24M",       kCompBitPoolW,                 24u, 16u},
            {"tx_e0_W16_24M_G32",   kCompBitPoolW | kCompBitPoolG, 24u, 48u},
            {"tx_e0_W16_72M_G32",   kCompBitPoolW | kCompBitPoolG, 72u, 48u},
        };
        for (uint32_t cold : {0u, 1u}) {
            double base_us = 0.0;
            for (const auto& cc : cfgs) {
                BenchArgs a = ctx.make_base_args(BenchCaseId::kStep6a_TxE0Flush);
                a.placement_mode = static_cast<uint32_t>(PlacementMode::kRealFull5);
                a.dut_cores = 16u;
                a.sub_mode = cc.mask;
                a.sweep_bytes = static_cast<uint64_t>(cc.prewarm_mib) * 1024ull * 1024ull;
                a.cold_l2 = cold;
                const auto ts = ctx.run_trials(a, 1, trials, false);
                if (cc.mask == 0u) base_us = ts.dut_p50_us;
                print_csv_row("Step6a", std::string(cc.name) + (cold ? "_cold" : "_hot"),
                              16u, "VF_e0+WT8K+DSB", cold,
                              (cc.mask & kCompBitPoolW) ? ProbeKind::kProbeW_WeightSim : ProbeKind::kNone,
                              cc.int_cores, ts, base_us);
            }
        }
    }

    // Step 6b (A2 + A3): Full execute_split32_chunk_copy (ChunkMeta + Copy + rem_chunks + pending + b8/b9 + M3 Poll)
    // AuxA = exact atomic tail us (dsb_ddr + rem_chunks + XReady + pending), AuxB = exact ChunkMeta load us!
    {
        constexpr uint32_t kFullFused = kCompBitPoolW | kCompBitPoolG | kCompBitCombine;
        constexpr uint32_t kMetaAtom = kRxFlagChunkMeta | kRxFlagRemAtomic;
        struct RxCfg {
            const char* name;
            uint32_t dut_cores;
            uint32_t num_blocks;
            uint32_t cmask;
            uint32_t rx_flags;
            uint32_t int_cores;
            const char* tag;
        };
        const RxCfg cfgs[] = {
            // Unloaded standalone 4c vs 8c check (M6 4.04 -> 4.43 us)
            {"rx_base_1blk_4c_pure",        4u, 1u, 0u,                                             0u,                          0u, "Base_Pure"},
            {"rx_base_1blk_4c_full",        4u, 1u, kCompBitFrag1,                                  kMetaAtom,                   0u, "Base_Meta+Atom"},
            {"rx_base_1blk_8c_pure",        8u, 1u, 0u,                                             0u,                          0u, "Base_Pure"},
            {"rx_base_1blk_8c_full",        8u, 1u, kCompBitFrag1,                                  kMetaAtom,                   0u, "Base_Meta+Atom"},
            // Full fused_dc32 load (W16 72M ovfl + G32 + NIC8): isolate ChunkMeta, rem_chunks, b8+b9 overlap, & M3 Poll
            {"rx_fused_1blk_4c_pure",       4u, 1u, kFullFused,                                     0u,                         56u, "Fused_Pure"},
            {"rx_fused_1blk_4c_meta_atom",  4u, 1u, kFullFused | kCompBitFrag1,                     kMetaAtom,                  56u, "Fused_Meta+Atom"},
            {"rx_fused_1blk_4c_poll8c5",    4u, 1u, kFullFused | kCompBitFrag1 | kCompBitPoll10,    kMetaAtom,                  66u, "Fused_Poll8c5"},
            {"rx_fused_1blk_4c_poll7e80",   4u, 1u, kFullFused | kCompBitFrag1 | kCompBitPoll10,    kMetaAtom | kRxFlagPoll7e80,66u, "Fused_Poll7e80"},
            {"rx_fused_2blk_8c_pure",       8u, 2u, kFullFused,                                     0u,                         56u, "Fused_2Blk_Pure"},
            {"rx_fused_2blk_8c_meta_atom",  8u, 2u, kFullFused | kCompBitFrag1,                     kMetaAtom,                  56u, "Fused_2Blk_Full"},
            {"rx_fused_2blk_8c_poll8c5",    8u, 2u, kFullFused | kCompBitFrag1 | kCompBitPoll10,    kMetaAtom,                  66u, "Fused_2Blk_8c5"},
            {"rx_fused_2blk_8c_poll7e80",   8u, 2u, kFullFused | kCompBitFrag1 | kCompBitPoll10,    kMetaAtom | kRxFlagPoll7e80,66u, "Fused_2Blk_7e80"},
            {"rx_fused_1blk_8c_meta_atom",  8u, 1u, kFullFused | kCompBitFrag1,                     kMetaAtom,                  56u, "Fused_1Blk8c_Full"},
        };
        double base_4c = 0.0;
        for (const auto& rc : cfgs) {
            BenchArgs a = ctx.make_base_args(BenchCaseId::kStep6b_RxFullCopy);
            a.placement_mode = static_cast<uint32_t>(PlacementMode::kRealFull5);
            a.dut_cores = rc.dut_cores;
            a.num_blocks = rc.num_blocks;
            a.sub_mode = rc.cmask;
            a.delay_us = rc.rx_flags;
            a.int_cores = 8u;  // NIC8 (1.38 TB/s peak burst) when kCompBitCombine is set
            a.sweep_bytes = 72ull * 1024ull * 1024ull;  // W1[1] L2 overflow
            a.store_mode = static_cast<uint32_t>(StoreMode::kWriteThroughShare);
            a.cold_l2 = 1u;
            const auto ts = ctx.run_trials(a, 1, trials, false);
            if (std::strcmp(rc.name, "rx_base_1blk_4c_pure") == 0) base_4c = ts.dut_p50_us;
            print_csv_row("Step6b", rc.name, rc.dut_cores, rc.tag, 1u,
                          (rc.cmask & kCompBitPoolW) ? ProbeKind::kProbeW_WeightSim : ProbeKind::kNone,
                          rc.int_cores, ts, base_4c);
        }
    }

    // Step 6c (A4-1): True 96-core (32 AIC + 64 AIV) simultaneous t=0 cold startup vs 16 TX cold 48 KiB topk_idx
    {
        struct StartCfg { const char* name; uint32_t mode; const char* tag; };
        const StartCfg cfgs[] = {
            {"cold96_tx16_alone",           0u, "TX16_Alone"},
            {"cold96_all_read_cfg4K",       1u, "96c_Cfg4K"},
            {"cold96_cfg4K_plus_stk2K",     2u, "96c_Cfg4K+Stk2K"},
            {"cold96_cfg4K_plus_stk4K",     3u, "96c_Cfg4K+Stk4K"},
        };
        double base_us = 0.0;
        for (const auto& sc : cfgs) {
            BenchArgs a = ctx.make_base_args(BenchCaseId::kStep6c_Cold96Startup);
            a.placement_mode = static_cast<uint32_t>(PlacementMode::kPacked);
            a.dut_cores = 16u;
            a.sub_mode = sc.mode;
            a.cold_l2 = 1u;
            const auto ts = ctx.run_trials(a, 1, trials, false);
            if (sc.mode == 0u) base_us = ts.dut_p50_us;
            print_csv_row("Step6c", sc.name, 16u, sc.tag, 1u,
                          ProbeKind::kNone, (sc.mode == 0u) ? 0u : 80u, ts, base_us);
        }
    }

    // Step 6d (A5): Direct measurement of Pool W barrier_count GM atomic barrier under W1[1] + G32 + NIC8
    // AuxA = avg single barrier us, AuxB = max single barrier us!
    {
        struct BarCfg { const char* name; uint32_t cmask; uint32_t int_cores; };
        const BarCfg bcfgs[] = {
            {"poolw_bar_alone",     0u,                             0u},
            {"poolw_bar_G32",       kCompBitPoolG,                 32u},
            {"poolw_bar_G32_NIC8",  kCompBitPoolG | kCompBitCombine, 40u},
        };
        const uint32_t w_list[] = {4u, 8u, 12u, 16u};
        for (const auto& bc : bcfgs) {
            double base_4c = 0.0;
            for (uint32_t nw : w_list) {
                BenchArgs a = ctx.make_base_args(BenchCaseId::kStep6d_PoolWBarrier);
                a.placement_mode = static_cast<uint32_t>(PlacementMode::kRealFull5);
                a.dut_cores = nw;
                a.sub_mode = bc.cmask;
                a.int_cores = 8u;
                a.cold_l2 = 1u;
                const auto ts = ctx.run_trials(a, 1, trials, false);
                if (nw == 4u) base_4c = ts.dut_p50_us;
                print_csv_row("Step6d", std::string(bc.name) + "_W" + std::to_string(nw),
                              nw, "PoolW_Bar8x", 1u,
                              (bc.cmask & kCompBitCombine) ? ProbeKind::kProbeN_NicSim : ProbeKind::kNone,
                              bc.int_cores, ts, base_4c);
            }
        }
    }
}

}  // namespace

int main(int argc, char** argv) {
    if (argc < 3) {
        std::fprintf(stderr,
                     "Usage: %s <mem_microbench.o> <device_id> [--step all|0|0c|1|2|3|4|4d|5|6] [--trials N]\n",
                     argv[0]);
        return 1;
    }
    const char* bin_path = argv[1];
    const int device_id = std::atoi(argv[2]);
    std::string step = "all";
    int trials = 15;

    for (int i = 3; i < argc; ++i) {
        if (std::strcmp(argv[i], "--step") == 0 && i + 1 < argc) {
            step = argv[++i];
        } else if (std::strcmp(argv[i], "--trials") == 0 && i + 1 < argc) {
            trials = std::atoi(argv[++i]);
        }
    }
    if (trials < 3) trials = 3;

    BenchContext ctx;
    ctx.init(bin_path, device_id);
    print_csv_header();

    if (step == "all" || step == "0")  run_step0(ctx, trials);
    if (step == "0c")                  run_step0c(ctx, trials);
    if (step == "0w")                  run_step0w(ctx, trials);
    if (step == "0x")                  run_step0x(ctx, trials);
    if (step == "0p")                  run_step0p(ctx, trials);
    if (step == "0s")                  run_step0s(ctx, trials);
    if (step == "0u")                  run_step0u(ctx, trials);
    if (step == "0g")                  run_step0g(ctx, trials);
    if (step == "0h")                  run_step0h(ctx, trials);
    if (step == "0d")                  run_step0d(ctx, trials);
    if (step == "0q")                  run_step0q(ctx, trials);
    if (step == "0t")                  run_step0t(ctx, trials);
    if (step == "0y")                  run_step0y(ctx, trials);
    if (step == "0z")                  run_step0z(ctx, trials);
    if (step == "0r")                  run_step0r(ctx, trials);
    if (step == "0k")                  run_step0k(ctx, trials);
    if (step == "0m")                  run_step0m(ctx, trials);
    if (step == "0v")                  run_step0v(ctx, trials);
    if (step == "0n")                  run_step0n(ctx, trials);
    if (step == "0f")                  run_step0f(ctx, trials);
    if (step == "0e")                  run_step0e(ctx, trials);
    if (step == "0w1")                 run_step0w1(ctx, trials);
    if (step == "0pmu")                run_step0pmu(ctx);
    if (step == "0audit")              run_step0audit(ctx);
    if (step == "0rev")                run_step0rev(ctx, trials);
    if (step == "0scale")              run_step0scale(ctx, trials);
    if (step == "0aicmix")             run_step0aicmix(ctx, trials);
    if (step == "all" || step == "1")  run_step1(ctx, trials);
    if (step == "all" || step == "2")  run_step2(ctx, trials);
    if (step == "all" || step == "3")  run_step3(ctx, trials);
    if (step == "all" || step == "4")  run_step4(ctx, trials);
    if (step == "4d")                  run_step4d(ctx, trials);
    if (step == "all" || step == "5")  run_step5(ctx, trials);
    if (step == "all" || step == "6")  run_step6(ctx, trials);

    ctx.destroy();
    return 0;
}
