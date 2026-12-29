// Copyright (c) 2026, DeepGEMM Ascend contributors.
// Standalone single-card ACL verifier & microbenchmarker for dev_weights_bench (H=5120, I=2304, L=6).
// CLI: w_130us_host <kernel.o> <device> <workers> <fixed|rotate|cold> <warmup> <iters> <reserved_opt> <label>

#include <acl/acl.h>
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <numeric>
#include <string>
#include <vector>

#include <deep_gemm/megamoe_pooled/weights/config.hpp>

using namespace deep_gemm::megamoe_pooled;
using namespace deep_gemm::megamoe_pooled::weights;

#define ACL_CHECK(x)                                                                          \
    do {                                                                                      \
        const auto st__ = (x);                                                                \
        if (st__ != ACL_SUCCESS) {                                                            \
            std::fprintf(stderr, "ACL error %d at %s:%d: %s\n", static_cast<int>(st__),       \
                         __FILE__, __LINE__, #x);                                             \
            const char* msg__ = aclGetRecentErrMsg();                                         \
            if (msg__) std::fprintf(stderr, "%.1000s\n", msg__);                              \
            std::exit(2);                                                                     \
        }                                                                                     \
    } while (0)

#define REQUIRE(x)                                                                            \
    do {                                                                                      \
        if (!(x)) {                                                                           \
            std::fprintf(stderr, "CHECK FAILED line %d: %s\n", __LINE__, #x);                 \
            std::exit(3);                                                                     \
        }                                                                                     \
    } while (0)

namespace {

constexpr uint64_t kColdL2FlushBytes = 256ull * 1024ull * 1024ull;

uint8_t packed_byte(uint64_t i, uint32_t layer, uint32_t set) {
    uint64_t x = i + 0x9e3779b97f4a7c15ull * (1ull + layer + 2ull * set);
    x = (x ^ (x >> 30u)) * 0xbf58476d1ce4e5b9ull;
    x = (x ^ (x >> 27u)) * 0x94d049bb133111ebull;
    return static_cast<uint8_t>((x ^ (x >> 31u)) & 255u);
}

PoolMap make_dual_domain_w_pool_map(uint32_t workers) {
    PoolMap m{};
    for (uint32_t i = 0u; i < kMaxAICores; ++i) {
        m.aic_pool[i] = static_cast<uint32_t>(PoolId::kDisabled);
        m.aic_local_id[i] = kNone;
    }
    for (uint32_t i = 0u; i < kMaxAIVCores; ++i) {
        m.aiv_pool[i] = static_cast<uint32_t>(PoolId::kDisabled);
        m.aiv_local_id[i] = kNone;
    }
    m.pool_size[static_cast<uint32_t>(PoolId::kWeights)] = workers;
    const uint32_t d0 = (workers + 1u) / 2u;
    const uint32_t d1 = workers / 2u;
    uint32_t lid = 0u;
    for (uint32_t i = 0u; i < d0; ++i) {
        const uint32_t aiv = 2u * i;
        m.aiv_pool[aiv] = static_cast<uint32_t>(PoolId::kWeights);
        m.aiv_local_id[aiv] = lid++;
    }
    for (uint32_t i = 0u; i < d1; ++i) {
        const uint32_t aiv = 2u * (deep_gemm::kNumAICoresPerDomain + i);
        m.aiv_pool[aiv] = static_cast<uint32_t>(PoolId::kWeights);
        m.aiv_local_id[aiv] = lid++;
    }
    REQUIRE(lid == workers);
    return m;
}

double percentile(const std::vector<double>& sorted, double q) {
    if (sorted.empty()) return 0.0;
    const double idx = q * static_cast<double>(sorted.size() - 1u);
    const size_t lo = static_cast<size_t>(idx);
    const size_t hi = std::min(lo + 1u, sorted.size() - 1u);
    return sorted[lo] + (sorted[hi] - sorted[lo]) * (idx - static_cast<double>(lo));
}

struct WorkSet {
    void* dev_ws = nullptr;
    void* dev_w4_l1 = nullptr;
    void* dev_w4_l2 = nullptr;
    void* dev_cfg = nullptr;
    RunConfig host_cfg{};
};

void free_workset(WorkSet& ws) {
    for (void* p : {ws.dev_cfg, ws.dev_w4_l2, ws.dev_w4_l1, ws.dev_ws}) {
        if (p) ACL_CHECK(aclrtFree(p));
    }
}

void verify_full_output(const WorkSet& ws, uint32_t set_idx, uint32_t L, uint32_t H, uint32_t I) {
    const auto& cfg = ws.host_cfg;
    for (uint32_t layer = 0u; layer < 2u; ++layer) {
        const uint64_t slot_bytes = (layer == 0u) ? w1_slot_bytes(H, I) : w2_slot_bytes(H, I);
        const uint64_t total_bytes = static_cast<uint64_t>(L) * slot_bytes;
        const auto& pool_reg = (layer == 0u) ? cfg.regions.w1_pool : cfg.regions.w2_pool;
        std::vector<uint8_t> out(total_bytes);
        ACL_CHECK(aclrtMemcpy(out.data(), total_bytes,
                              static_cast<uint8_t*>(ws.dev_ws) + pool_reg.offset,
                              total_bytes, ACL_MEMCPY_DEVICE_TO_HOST));
        for (uint32_t e = 0u; e < L; ++e) {
            const uint64_t dst_off = static_cast<uint64_t>(e) * slot_bytes;
            for (uint64_t i = 0u; i < slot_bytes / 2u; ++i) {
                const uint8_t packed = packed_byte(static_cast<uint64_t>(e) * (slot_bytes / 2u) + i, layer, set_idx);
                const uint8_t lo = expand_fp4_nibble(static_cast<uint8_t>(packed & 0x0fu));
                const uint8_t hi = expand_fp4_nibble(static_cast<uint8_t>(packed >> 4u));
                if (out[dst_off + 2u * i] != lo || out[dst_off + 2u * i + 1u] != hi) {
                    std::fprintf(stderr, "VERIFY MISMATCH layer=%u e=%u byte=%llu\n",
                                 layer, e, static_cast<unsigned long long>(i));
                    std::exit(4);
                }
            }
        }
    }
}

}  // namespace

int main(int argc, char** argv) {
    if (argc != 9) {
        std::fprintf(stderr, "usage: w_130us_host <kernel.o> <device> <workers> <fixed|rotate|cold> <warmup> <iters> <reserved_opt> <label>\n");
        return 1;
    }
    const std::string bin_path = argv[1];
    const int dev = std::stoi(argv[2]);
    const uint32_t workers = static_cast<uint32_t>(std::stoul(argv[3]));
    const std::string mode = argv[4];
    const uint32_t warmup = static_cast<uint32_t>(std::stoul(argv[5]));
    const uint32_t iters = static_cast<uint32_t>(std::stoul(argv[6]));
    const uint32_t reserved_opt = static_cast<uint32_t>(std::stoul(argv[7]));
    const std::string label = argv[8];
    REQUIRE(workers == 4u || workers == 8u || workers == 16u || workers == 32u);
    REQUIRE(mode == "fixed" || mode == "rotate" || mode == "cold");
    REQUIRE(iters > 0u);

    constexpr uint32_t R = 64u, E = 384u, L = E / R, H = 5120u, I = 2304u;
    const uint32_t sets = (mode == "rotate") ? 4u : 1u;
    const bool cold = (mode == "cold");

    RunConfig base_cfg{};
    base_cfg.protocol_version = kProtocolVersion;
    base_cfg.epoch = 17u;
    base_cfg.shape.num_ranks = R;
    base_cfg.shape.rank = 0u;
    base_cfg.shape.num_experts = E;
    base_cfg.shape.num_shared_experts = 0u;
    base_cfg.shape.num_tokens = 1024u;
    base_cfg.shape.num_max_tokens_per_rank = 1024u;
    base_cfg.shape.num_topk = 6u;
    base_cfg.shape.hidden = H;
    base_cfg.shape.intermediate_hidden = I;
    base_cfg.shape.num_block_slots = 76u;
    base_cfg.pool_map = make_dual_domain_w_pool_map(workers);
    base_cfg.reserved = reserved_opt;
    base_cfg.timeout_cycles = 2'000'000'000ull;

    PoolPrivateSizes priv{};
    priv.w_private_bytes = required_w_private_bytes(workers, true);
    REQUIRE(build_region_table(base_cfg.shape, priv, base_cfg.regions));

    const uint64_t w4_l1_bytes = static_cast<uint64_t>(L) * w1_slot_bytes(H, I) / 2u;
    const uint64_t w4_l2_bytes = static_cast<uint64_t>(L) * w2_slot_bytes(H, I) / 2u;
    const uint64_t expected_out_bytes = static_cast<uint64_t>(L) * (w1_slot_bytes(H, I) + w2_slot_bytes(H, I));
    const uint64_t t_off = base_cfg.regions.w_private.offset + (1ull + 2ull * workers) * kSignalStrideBytes;

    ACL_CHECK(aclInit(nullptr));
    ACL_CHECK(aclrtSetDevice(dev));
    aclrtStream stream = nullptr;
    ACL_CHECK(aclrtCreateStream(&stream));

    std::ifstream f(bin_path, std::ios::binary | std::ios::ate);
    REQUIRE(bool(f));
    std::vector<uint8_t> bin(static_cast<size_t>(f.tellg()));
    f.seekg(0);
    f.read(reinterpret_cast<char*>(bin.data()), static_cast<std::streamsize>(bin.size()));
    aclrtBinHandle handle = nullptr;
    aclrtFuncHandle fn = nullptr;
    ACL_CHECK(aclrtBinaryLoadFromData(bin.data(), bin.size(), nullptr, &handle));
    ACL_CHECK(aclrtBinaryGetFunction(handle, "dev_weights_bench", &fn));

    std::vector<WorkSet> worksets(sets);
    for (uint32_t s = 0u; s < sets; ++s) {
        auto& ws = worksets[s];
        ws.host_cfg = base_cfg;
        ACL_CHECK(aclrtMalloc(&ws.dev_ws, base_cfg.regions.total_bytes, ACL_MEM_MALLOC_HUGE_FIRST));
        ACL_CHECK(aclrtMalloc(&ws.dev_w4_l1, w4_l1_bytes, ACL_MEM_MALLOC_HUGE_FIRST));
        ACL_CHECK(aclrtMalloc(&ws.dev_w4_l2, w4_l2_bytes, ACL_MEM_MALLOC_HUGE_FIRST));
        ACL_CHECK(aclrtMalloc(&ws.dev_cfg, sizeof(RunConfig), ACL_MEM_MALLOC_HUGE_FIRST));
        ws.host_cfg.workspace_base = reinterpret_cast<uint64_t>(ws.dev_ws);
        ws.host_cfg.workspace_bytes = base_cfg.regions.total_bytes;
        ws.host_cfg.w4_l1 = reinterpret_cast<uint64_t>(ws.dev_w4_l1);
        ws.host_cfg.w4_l2 = reinterpret_cast<uint64_t>(ws.dev_w4_l2);
        ws.host_cfg.wsf_l1 = 0x310000000ull;
        ws.host_cfg.wsf_l2 = 0x330000000ull;
        const auto val_st = validate_run_config_status(ws.host_cfg, false, pool_mask(PoolId::kW));
        if (val_st != ValidateStatus::kOk) {
            std::fprintf(stderr, "validate_run_config_status failed: %s\n", validate_status_str(val_st));
            return 3;
        }

        ACL_CHECK(aclrtMemset(ws.dev_ws, base_cfg.regions.total_bytes, 0, base_cfg.regions.total_bytes));
        for (uint32_t layer = 0u; layer < 2u; ++layer) {
            const uint64_t bytes = (layer == 0u) ? w4_l1_bytes : w4_l2_bytes;
            std::vector<uint8_t> h_in(bytes);
            for (uint64_t i = 0u; i < bytes; ++i) h_in[i] = packed_byte(i, layer, s);
            ACL_CHECK(aclrtMemcpy(layer == 0u ? ws.dev_w4_l1 : ws.dev_w4_l2, bytes,
                                  h_in.data(), bytes, ACL_MEMCPY_HOST_TO_DEVICE));
        }
        ACL_CHECK(aclrtMemcpy(ws.dev_cfg, sizeof(RunConfig), &ws.host_cfg, sizeof(RunConfig),
                              ACL_MEMCPY_HOST_TO_DEVICE));
    }

    void* d_flush = nullptr;
    if (cold) {
        ACL_CHECK(aclrtMalloc(&d_flush, kColdL2FlushBytes, ACL_MEM_MALLOC_HUGE_FIRST));
        ACL_CHECK(aclrtMemset(d_flush, kColdL2FlushBytes, 0x33, kColdL2FlushBytes));
    }

    // Functional verification epoch on workset 0 (poison W1Pool/W2Pool with 0x5a first)
    {
        auto& ws = worksets[0];
        ACL_CHECK(aclrtMemset(static_cast<uint8_t*>(ws.dev_ws) + base_cfg.regions.w1_pool.offset,
                              base_cfg.regions.w1_pool.bytes, 0x5a, base_cfg.regions.w1_pool.bytes));
        ACL_CHECK(aclrtMemset(static_cast<uint8_t*>(ws.dev_ws) + base_cfg.regions.w2_pool.offset,
                              base_cfg.regions.w2_pool.bytes, 0x5a, base_cfg.regions.w2_pool.bytes));
        ACL_CHECK(aclrtMemset(static_cast<uint8_t*>(ws.dev_ws) + base_cfg.regions.local_signal_zero_begin,
                              base_cfg.regions.local_signal_zero_bytes, 0,
                              base_cfg.regions.local_signal_zero_bytes));
        struct Args { void* cfg; } args{ws.dev_cfg};
        ACL_CHECK(aclrtLaunchKernelWithHostArgs(fn, kMaxAICores, stream, nullptr, &args, sizeof(args), nullptr, 0));
        ACL_CHECK(aclrtSynchronizeStream(stream));

        uint32_t w_end = 0u, abort_w = 0u;
        ACL_CHECK(aclrtMemcpy(&w_end, sizeof(w_end),
                              static_cast<uint8_t*>(ws.dev_ws) + base_cfg.regions.w_end.offset,
                              sizeof(w_end), ACL_MEMCPY_DEVICE_TO_HOST));
        const uint64_t ab_off = base_cfg.regions.abort_slots.offset +
                                static_cast<uint64_t>(PoolId::kW) * kSignalStrideBytes;
        ACL_CHECK(aclrtMemcpy(&abort_w, sizeof(abort_w),
                              static_cast<uint8_t*>(ws.dev_ws) + ab_off,
                              sizeof(abort_w), ACL_MEMCPY_DEVICE_TO_HOST));
        REQUIRE(w_end == base_cfg.epoch);
        REQUIRE(abort_w == 0u);
        for (uint32_t e = 0u; e < L; ++e) {
            uint32_t r1 = 0u, r2 = 0u;
            ACL_CHECK(aclrtMemcpy(&r1, sizeof(r1),
                                  static_cast<uint8_t*>(ws.dev_ws) + base_cfg.regions.w1_ready.offset + e * kSignalStrideBytes,
                                  sizeof(r1), ACL_MEMCPY_DEVICE_TO_HOST));
            ACL_CHECK(aclrtMemcpy(&r2, sizeof(r2),
                                  static_cast<uint8_t*>(ws.dev_ws) + base_cfg.regions.w2_ready.offset + e * kSignalStrideBytes,
                                  sizeof(r2), ACL_MEMCPY_DEVICE_TO_HOST));
            REQUIRE(r1 == 1u && r2 == 1u);
        }
        std::vector<WorkerTimingSlot> timing(workers);
        ACL_CHECK(aclrtMemcpy(timing.data(), timing.size() * sizeof(WorkerTimingSlot),
                              static_cast<uint8_t*>(ws.dev_ws) + t_off,
                              timing.size() * sizeof(WorkerTimingSlot), ACL_MEMCPY_DEVICE_TO_HOST));
        uint64_t bytes_sum = 0u;
        for (uint32_t w = 0u; w < workers; ++w) bytes_sum += timing[w].expanded_bytes;
        REQUIRE(bytes_sum == expected_out_bytes);
        verify_full_output(ws, 0u, L, H, I);
    }

    // Timing loop
    aclrtEvent ev0 = nullptr, ev1 = nullptr;
    ACL_CHECK(aclrtCreateEvent(&ev0));
    ACL_CHECK(aclrtCreateEvent(&ev1));
    std::vector<double> dev_us, acl_us_v, wmin_v, wmax_v, w0_v, w_peer_max_v, w0_exp_v, w0_bdiff_v, exp_mean_v, exp_max_v, fr_v, lr_v, tail_v;
    std::vector<WorkerTimingSlot> timing(workers);

    for (uint32_t i = 0u; i < warmup + iters; ++i) {
        auto& ws = worksets[i % sets];
        ACL_CHECK(aclrtMemsetAsync(static_cast<uint8_t*>(ws.dev_ws) + base_cfg.regions.local_signal_zero_begin,
                                   base_cfg.regions.local_signal_zero_bytes, 0,
                                   base_cfg.regions.local_signal_zero_bytes, stream));
        if (cold) {
            ACL_CHECK(aclrtMemsetAsync(d_flush, kColdL2FlushBytes, static_cast<int32_t>(i & 0xffu),
                                       kColdL2FlushBytes, stream));
        }
        struct Args { void* cfg; } args{ws.dev_cfg};
        ACL_CHECK(aclrtRecordEvent(ev0, stream));
        ACL_CHECK(aclrtLaunchKernelWithHostArgs(fn, kMaxAICores, stream, nullptr, &args, sizeof(args), nullptr, 0));
        ACL_CHECK(aclrtRecordEvent(ev1, stream));
        ACL_CHECK(aclrtSynchronizeStream(stream));

        uint32_t w_end = 0u;
        ACL_CHECK(aclrtMemcpy(&w_end, sizeof(w_end),
                              static_cast<uint8_t*>(ws.dev_ws) + base_cfg.regions.w_end.offset,
                              sizeof(w_end), ACL_MEMCPY_DEVICE_TO_HOST));
        REQUIRE(w_end == base_cfg.epoch);
        ACL_CHECK(aclrtMemcpy(timing.data(), timing.size() * sizeof(WorkerTimingSlot),
                              static_cast<uint8_t*>(ws.dev_ws) + t_off,
                              timing.size() * sizeof(WorkerTimingSlot), ACL_MEMCPY_DEVICE_TO_HOST));

        if (i < warmup) continue;
        float ms = 0.0f;
        ACL_CHECK(aclrtEventElapsedTime(&ms, ev0, ev1));
        acl_us_v.push_back(static_cast<double>(ms) * 1000.0);

        uint64_t bmin = timing[0].begin_cycle, emax = timing[0].end_cycle;
        double dmin = 1e30, dmax = 0.0, pmax = 0.0, esum = 0.0, emax_u = 0.0;
        for (uint32_t w = 0u; w < workers; ++w) {
            const auto& t = timing[w];
            REQUIRE(t.begin_cycle > 0u && t.end_cycle >= t.begin_cycle);
            bmin = std::min(bmin, t.begin_cycle);
            emax = std::max(emax, t.end_cycle);
            const double dur = static_cast<double>(t.end_cycle - t.begin_cycle) / 1000.0;
            dmin = std::min(dmin, dur);
            dmax = std::max(dmax, dur);
            if (w > 0u) pmax = std::max(pmax, dur);
            const double ex = static_cast<double>(t.reserved[0]) / 1000.0;
            esum += ex;
            emax_u = std::max(emax_u, ex);
        }
        dev_us.push_back(static_cast<double>(emax - bmin) / 1000.0);
        wmin_v.push_back(dmin);
        wmax_v.push_back(dmax);
        w0_v.push_back(static_cast<double>(timing[0].end_cycle - timing[0].begin_cycle) / 1000.0);
        w_peer_max_v.push_back(workers > 1u ? pmax : 0.0);
        w0_exp_v.push_back(static_cast<double>(timing[0].reserved[0]) / 1000.0);
        w0_bdiff_v.push_back(static_cast<double>(timing[0].begin_cycle - bmin) / 1000.0);
        exp_mean_v.push_back(esum / static_cast<double>(workers));
        exp_max_v.push_back(emax_u);
        fr_v.push_back(timing[0].reserved[1] >= bmin ? static_cast<double>(timing[0].reserved[1] - bmin) / 1000.0 : 0.0);
        lr_v.push_back(timing[0].reserved[2] >= bmin ? static_cast<double>(timing[0].reserved[2] - bmin) / 1000.0 : 0.0);
        tail_v.push_back(timing[0].end_cycle >= timing[0].reserved[2] && timing[0].reserved[2] > 0u
                             ? static_cast<double>(timing[0].end_cycle - timing[0].reserved[2]) / 1000.0
                             : 0.0);
    }

    auto mean_of = [](const std::vector<double>& v) {
        return std::accumulate(v.begin(), v.end(), 0.0) / static_cast<double>(v.size());
    };
    std::sort(dev_us.begin(), dev_us.end());
    std::printf(
        "W130_BENCH label=%s workers=%u mode=%s opt=%u dev_mean=%.2f dev_p50=%.2f dev_min=%.2f dev_max=%.2f dev_p95=%.2f acl_mean=%.2f w_min=%.2f w_max=%.2f w0=%.2f w_peer_max=%.2f w0_exp=%.2f w0_bdiff=%.2f exp_mean=%.2f exp_max=%.2f first_rdy=%.2f last_rdy=%.2f wend_tail=%.2f verify=PASS\n",
        label.c_str(), workers, mode.c_str(), reserved_opt,
        mean_of(dev_us), percentile(dev_us, 0.5), dev_us.front(), dev_us.back(), percentile(dev_us, 0.95),
        mean_of(acl_us_v), mean_of(wmin_v), mean_of(wmax_v), mean_of(w0_v),
        mean_of(w_peer_max_v), mean_of(w0_exp_v), mean_of(w0_bdiff_v),
        mean_of(exp_mean_v), mean_of(exp_max_v), mean_of(fr_v), mean_of(lr_v), mean_of(tail_v));

    ACL_CHECK(aclrtDestroyEvent(ev1));
    ACL_CHECK(aclrtDestroyEvent(ev0));
    if (d_flush) ACL_CHECK(aclrtFree(d_flush));
    for (auto& ws : worksets) free_workset(ws);
    ACL_CHECK(aclrtBinaryUnLoad(handle));
    ACL_CHECK(aclrtDestroyStream(stream));
    ACL_CHECK(aclFinalize());
    return 0;
}
