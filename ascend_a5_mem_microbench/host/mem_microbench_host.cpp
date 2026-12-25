// Copyright (c) 2026, MegaMoE Single-NPU Memory Contention Microbenchmark Suite.
// Single-card Ascend A5 ACL host runner for Step 0, 1, 2, 4 (Step 3 & 5 slots reserved).
// Outputs clean machine-readable CSV rows so run_suite.py can format Markdown summary tables.

#include <acl/acl.h>
#include <algorithm>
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
    double aux_a_p50_us = 0.0;
    double aux_b_p50_us = 0.0;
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
    void* d_dut_src = nullptr;   // 16 MiB (topk_idx / inbox blocks)
    void* d_dut_dst = nullptr;   // 16 MiB (x1_pool / CompactChannelSim)
    void* d_dut_aux = nullptr;   // 4 MiB  (sf1_pool / queue head/tail scalars)
    void* d_int_a = nullptr;     // 256 MiB (Probe A & L2 flush)
    void* d_int_b = nullptr;     // 128 MiB (Probe B / Probe D / Step 0b)
    void* d_int_hot = nullptr;   // 8 MiB   (Probe C hot L2)

    static constexpr uint64_t kIntBufBytes = 128ull * 1024ull * 1024ull;
    static constexpr uint64_t kFlushBytes = 256ull * 1024ull * 1024ull;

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
        CHECK_ACL(aclrtMalloc(&d_int_hot, 8ull * 1024ull * 1024ull, ACL_MEM_MALLOC_HUGE_FIRST));

        // Seed topk_idx (valid expert ids 0..383) into d_dut_src (first 4 MiB for distinct-addr mode)
        {
            std::vector<uint64_t> h_topk(4ull * 1024ull * 1024ull / sizeof(uint64_t));
            for (size_t i = 0; i < h_topk.size(); ++i) {
                h_topk[i] = static_cast<uint64_t>((i * 73u + 19u) % 384u);
            }
            CHECK_ACL(aclrtMemcpy(d_dut_src, h_topk.size() * sizeof(uint64_t),
                                  h_topk.data(), h_topk.size() * sizeof(uint64_t),
                                  ACL_MEMCPY_HOST_TO_DEVICE));
        }

        // Seed 32 x CompactChannelSim into d_dut_dst for Step 2 (re-seeded if overwritten by Step 4)
        seed_step2_channels();

        // Seed non-zero pattern into d_int_hot
        {
            std::vector<uint8_t> h_hot(8ull * 1024ull * 1024ull, 0x3cu);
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
        struct { void* buf; uint64_t bytes; } fargs{d_int_a, kFlushBytes};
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
        std::vector<double> int_gbps;
        std::vector<double> aux_a_us;
        std::vector<double> aux_b_us;
        uint64_t total_dut_bytes = 0ull;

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

            // Collect DUT stats
            uint64_t min_start = ~0ull, max_end = 0ull;
            uint64_t min_dur = ~0ull, max_dur = 0ull;
            uint64_t sum_bytes = 0ull;
            uint64_t max_aux_a = 0ull, max_aux_b = 0ull;

            const auto& dut_vec = dut_is_aic ? h_aic : h_aiv;
            const uint32_t want_role =
                (base_args.case_id == static_cast<uint32_t>(BenchCaseId::kStep0a_ProbeCalib))
                    ? 2u
                    : (dut_is_aic ? 3u : 1u);

            for (const auto& s : dut_vec) {
                if (s.role != want_role) continue;
                if (s.t_start > 0ull && s.t_start < min_start) min_start = s.t_start;
                if (s.t_end > max_end) max_end = s.t_end;
                if (s.dur_cycles < min_dur) min_dur = s.dur_cycles;
                if (s.dur_cycles > max_dur) max_dur = s.dur_cycles;
                sum_bytes += s.bytes_moved;
                if (s.aux_cycles_a > max_aux_a) max_aux_a = s.aux_cycles_a;
                if (s.aux_cycles_b > max_aux_b) max_aux_b = s.aux_cycles_b;
            }
            // For Step 4c, also capture producer AIV max duration into aux_a
            if (base_args.case_id == static_cast<uint32_t>(BenchCaseId::kStep4c_X1HandoffGmm)) {
                uint64_t prod_max = 0ull;
                for (const auto& s : h_aiv) {
                    if (s.role == 1u && s.dur_cycles > prod_max) prod_max = s.dur_cycles;
                }
                if (max_aux_a == 0ull) max_aux_a = prod_max;
            }

            if (max_end > min_start) {
                wall_us.push_back(static_cast<double>(max_end - min_start) / kCyclesPerUs);
            } else {
                wall_us.push_back(static_cast<double>(max_dur) / kCyclesPerUs);
            }
            skew_us.push_back((max_dur >= min_dur && min_dur != ~0ull)
                                  ? static_cast<double>(max_dur - min_dur) / kCyclesPerUs
                                  : 0.0);
            aux_a_us.push_back(static_cast<double>(max_aux_a) / kCyclesPerUs);
            aux_b_us.push_back(static_cast<double>(max_aux_b) / kCyclesPerUs);
            total_dut_bytes = sum_bytes;

            // Collect live interferer aggregate bandwidth (excluding Step 0a where interferer IS DUT)
            if (base_args.case_id != static_cast<uint32_t>(BenchCaseId::kStep0a_ProbeCalib) &&
                base_args.int_cores > 0u) {
                double agg_gbps = 0.0;
                for (uint32_t i = 32u; i < kMaxAIVCores; ++i) {
                    if (h_aiv[i].role == 2u && h_aiv[i].dur_cycles > 0ull) {
                        const double dur_s = static_cast<double>(h_aiv[i].dur_cycles) / 1e9;
                        agg_gbps += (static_cast<double>(h_aiv[i].bytes_moved) / 1e9) / dur_s;
                    }
                }
                int_gbps.push_back(agg_gbps);
            } else {
                int_gbps.push_back(0.0);
            }
        }

        TrialStats ts{};
        ts.dut_p50_us = percentile(wall_us, 0.50);
        ts.dut_p95_us = percentile(wall_us, 0.95);
        ts.dut_max_us = percentile(wall_us, 1.00);
        ts.core_skew_us = percentile(skew_us, 0.50);
        ts.int_bw_gbps = percentile(int_gbps, 0.50);
        ts.aux_a_p50_us = percentile(aux_a_us, 0.50);
        ts.aux_b_p50_us = percentile(aux_b_us, 0.50);
        ts.dut_bytes_total = total_dut_bytes;
        if (ts.dut_p50_us > 0.0) {
            ts.dut_bw_gbps = (static_cast<double>(total_dut_bytes) / 1e9) / (ts.dut_p50_us / 1e6);
        }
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
        ts.aux_a_p50_us, ts.aux_b_p50_us, delta, slow_pct);
    std::fflush(stdout);
}

