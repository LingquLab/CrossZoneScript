#pragma once

// Copyright (c) 2026, MegaMoE Single-NPU Memory Contention Microbenchmark Suite.
// Host + Device shared ABI for Ascend A5 (dav-3510, 32 AIC + 64 AIV).
// Implements Step 0, 1, 2, 4 now; reserves clean slots for Step 3 and Step 5.

#include <cstdint>

namespace a5_mem_bench {

inline constexpr uint32_t kMaxAICores = 32u;
inline constexpr uint32_t kMaxAIVCores = 64u;
inline constexpr uint32_t kCyclesPerUs = 1000u;  // Ascend A5 system cycle counter (~1 GHz)
inline constexpr uint32_t kCacheLineBytes = 64u;

// Real Dispatch / GMM1 geometry from commit 8c5164f (T=1024, P=6, E=384, L=6, H=5120, I=2304)
inline constexpr uint32_t kNumTokens = 1024u;
inline constexpr uint32_t kTopK = 6u;
inline constexpr uint32_t kTopkElems = kNumTokens * kTopK;                       // 6144
inline constexpr uint32_t kTopkIdxBytes = kTopkElems * sizeof(uint64_t);         // 49152 B (48 KiB)
inline constexpr uint32_t kTopkWgtBytes = kTopkElems * sizeof(float);            // 24576 B (24 KiB)
inline constexpr uint32_t kHidden = 5120u;                                       // FP8 bytes/row
inline constexpr uint32_t kSfBytes = 160u;                                       // 5120 / 32 = 160 B/row
inline constexpr uint32_t kRowStrideBytes = kHidden + kSfBytes;                  // 5280 B/row
inline constexpr uint32_t kBlockM = 128u;                                        // 128 rows/block
inline constexpr uint32_t kBlockXBytes = kBlockM * kHidden;                      // 655360 B (640 KiB)
inline constexpr uint32_t kBlockSfBytes = kBlockM * kSfBytes;                    // 20480 B (20 KiB)
inline constexpr uint32_t kBlockPayloadBytes = kBlockM * kRowStrideBytes;        // 675840 B (660 KiB)
inline constexpr uint32_t kGmmBlockK = 256u;
inline constexpr uint32_t kGmmKSteps = kHidden / kGmmBlockK;                     // 20 K-steps
inline constexpr uint32_t kCopyRowsPerStage = 4u;                                // COPY_ROWS=4
inline constexpr uint32_t kCopyStages = 3u;                                      // 3-stage UB ring

// Standard interference probes (decoupling HBM read/write vs L2 read vs L2 write-evict)
enum class ProbeKind : uint32_t {
    kNone = 0u,
    kProbeA_HbmRead = 1u,       // NOTALLOC_DROP streaming read on >=128 MiB (pure HBM read)
    kProbeB_HbmWrite = 2u,      // NOTALLOC_CLEAN streaming write on >=128 MiB (pure HBM write)
    kProbeC_L2HotRead = 3u,     // NORMAL_LAST_VICTIM repeated read on 4 MiB hot L2 region (pure L2 read)
    kProbeD_L2WriteEvict = 4u,  // NORMAL_FIRST_VICTIM streaming write on 64 MiB (L2 write + dirty writeback)
    kProbeN_NicSim = 5u,        // Half AIVs Probe A + half AIVs Probe B (simulates 64P URMA NIC HBM floor)
};

// Store cache mode for X1/SF1 (matches DG_SPLIT32_X1_STORE_MODE in cc195b3)
enum class StoreMode : uint32_t {
    kWriteThroughShare = 0u,   // mode 12: L2 + HBM write-through (8c5164f default)
    kNormalLastVictim = 1u,    // Write-Back L2, keep last
    kNotAllocClean = 2u,       // Bypass L2 allocate, direct HBM write
    kNormalFirstVictim = 3u,   // Write-Back L2, evict first
};

// Benchmark step / sub-case selector (Step 3 & Step 5 slots reserved)
enum class BenchCaseId : uint32_t {
    // Step 0: Base calibration & A5 L2 effective capacity cliff
    kStep0a_ProbeCalib = 0u,
    kStep0b_L2CapSweep = 1u,

    // Step 1: t=0 48 KiB topk_idx broadcast read (same vs distinct addr, cold vs hot, + probes)
    kStep1_TopkBcast = 10u,

    // Step 2: Frontend bind() 34 scalar loads vs PIPE_MTE2+PIPE_V overlap & probe sensitivity
    kStep2a_OverlapDecomp = 20u,
    kStep2b_BindUnderProbe = 21u,

    // Step 3: [RESERVED] RX control-plane polling (Helper asc_load_dev & Owner asc_ldcg)
    kStep3a_HelperPoll = 30u,
    kStep3b_OwnerProbe = 31u,

    // Step 4: X1/SF1 copy (Producer AIV) & GMM1 left-matrix concurrent read (Consumer AIC)
    kStep4a_X1Copy = 40u,       // Producer AIV copy: K=1,2,4,8 / multi-block / StoreMode x Probes
    kStep4c_X1HandoffGmm = 42u, // Producer AIV write -> optional delay+flush -> Consumer K_aic AIC read