void run_step0(BenchContext& ctx, int trials) {
    // Step 0a: Calibrate Probe A, B, C, D, N across core counts
    const ProbeKind probes[] = {
        ProbeKind::kProbeA_HbmRead, ProbeKind::kProbeB_HbmWrite,
        ProbeKind::kProbeC_L2HotRead, ProbeKind::kProbeD_L2WriteEvict,
        ProbeKind::kProbeN_NicSim
    };
    const uint32_t core_counts[] = {2u, 4u, 8u, 16u, 24u, 32u};
    for (auto p : probes) {
        for (uint32_t nc : core_counts) {
            BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0a_ProbeCalib);
            a.int_probe = static_cast<uint32_t>(p);
            a.int_cores = nc;
            a.iters = 64u;  // 64 * 64 KiB = 4 MiB / core
            a.cold_l2 = (p == ProbeKind::kProbeD_L2WriteEvict) ? 1u : 0u;
            const auto ts = ctx.run_trials(a, 2, trials, false);
            print_csv_row("Step0a", std::string("calib_") + probe_name(p), nc, "64K_2stage",
                          a.cold_l2, p, nc, ts, 0.0);
        }
    }

    // Step 0b: L2 effective capacity cliff (16 AIV NORMAL_FIRST_VICTIM write 16..80 MiB)
    const uint32_t mibs[] = {16u, 24u, 32u, 40u, 48u, 56u, 64u, 80u};
    for (uint32_t mib : mibs) {
        BenchArgs a = ctx.make_base_args(BenchCaseId::kStep0b_L2CapSweep);
        a.dut_cores = 16u;
        a.store_mode = static_cast<uint32_t>(StoreMode::kNormalFirstVictim);
        a.sweep_bytes = static_cast<uint64_t>(mib) * 1024ull * 1024ull;
        a.cold_l2 = 1u;
        const auto ts = ctx.run_trials(a, 1, trials, false);
        print_csv_row("Step0b", "l2_cap_" + std::to_string(mib) + "MiB", 16u, "M3_WB_L2First",
                      1u, ProbeKind::kNone, 0u, ts, 0.0);
    }
}

void run_step1(BenchContext& ctx, int trials) {
    // Step 1a: Self-contention scaling (same_addr vs distinct_addr) x (hot vs cold L2)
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
                a.l2_read_mode = 1u;  // NORMAL_FIRST_VICTIM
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

    // Step 1b: Fixed 16 TX cores (same 48 KiB) under Probes A (HBM R), C (L2 R), D (L2 W+Evict)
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

    // Step 2a: Zero-interference decomposition on 16 TX cores (hot & cold)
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

    // Step 2b: Bind (mode 0 full overlap, mode 2 bind-all, mode 4 dev-6, mode 5 ldcg-warp) under Probes A, C, D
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
}

void run_step4(BenchContext& ctx, int trials) {
    // Step 4a: Producer self-scaling: single block K=1,2,4,8 and multi-block 1,2,4,6 (4 cores/blk)
    {
        const uint32_t ks[] = {1u, 2u, 4u, 8u};
        double base_k4 = 0.0;
        for (uint32_t k : ks) {
            BenchArgs a = ctx.make_base_args(BenchCaseId::kStep4a_X1Copy);
            a.dut_cores = k;
            a.num_blocks = 1u;
            a.store_mode = static_cast<uint32_t>(StoreMode::kWriteThroughShare);
            a.cold_l2 = 0u;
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

    // Step 4b: StoreMode (M0/M1/M2/M3) x Probes (None, N_NIC, A, B, C, D) on 4-core 1-block copy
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

    // Step 4c: Producer AIV write -> Consumer K_aic AIC GMM1 left-matrix concurrent read
    //   Cases:
    //     1) M1_WB_L2Last -> AIC NORMAL_LAST_VICTIM (L2 full hit), 0 us gap vs 25 us + Probe D flush
    //     2) M2_DirectHBM -> AIC NORMAL_LAST_VICTIM concurrent (all K_aic race HBM->L2)
    //     3) M2_DirectHBM -> AIC NORMAL_LAST_VICTIM prefetch-once (AIC0 pulls HBM->L2, rest hit L2)
    //     4) M2_DirectHBM -> AIC NOTALLOC_DROP (pure HBM concurrent left-matrix read)
    {
        const uint32_t kaic_list[] = {1u, 2u, 4u, 8u, 9u, 16u, 32u};
        struct HandoffCfg {
            const char* name;
            StoreMode st;
            uint32_t ld_mode;     // 0=NORMAL_LAST_VICTIM, 2=NOTALLOC_DROP
            uint32_t sub_mode;    // 0=concurrent, 1=prefetch-once+reuse
            uint32_t delay_us;
            uint32_t flush_gap;
            uint32_t int_cores;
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
                a.dut_cores = ka;       // AIC consumer count
                a.dut_aux_cores = 4u;   // AIV producer count
                a.store_mode = static_cast<uint32_t>(hc.st);
                a.l2_read_mode = hc.ld_mode;
                a.sub_mode = hc.sub_mode;
                a.delay_us = hc.delay_us;
                a.flush_during_gap = hc.flush_gap;
                a.int_probe = hc.flush_gap ? static_cast<uint32_t>(ProbeKind::kProbeD_L2WriteEvict)
                                           : static_cast<uint32_t>(ProbeKind::kNone);
                a.int_cores = hc.int_cores;
                a.cold_l2 = 1u;  // Always cold-flush before each handoff trial so prior runs never leak into L2!
                const auto ts = ctx.run_trials(a, 1, trials, /*dut_is_aic=*/true);
                if (ka == 1u) base_k1 = ts.dut_p50_us;
                print_csv_row("Step4c", hc.name, ka, store_name(hc.st), 1u,
                              static_cast<ProbeKind>(a.int_probe), a.int_cores, ts, base_k1);
            }
        }
    }
}

}  // namespace

int main(int argc, char** argv) {
    if (argc < 3) {
        std::fprintf(stderr,
                     "Usage: %s <mem_microbench.o> <device_id> [--step all|0|1|2|4] [--trials N]\n",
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

    if (step == "all" || step == "0") run_step0(ctx, trials);
    if (step == "all" || step == "1") run_step1(ctx, trials);
    if (step == "all" || step == "2") run_step2(ctx, trials);
    if (step == "all" || step == "4") run_step4(ctx, trials);

    ctx.destroy();
    return 0;
}