    // Step 5: [RESERVED] topk_weights (24 KiB) & multi-core atomic add/cas baseline
    kStep5a_TopkWeights = 50u,
    kStep5b_AtomicScale = 51u,
};

// Matches DispatchTileXRChannel 128 B (2 cache lines) in commit 8c5164f transport.hpp
struct alignas(64) CompactChannelSim {
    uint64_t magic;
    uint64_t info;
    uint32_t qp;
    uint32_t sq_depth;
    uint64_t peer_cache;
    uint64_t sq_ctx;
    uint64_t cq_ctx;
    uint64_t sq_buf_addr;
    uint64_t sq_head_addr;
    uint64_t sq_tail_addr;
    uint64_t sq_wqe_cnt_addr;
    uint64_t cq_buf_addr;
    uint64_t cq_tail_addr;
    uint64_t local_token_hi;
    uint32_t cq_depth;
    uint32_t pad[3];
};
static_assert(sizeof(CompactChannelSim) == 128u);

// Per-core isolated 64 B output slot (ZERO false sharing across cores)
struct alignas(64) WorkerOutSlot {
    uint64_t t_start;
    uint64_t t_end;
    uint64_t dur_cycles;
    uint64_t bytes_moved;
    uint64_t aux_cycles_a;  // e.g., Step 2 MTE2+V or Step 4c producer copy cycles
    uint64_t aux_cycles_b;  // e.g., Step 2 bind or Step 4c consumer AIC cycles
    uint64_t sink;          // anti-DCE checksum sink (written once after timing ends)
    uint32_t role;          // 0=idle, 1=DUT_AIV, 2=Interferer_AIV, 3=DUT_AIC
    uint32_t status;        // 0=ok
};
static_assert(sizeof(WorkerOutSlot) == 64u);

// Cache-line-separated synchronization control block (each counter on its own 64 B line!)
struct alignas(64) BenchSyncCtrl {
    alignas(64) uint32_t int_ready_cnt;
    alignas(64) uint32_t dut_ready_cnt;
    alignas(64) uint32_t dut_done_cnt;
    alignas(64) uint32_t producer_done_cnt;
    alignas(64) uint32_t consumer_ready_cnt;
    alignas(64) uint64_t t_go_cycle;
    alignas(64) uint64_t t_consumer_go_cycle;
    alignas(64) uint64_t t_int_start_cycle;
    alignas(64) uint64_t t_int_end_cycle;
};

// Unified kernel launch argument struct (passed via device GM pointer to avoid stack/arg bloat)
struct alignas(64) BenchArgs {
    uint32_t case_id;          // BenchCaseId
    uint32_t sub_mode;         // Case-specific sub-mode (documented in each step header)
    uint32_t dut_cores;        // Active DUT cores (AIV or AIC depending on case)
    uint32_t dut_aux_cores;    // Secondary DUT cores (e.g., Step 4c: AIV producer count while dut_cores=AIC)
    uint32_t int_probe;        // ProbeKind
    uint32_t int_cores;        // Active interferer AIV cores
    uint32_t int_backoff_cyc;  // Interferer pacing backoff cycles per chunk (0 = max speed)
    uint32_t store_mode;       // StoreMode (Step 4)
    uint32_t l2_read_mode;     // 0=NORMAL_LAST_VICTIM, 1=NORMAL_FIRST_VICTIM, 2=NOTALLOC_DROP
    uint32_t cold_l2;          // 0=hot (prewarmed), 1=cold (flushed prior to launch)
    uint32_t same_addr;        // Step 1: 1=all cores read same 48 KiB, 0=distinct 48 KiB per core
    uint32_t iters;            // Inner repeat count for steady-state cases (Step 0a) or 1 for single-shot
    uint32_t num_blocks;       // Step 4a: concurrent blocks (1..6)
    uint32_t delay_us;         // Step 4c: gap between AIV write and AIC read (0 or 25 us)
    uint64_t sweep_bytes;      // Step 0b: total write volume in bytes (16..80 MiB)
    uint32_t flush_during_gap; // Step 4c: 1=run Probe D L2 eviction during gap_us before AIC reads
    uint32_t pad0;

    // Device GM buffer addresses (all >= 256 B aligned)
    uint64_t sync_ctrl_gm;     // BenchSyncCtrl*
    uint64_t aiv_out_gm;       // WorkerOutSlot[64]
    uint64_t aic_out_gm;       // WorkerOutSlot[32]
    uint64_t dut_src_gm;       // Primary DUT source buffer (e.g., topk_idx, inbox, channels)
    uint64_t dut_dst_gm;       // Primary DUT destination buffer (e.g., x1_pool)
    uint64_t dut_aux_gm;       // Secondary DUT buffer (e.g., sf1_pool, queue head/tail scalars)
    uint64_t int_buf_a_gm;     // Interferer large buffer A (>= 128 MiB)
    uint64_t int_buf_b_gm;     // Interferer large buffer B (>= 128 MiB)
    uint64_t int_hot_l2_gm;    // Interferer hot L2 buffer (8 MiB)
    uint64_t int_buf_bytes;    // Size of int_buf_a_gm / int_buf_b_gm
};

}  // namespace a5_mem_bench
