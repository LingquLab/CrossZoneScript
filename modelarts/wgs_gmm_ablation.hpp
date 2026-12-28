#pragma once

// Copyright (c) 2026, DeepGEMM Ascend contributors.
// Standalone GMM-only L2 cache ablation & right-hand weight reuse helper.
//
// Packed into the otherwise unused RunConfig::gmm_trace_capacity field:
//   bits [0..2]: kGmmL2ModeMask
//     0 = normal     (repo default: W=LV/FV-last, X=LV, Out=FV/LV-L1)
//     1 = all_bypass (W=NOTALLOC_KEEP, X=NOTALLOC_KEEP, Out=NOTALLOC_CLEAN)
//     2 = w_bypass   (W=NOTALLOC_KEEP, X=LV, Out=FV)
//     3 = normal_lv  (W=LV, X=LV, Out=LV)
//   bits [4..6]: kGmmWReuseMask (shifted by kGmmWReuseShift = 4)
//     0 = none        (normal per-expert + shared weights)
//     1 = same_expert (all routed & F==1 shared experts read w1_pool[0]/wsf_l1[0],
//                      w2_pool[0]/wsf_l2[0], preserving task.n_tile)
//     2 = same_tile0  (all routed & F==1 shared experts read slice n=0 of expert 0)

#include <cstdint>

#include <deep_gemm/megamoe_pooled/common.hpp>

namespace wgs_harness {

inline constexpr uint32_t kGmmL2ModeMask = 7u;
inline constexpr uint32_t kGmmL2Normal = 0u;
inline constexpr uint32_t kGmmL2AllBypass = 1u;
inline constexpr uint32_t kGmmL2WBypass = 2u;
inline constexpr uint32_t kGmmL2NormalLV = 3u;
inline constexpr uint32_t kGmmL2NormalFV = 4u;

inline constexpr uint32_t kGmmWReuseShift = 4u;
inline constexpr uint32_t kGmmWReuseMask = 7u;
inline constexpr uint32_t kGmmWReuseNone = 0u;
inline constexpr uint32_t kGmmWReuseExpert0 = 1u;
inline constexpr uint32_t kGmmWReuseTile0 = 2u;
inline constexpr uint32_t kGmmWReuseShared = 3u;
inline constexpr uint32_t kGmmWReuseRouted0 = 4u;

inline constexpr uint32_t kGmmXReuseBit = 1u << 8u;
inline constexpr uint32_t kGmmOutReuseBit = 1u << 9u;

__aicore__ constexpr uint32_t pack_gmm_ablation(
    uint32_t l2_mode, uint32_t w_reuse, bool x_reuse0 = false, bool out_reuse0 = false
) {
    return (l2_mode & kGmmL2ModeMask) |
           ((w_reuse & kGmmWReuseMask) << kGmmWReuseShift) |
           (x_reuse0 ? kGmmXReuseBit : 0u) |
           (out_reuse0 ? kGmmOutReuseBit : 0u);
}

__aicore__ constexpr uint32_t gmm_ablation_l2_mode(uint32_t packed) {
    return packed & kGmmL2ModeMask;
}

__aicore__ constexpr uint32_t gmm_ablation_w_reuse(uint32_t packed) {
    return (packed >> kGmmWReuseShift) & kGmmWReuseMask;
}

__aicore__ constexpr bool gmm_ablation_x_reuse0(uint32_t packed) {
    return (packed & kGmmXReuseBit) != 0u;
}

__aicore__ constexpr bool gmm_ablation_out_reuse0(uint32_t packed) {
    return (packed & kGmmOutReuseBit) != 0u;
}

}  // namespace wgs_harness

#ifdef __CCE__

#include <c_api/asc_simd.h>
#include <deep_gemm/ascend.hpp>
#include <deep_gemm/megamoe_pooled/gmm/gmm_kernel.hpp>
#include <deep_gemm/megamoe_pooled/gmm/gmm_scheduler.hpp>

namespace wgs_harness {

using namespace deep_gemm;
using namespace deep_gemm::megamoe_pooled;

template <bool kEnableTrace = false, uint32_t kGmmL2 = kGmmL2Normal,
          uint32_t kWReuse = kGmmWReuseNone, bool kXReuse0 = false, bool kOutReuse0 = false>
class AblationAicTileExecutor {
public:
    static constexpr uint32_t kNumL0Stages = 2u;
    static constexpr uint32_t kNumL1AStages = 3u;
    static constexpr uint32_t kNumL1BStages = 3u;
    static constexpr uint32_t kNumSFStages = 4u;

    static constexpr uint32_t kMadM = kBlockM;
    static constexpr uint32_t kMadK = L0ASizeBytes / kNumL0Stages / kMadM;
    static constexpr uint32_t kMadN =
        (L0BSizeBytes / kNumL0Stages / kMadK) < 128u ? (L0BSizeBytes / kNumL0Stages / kMadK) : 128u;

    static_assert(kMadM == kBlockM, "MAD_M must equal kBlockM");
    static_assert(kBlockK % kMadK == 0u && kBlockN % kMadN == 0u);
    static_assert(kMadM * kBlockN * sizeof(float) <= L0CSizeBytes);
    static_assert(kNumL1AStages + kNumSFStages <= 8u);

    static constexpr PipeEvent<PIPE_MTE1, PIPE_M> kL0Full{0u};
    static constexpr PipeEvent<PIPE_M, PIPE_MTE1> kL0Empty{0u};
    static constexpr PipeEvent<PIPE_MTE2, PIPE_MTE1> kL1AFull{0u};
    static constexpr PipeEvent<PIPE_MTE2, PIPE_MTE1> kSFFull{kNumL1AStages};
    static constexpr PipeEvent<PIPE_MTE1, PIPE_MTE2> kL1AEmpty{0u};
    static constexpr PipeEvent<PIPE_MTE1, PIPE_MTE2> kSFEmpty{kNumL1AStages};
    static constexpr PipeEvent<PIPE_MTE2, PIPE_S> kMte2Retire{0u};

    static constexpr l1_ptr<float8_e4m3_t, Major::K> kL1A{kBlockM, kBlockK, 0u};
    static constexpr l1_ptr<float8_e4m3_t, Major::K> kL1B{kBlockN, kBlockK, kL1A.offset(kNumL1AStages)};
    static constexpr uint32_t kSFPairsPerKBlock = kBlockK / MX_SF_DIVISOR;
    static constexpr uint32_t kNumSFPairsPerChunk =
        (L1SizeBytes - kL1B.offset(kNumL1BStages)) /
        (kNumSFStages * (kBlockM + kBlockN) * sizeof(int16_t)) /
        kSFPairsPerKBlock * kSFPairsPerKBlock;
    static constexpr l1_ptr<int16_t> kL1SFA{kBlockM, kNumSFPairsPerChunk, kL1B.offset(kNumL1BStages)};
    static constexpr l1_ptr<int16_t> kL1SFB{kBlockN, kNumSFPairsPerChunk, kL1SFA.offset(kNumSFStages)};
    static_assert(kNumSFPairsPerChunk >= kSFPairsPerKBlock && kNumSFPairsPerChunk % kSFPairsPerKBlock == 0u);
    static_assert(kL1SFB.offset(kNumSFStages) <= L1SizeBytes, "AIC L1 buffer overflow");

private:
    struct PendingFix {
        bool active = false;
        bool is_linear1 = false;
        uint32_t slot = 0u;
        __gm__ uint32_t* sig_ptr = nullptr;
        uint32_t value = 0u;
        __gm__ uint32_t* done_sig = nullptr;
        uint32_t done_val = 0u;
        event_t evt = static_cast<event_t>(0);
    };

    struct ShapeCache {
        bool valid = false;
        uint32_t H = 0u;
        uint32_t H_sf = 0u;
        uint32_t I = 0u;
        uint32_t F = 0u;
        uint32_t Jmax = 0u;
        uint32_t Amax = 0u;
        uint32_t A_routed = 0u;
        uint32_t A_shared = 0u;
        uint32_t O = 0u;
    };

    GmmTrace<kEnableTrace> trace_;
    uint32_t l1_stage_idx_ = 0u;
    uint32_t sf_stage_idx_ = 0u;
    uint32_t l0a_stage_idx_ = 0u;
    uint32_t l0b_stage_idx_ = 0u;
    bool wait_before_l0a_load_ = true;
    uint32_t fix_evt_toggle_ = 0u;
    PendingFix pending_fix_{};
    ShapeCache shape_cache_{};

    __aicore__ inline event_t next_fix_event() {
        const event_t ev = static_cast<event_t>(fix_evt_toggle_);
        fix_evt_toggle_ ^= 1u;
        return ev;
    }

public:
    __aicore__ AblationAicTileExecutor(__gm__ GmmTraceBuffer* trace_buf, uint32_t worker_id)
        : trace_(trace_buf, worker_id) {
        asc_set_mmad_direction_n();
        notify<PIPE_M, PIPE_MTE1, kNumL0Stages>(kL0Empty);
        notify<PIPE_MTE1, PIPE_MTE2, kNumL1AStages>(kL1AEmpty);
        notify<PIPE_MTE1, PIPE_MTE2, kNumSFStages>(kSFEmpty);
    }

    __aicore__ inline void flush_pending() {
        if (!pending_fix_.active) return;
        const uint64_t t0 = trace_.now();
        asc_sync_wait(PIPE_FIX, PIPE_S, pending_fix_.evt);
        asc_sync_data_barrier(DSB_DDR);
        asc_store_dev(pending_fix_.sig_ptr, pending_fix_.value);
        if (pending_fix_.done_sig != nullptr) {
            asc_sync_data_barrier(DSB_DDR);
            static_cast<void>(DeviceMemOps::atomic_add32(pending_fix_.done_sig, 1u));
        }
        const uint64_t t1 = trace_.now();
        trace_.record(t0, t1, GmmTraceKind::kFixSync, 0u, 0u, pending_fix_.value);
        pending_fix_.active = false;
        pending_fix_.done_sig = nullptr;
    }

    __aicore__ inline bool try_attach_deferred_done_atomic(__gm__ uint32_t* done_tiles_ptr) {
        if (!pending_fix_.active) return false;
        pending_fix_.done_sig = done_tiles_ptr;
        return true;
    }

    __aicore__ inline uint64_t trace_now() const { return trace_.now(); }

    __aicore__ inline void trace_record_raw(
        uint64_t t0, uint64_t t1, uint32_t kind, uint32_t slot, uint32_t n_tile, uint32_t expert
    ) {
        trace_.record(t0, t1, static_cast<GmmTraceKind>(kind), slot, n_tile, expert);
    }

    __aicore__ inline void finish() {
        flush_pending();
        trace_.flush_count();
        asc_sync_pipe(PIPE_ALL);
    }

    template <typename AbortFn, typename PrefetchFn>
    __aicore__ void execute_with_prefetch(
        const RunConfig& cfg, const GmmTask& task, GmmDoneRecord& rec,
        AbortFn&& should_abort, PrefetchFn&& prefetch_next
    ) {
        const bool is_shared = (task.kind == static_cast<uint32_t>(BlockKind::kShared));
        const bool is_linear1 = (task.layer == 1u);

        if (!is_linear1 && pending_fix_.active && pending_fix_.is_linear1 && pending_fix_.slot == task.slot) {
            flush_pending();
        }

        if (!shape_cache_.valid) {
            shape_cache_.H = cfg.shape.hidden;
            shape_cache_.H_sf = cfg.shape.hidden / MX_SF_DIVISOR;
            shape_cache_.I = cfg.shape.intermediate_hidden;
            shape_cache_.F = cfg.shape.num_shared_experts;
            shape_cache_.Jmax = cfg.shape.j_max();
            shape_cache_.Amax = cfg.shape.a_max();
            shape_cache_.A_routed = cfg.shape.a_routed();
            shape_cache_.A_shared = cfg.shape.a_shared();
            shape_cache_.O = cfg.shape.num_z_slices();
            shape_cache_.valid = true;
        }
        const uint32_t H = shape_cache_.H;
        const uint32_t H_sf = shape_cache_.H_sf;
        const uint32_t I = shape_cache_.I;
        const uint32_t F = shape_cache_.F;
        const uint32_t Jmax = shape_cache_.Jmax;
        const uint32_t Amax = shape_cache_.Amax;
        const uint32_t A_routed = shape_cache_.A_routed;
        const uint32_t A_shared = shape_cache_.A_shared;
        const uint32_t O = shape_cache_.O;

        const uint32_t num_k = is_linear1 ? H : (is_shared ? (F * I) : I);
        const uint32_t num_sf_pairs = num_k / MX_SF_DIVISOR;
        const uint32_t valid_m = task.valid;
        const uint32_t aligned_valid_m = aligned(valid_m, FRAC_MN);

        const __gm__ uint8_t* x_base = nullptr;
        const __gm__ int16_t* x_sf_base = nullptr;
        uint32_t x_row_stride = 0u;
        uint32_t x_sf_stride = 0u;
        if constexpr (kXReuse0) {
            if (is_linear1) {
                x_base = reinterpret_cast<const __gm__ uint8_t*>(static_cast<uintptr_t>(cfg.input_x));
                x_sf_base = reinterpret_cast<const __gm__ int16_t*>(static_cast<uintptr_t>(cfg.input_x_sf));
                x_row_stride = H;
                x_sf_stride = H_sf;
            } else {
                x_base = region_ptr<const uint8_t>(cfg.workspace_base, cfg.regions.x2,
                                                   x2_byte_offset(0u, 0u, 0u, 0u, Jmax));
                x_sf_base = region_ptr<const int16_t>(cfg.workspace_base, cfg.regions.sf2,
                                                      sf2_byte_offset(0u, 0u, 0u, 0u, Jmax));
                x_row_stride = Jmax;
                x_sf_stride = kBlockM;
            }
        } else if (is_linear1) {
            if (is_shared) {
                x_base = reinterpret_cast<const __gm__ uint8_t*>(static_cast<uintptr_t>(cfg.input_x)) +
                         static_cast<uint64_t>(task.first) * H;
                x_sf_base = reinterpret_cast<const __gm__ int16_t*>(static_cast<uintptr_t>(cfg.input_x_sf)) +
                            static_cast<uint64_t>(task.first) * H_sf;
            } else {
                x_base = region_ptr<const uint8_t>(cfg.workspace_base, cfg.regions.x1,
                                                   x1_byte_offset(task.slot, 0u, 0u, H));
                x_sf_base = region_ptr<const int16_t>(cfg.workspace_base, cfg.regions.sf1,
                                                      sf1_elem_offset(task.slot, 0u, 0u, H) * sizeof(int16_t));
            }
            x_row_stride = H;
            x_sf_stride = H_sf;
        } else {
            x_base = region_ptr<const uint8_t>(cfg.workspace_base, cfg.regions.x2,
                                               x2_byte_offset(task.slot, 0u, 0u, 0u, Jmax));
            x_sf_base = region_ptr<const int16_t>(cfg.workspace_base, cfg.regions.sf2,
                                                  sf2_byte_offset(task.slot, 0u, 0u, 0u, Jmax));
            x_row_stride = Jmax;
            x_sf_stride = kBlockM;
        }

        const __gm__ uint8_t* w_slice_base = nullptr;
        const __gm__ int16_t* wsf_slice_base = nullptr;
        if constexpr (kWReuse == kGmmWReuseShared) {
            if (F == 1u || is_shared) {
                if (is_linear1) {
                    w_slice_base = reinterpret_cast<const __gm__ uint8_t*>(static_cast<uintptr_t>(cfg.shared_w1)) +
                                   static_cast<uint64_t>(task.n_tile) * kBlockN * H;
                    wsf_slice_base = reinterpret_cast<const __gm__ int16_t*>(static_cast<uintptr_t>(cfg.shared_wsf1)) +
                                     wsf_slice_elem_offset(0u, A_shared, H, task.n_tile, 0u);
                } else {
                    w_slice_base = reinterpret_cast<const __gm__ uint8_t*>(static_cast<uintptr_t>(cfg.shared_w2)) +
                                   static_cast<uint64_t>(task.n_tile) * kBlockN * (F * I);
                    wsf_slice_base = reinterpret_cast<const __gm__ int16_t*>(static_cast<uintptr_t>(cfg.shared_wsf2)) +
                                     wsf_slice_elem_offset(0u, O, F * I, task.n_tile, 0u);
                }
            } else if (is_linear1) {
                w_slice_base = region_ptr<const uint8_t>(
                    cfg.workspace_base, cfg.regions.w1_pool,
                    w1_pool_slice_byte_offset(task.expert, task.n_tile, 0u, H, I));
                wsf_slice_base = reinterpret_cast<const __gm__ int16_t*>(static_cast<uintptr_t>(cfg.wsf_l1)) +
                                 wsf_slice_elem_offset(task.expert, A_routed, H, task.n_tile, 0u);
            } else {
                w_slice_base = region_ptr<const uint8_t>(
                    cfg.workspace_base, cfg.regions.w2_pool,
                    w2_pool_slice_byte_offset(task.expert, task.n_tile, 0u, H, I));
                wsf_slice_base = reinterpret_cast<const __gm__ int16_t*>(static_cast<uintptr_t>(cfg.wsf_l2)) +
                                 wsf_slice_elem_offset(task.expert, O, I, task.n_tile, 0u);
            }
        } else if constexpr (kWReuse == kGmmWReuseRouted0) {
            if (is_shared) {
                if (is_linear1) {
                    w_slice_base = reinterpret_cast<const __gm__ uint8_t*>(static_cast<uintptr_t>(cfg.shared_w1)) +
                                   static_cast<uint64_t>(task.n_tile) * kBlockN * H;
                    wsf_slice_base = reinterpret_cast<const __gm__ int16_t*>(static_cast<uintptr_t>(cfg.shared_wsf1)) +
                                     wsf_slice_elem_offset(0u, A_shared, H, task.n_tile, 0u);
                } else {
                    w_slice_base = reinterpret_cast<const __gm__ uint8_t*>(static_cast<uintptr_t>(cfg.shared_w2)) +
                                   static_cast<uint64_t>(task.n_tile) * kBlockN * (F * I);
                    wsf_slice_base = reinterpret_cast<const __gm__ int16_t*>(static_cast<uintptr_t>(cfg.shared_wsf2)) +
                                     wsf_slice_elem_offset(0u, O, F * I, task.n_tile, 0u);
                }
            } else if (is_linear1) {
                w_slice_base = region_ptr<const uint8_t>(
                    cfg.workspace_base, cfg.regions.w1_pool,
                    w1_pool_slice_byte_offset(0u, task.n_tile, 0u, H, I));
                wsf_slice_base = reinterpret_cast<const __gm__ int16_t*>(static_cast<uintptr_t>(cfg.wsf_l1)) +
                                 wsf_slice_elem_offset(0u, A_routed, H, task.n_tile, 0u);
            } else {
                w_slice_base = region_ptr<const uint8_t>(
                    cfg.workspace_base, cfg.regions.w2_pool,
                    w2_pool_slice_byte_offset(0u, task.n_tile, 0u, H, I));
                wsf_slice_base = reinterpret_cast<const __gm__ int16_t*>(static_cast<uintptr_t>(cfg.wsf_l2)) +
                                 wsf_slice_elem_offset(0u, O, I, task.n_tile, 0u);
            }
        } else if constexpr (kWReuse != kGmmWReuseNone) {
            const uint32_t eff_n = (kWReuse == kGmmWReuseTile0) ? 0u : task.n_tile;
            if (!is_shared || F == 1u) {
                if (is_linear1) {
                    w_slice_base = region_ptr<const uint8_t>(
                        cfg.workspace_base, cfg.regions.w1_pool,
                        w1_pool_slice_byte_offset(0u, eff_n, 0u, H, I));
                    wsf_slice_base = reinterpret_cast<const __gm__ int16_t*>(static_cast<uintptr_t>(cfg.wsf_l1)) +
                                     wsf_slice_elem_offset(0u, A_routed, H, eff_n, 0u);
                } else {
                    w_slice_base = region_ptr<const uint8_t>(
                        cfg.workspace_base, cfg.regions.w2_pool,
                        w2_pool_slice_byte_offset(0u, eff_n, 0u, H, I));
                    wsf_slice_base = reinterpret_cast<const __gm__ int16_t*>(static_cast<uintptr_t>(cfg.wsf_l2)) +
                                     wsf_slice_elem_offset(0u, O, I, eff_n, 0u);
                }
            } else if (is_linear1) {
                w_slice_base = reinterpret_cast<const __gm__ uint8_t*>(static_cast<uintptr_t>(cfg.shared_w1)) +
                               static_cast<uint64_t>(task.n_tile) * kBlockN * H;
                wsf_slice_base = reinterpret_cast<const __gm__ int16_t*>(static_cast<uintptr_t>(cfg.shared_wsf1)) +
                                 wsf_slice_elem_offset(0u, A_shared, H, task.n_tile, 0u);
            } else {
                w_slice_base = reinterpret_cast<const __gm__ uint8_t*>(static_cast<uintptr_t>(cfg.shared_w2)) +
                               static_cast<uint64_t>(task.n_tile) * kBlockN * (F * I);
                wsf_slice_base = reinterpret_cast<const __gm__ int16_t*>(static_cast<uintptr_t>(cfg.shared_wsf2)) +
                                 wsf_slice_elem_offset(0u, O, F * I, task.n_tile, 0u);
            }
        } else {
            if (is_linear1) {
                if (is_shared) {
                    w_slice_base = reinterpret_cast<const __gm__ uint8_t*>(static_cast<uintptr_t>(cfg.shared_w1)) +
                                   static_cast<uint64_t>(task.n_tile) * kBlockN * H;
                    wsf_slice_base = reinterpret_cast<const __gm__ int16_t*>(static_cast<uintptr_t>(cfg.shared_wsf1)) +
                                     wsf_slice_elem_offset(0u, A_shared, H, task.n_tile, 0u);
                } else {
                    const uint32_t wslot = task.expert;
                    w_slice_base = region_ptr<const uint8_t>(
                        cfg.workspace_base, cfg.regions.w1_pool,
                        w1_pool_slice_byte_offset(wslot, task.n_tile, 0u, H, I));
                    wsf_slice_base = reinterpret_cast<const __gm__ int16_t*>(static_cast<uintptr_t>(cfg.wsf_l1)) +
                                     wsf_slice_elem_offset(task.expert, A_routed, H, task.n_tile, 0u);
                }
            } else {
                if (is_shared) {
                    w_slice_base = reinterpret_cast<const __gm__ uint8_t*>(static_cast<uintptr_t>(cfg.shared_w2)) +
                                   static_cast<uint64_t>(task.n_tile) * kBlockN * (F * I);
                    wsf_slice_base = reinterpret_cast<const __gm__ int16_t*>(static_cast<uintptr_t>(cfg.shared_wsf2)) +
                                     wsf_slice_elem_offset(0u, O, F * I, task.n_tile, 0u);
                } else {
                    const uint32_t wslot = task.expert;
                    w_slice_base = region_ptr<const uint8_t>(
                        cfg.workspace_base, cfg.regions.w2_pool,
                        w2_pool_slice_byte_offset(wslot, task.n_tile, 0u, H, I));
                    wsf_slice_base = reinterpret_cast<const __gm__ int16_t*>(static_cast<uintptr_t>(cfg.wsf_l2)) +
                                     wsf_slice_elem_offset(task.expert, O, I, task.n_tile, 0u);
                }
            }
        }

        __gm__ bfloat16_t* out_dst = nullptr;
        uint64_t out_stride_elems = 0ull;
        __gm__ uint32_t* ready_sig = nullptr;
        const uint32_t out_slot = kOutReuse0 ? 0u : task.slot;
        if (is_linear1) {
            out_dst = region_ptr<bfloat16_t>(
                cfg.workspace_base, cfg.regions.gu,
                gu_elem_offset(out_slot, task.n_tile, 0u, 0u, Amax) * sizeof(bfloat16_t));
            out_stride_elems = kBlockN;
            ready_sig = signal_ptr(cfg.workspace_base, cfg.regions.gu_ready,
                                   gu_ready_flat_idx(task.slot, task.n_tile, Amax));
        } else {
            out_dst = region_ptr<bfloat16_t>(
                cfg.workspace_base, cfg.regions.z,
                z_elem_offset(out_slot, 0u, task.n_tile, 0u, H) * sizeof(bfloat16_t));
            out_stride_elems = H;
            ready_sig = signal_ptr(cfg.workspace_base, cfg.regions.z_ready,
                                   z_ready_flat_idx(task.slot, task.n_tile, O));
        }

        const bool is_last_reader =
            (!is_shared) &&
            ((task.flags & static_cast<uint32_t>(GmmTaskFlags::kIsLastWeightReader)) != 0u);
        asc_load_l2_cache_mode w_l2_hint = asc_load_l2_cache_mode::NORMAL_LAST_VICTIM;
        asc_load_l2_cache_mode x_l2_hint = asc_load_l2_cache_mode::NORMAL_LAST_VICTIM;
        asc_store_l2_cache_mode out_l2_hint = asc_store_l2_cache_mode::NORMAL_FIRST_VICTIM;
        if constexpr (kGmmL2 == kGmmL2AllBypass) {
            w_l2_hint = asc_load_l2_cache_mode::NOTALLOC_KEEP;
            x_l2_hint = asc_load_l2_cache_mode::NOTALLOC_KEEP;
            out_l2_hint = asc_store_l2_cache_mode::NOTALLOC_CLEAN;
        } else if constexpr (kGmmL2 == kGmmL2WBypass) {
            w_l2_hint = asc_load_l2_cache_mode::NOTALLOC_KEEP;
            x_l2_hint = asc_load_l2_cache_mode::NORMAL_LAST_VICTIM;
            out_l2_hint = asc_store_l2_cache_mode::NORMAL_FIRST_VICTIM;
        } else if constexpr (kGmmL2 == kGmmL2NormalLV) {
            w_l2_hint = asc_load_l2_cache_mode::NORMAL_LAST_VICTIM;
            x_l2_hint = asc_load_l2_cache_mode::NORMAL_LAST_VICTIM;
            out_l2_hint = asc_store_l2_cache_mode::NORMAL_LAST_VICTIM;
        } else if constexpr (kGmmL2 == kGmmL2NormalFV) {
            w_l2_hint = asc_load_l2_cache_mode::NORMAL_FIRST_VICTIM;
            x_l2_hint = asc_load_l2_cache_mode::NORMAL_FIRST_VICTIM;
            out_l2_hint = asc_store_l2_cache_mode::NORMAL_FIRST_VICTIM;
        } else {
            w_l2_hint = (cfg.gmm_dynamic_l2_evict != 0u && is_last_reader)
                            ? asc_load_l2_cache_mode::NORMAL_FIRST_VICTIM
                            : asc_load_l2_cache_mode::NORMAL_LAST_VICTIM;
            x_l2_hint = asc_load_l2_cache_mode::NORMAL_LAST_VICTIM;
            out_l2_hint = (cfg.gmm_dynamic_l2_evict != 0u && is_linear1)
                              ? asc_store_l2_cache_mode::NORMAL_LAST_VICTIM
                              : asc_store_l2_cache_mode::NORMAL_FIRST_VICTIM;
        }

        constexpr l0a_ptr<float8_e4m3_t> l0a(kMadM, kMadK);
        constexpr l0c_ptr<float> l0c(kMadM, kMadN);

        const uint64_t tile_t0 = trace_.now();
        bool aborted_mid_tile = false;
        const uint32_t early_flush_k = is_linear1 ? (3u * kBlockK) : (2u * kBlockK);

        for (uint32_t k_idx = 0u; k_idx < num_k; k_idx += kBlockK) {
            const uint32_t valid_k = (k_idx + kBlockK <= num_k) ? kBlockK : (num_k - k_idx);
            const uint32_t k_block = k_idx / kBlockK;
            const uint32_t sf_pair_idx = k_idx / MX_SF_DIVISOR;
            const uint32_t num_chunk_pairs =
                (sf_pair_idx + kNumSFPairsPerChunk <= num_sf_pairs)
                    ? kNumSFPairsPerChunk
                    : (num_sf_pairs - sf_pair_idx);

            wait<PIPE_MTE1, PIPE_MTE2>(kL1AEmpty, l1_stage_idx_);
            asc_set_gm2l1_loop_size(1, 1);
            asc_copy_gm2l1_align(
                kL1B[l1_stage_idx_].template ptr<uint8_t>(),
                const_cast<__gm__ uint8_t*>(w_slice_base + static_cast<uint64_t>(k_idx) * kBlockN),
                1, kBlockN * valid_k, 0, 0, false,
                w_l2_hint,
                kBlockN * kBlockK, kBlockN * kBlockK);

            const bool load_sf_chunk = (sf_pair_idx % kNumSFPairsPerChunk == 0u);
            if (load_sf_chunk) {
                wait<PIPE_MTE1, PIPE_MTE2>(kSFEmpty, sf_stage_idx_);
                copy_gm_to_l1_mx(
                    kL1SFB[sf_stage_idx_],
                    gm_ptr<int16_t, Major::MN>(
                        kBlockN,
                        reinterpret_cast<uintptr_t>(wsf_slice_base + static_cast<uint64_t>(sf_pair_idx) * kBlockN)),
                    kBlockN, num_chunk_pairs, w_l2_hint);
            }

            if (!is_linear1) {
                __gm__ uint32_t* act_sig = signal_ptr(cfg.workspace_base, cfg.regions.act_ready,
                                                      act_ready_flat_idx(task.slot, k_block, Amax));
                uint32_t obs = asc_load_dev(act_sig);
                if (obs != task.gen) {
                    if (pending_fix_.active) {
                        flush_pending();
                    }
                    const uint64_t wt0 = trace_.now();
                    while (obs != task.gen) {
                        if (obs != 0u && obs + 1u != task.gen) {
                            rec.err_code = static_cast<uint32_t>(ErrorCode::kGenerationError);
                            rec.err_obj_kind = static_cast<uint32_t>(ObjectKind::kLogicalBlock);
                            rec.err_obj_id = task.b;
                            rec.err_expected = task.gen;
                            rec.err_observed = obs;
                            aborted_mid_tile = true;
                            break;
                        }
                        if (should_abort()) {
                            aborted_mid_tile = true;
                            break;
                        }
                        DeviceMemOps::backoff(16u);
                        obs = asc_load_dev(act_sig);
                    }
                    trace_.record(wt0, trace_.now(), GmmTraceKind::kActReadyWait,
                                  task.slot, k_block, task.expert);
                }
                if (aborted_mid_tile) {
                    notify<PIPE_MTE2, PIPE_MTE1>(kL1AFull, l1_stage_idx_);
                    wait<PIPE_MTE2, PIPE_MTE1>(kL1AFull, l1_stage_idx_);
                    notify<PIPE_MTE1, PIPE_MTE2>(kL1AEmpty, l1_stage_idx_);
                    l1_stage_idx_ = (l1_stage_idx_ + 1u) % kNumL1AStages;
                    if (load_sf_chunk) {
                        notify<PIPE_MTE2, PIPE_MTE1>(kSFFull, sf_stage_idx_);
                        wait<PIPE_MTE2, PIPE_MTE1>(kSFFull, sf_stage_idx_);
                        notify<PIPE_MTE1, PIPE_MTE2>(kSFEmpty, sf_stage_idx_);
                        sf_stage_idx_ = (sf_stage_idx_ + 1u) % kNumSFStages;
                    }
                    break;
                }
                asc_sync_data_barrier(DSB_DDR);
            }

            copy_gm_to_l1(
                kL1A[l1_stage_idx_],
                gm_ptr<float8_e4m3_t, Major::K>(
                    x_row_stride, reinterpret_cast<uintptr_t>(x_base + k_idx)),
                valid_m, valid_k, x_l2_hint);
            notify<PIPE_MTE2, PIPE_MTE1>(kL1AFull, l1_stage_idx_);

            if (load_sf_chunk) {
                if (is_linear1) {
                    copy_gm_to_l1_mx(
                        kL1SFA[sf_stage_idx_],
                        gm_ptr<int16_t, Major::K>(
                            x_sf_stride, reinterpret_cast<uintptr_t>(x_sf_base + sf_pair_idx)),
                        valid_m, num_chunk_pairs, x_l2_hint);
                } else {
                    copy_gm_to_l1_mx(
                        kL1SFA[sf_stage_idx_],
                        gm_ptr<int16_t, Major::MN>(
                            x_sf_stride,
                            reinterpret_cast<uintptr_t>(x_sf_base + static_cast<uint64_t>(sf_pair_idx) * kBlockM)),
                        valid_m, num_chunk_pairs, x_l2_hint);
                }
                notify<PIPE_MTE2, PIPE_MTE1>(kSFFull, sf_stage_idx_);
            }

            wait<PIPE_MTE2, PIPE_MTE1>(kL1AFull, l1_stage_idx_);

            for (uint32_t k_mad_idx = 0u; k_mad_idx < valid_k; k_mad_idx += kMadK) {
                const uint32_t sf_pair_in_chunk =
                    (sf_pair_idx + k_mad_idx / MX_SF_DIVISOR) % kNumSFPairsPerChunk;
                const auto l0a_mad = l0a[l0a_stage_idx_].as_mad_aligned(aligned_valid_m, kMadK);

                if (wait_before_l0a_load_) {
                    wait<PIPE_M, PIPE_MTE1>(kL0Empty, l0b_stage_idx_);
                }
                copy_l1_to_l0a(l0a_mad, kL1A[l1_stage_idx_], 0u, k_mad_idx);
                if (load_sf_chunk && k_mad_idx == 0u) {
                    wait<PIPE_MTE2, PIPE_MTE1>(kSFFull, sf_stage_idx_);
                }
                copy_l1_to_l0a_mx(l0a_mad, kL1SFA[sf_stage_idx_], 0u, sf_pair_in_chunk, kMadK);

                const bool is_first_k = (k_idx + k_mad_idx == 0u);
                const bool is_last_k = (k_idx + k_mad_idx + kMadK == num_k);

                for (uint32_t n_idx = 0u; n_idx < kBlockN; n_idx += kMadN) {
                    const auto l0c_mad = l0c[n_idx / kMadN].as_mad_aligned(aligned_valid_m, kMadN);
                    if (n_idx != 0u || !wait_before_l0a_load_) {
                        wait<PIPE_M, PIPE_MTE1>(kL0Empty, l0b_stage_idx_);
                    }
                    const auto l0b_stage = l0b_ptr<float8_e4m3_t>(
                        kMadN, kMadK, l0b_stage_idx_ * (L0BSizeBytes / kNumL0Stages));
                    copy_l1_to_l0b(l0b_stage, kL1B[l1_stage_idx_], n_idx, k_mad_idx);
                    copy_l1_to_l0b_mx(l0b_stage, kL1SFB[sf_stage_idx_], n_idx, sf_pair_in_chunk, kMadK);

                    notify<PIPE_MTE1, PIPE_M>(kL0Full, l0b_stage_idx_);
                    wait<PIPE_MTE1, PIPE_M>(kL0Full, l0b_stage_idx_);
                    mad(l0c_mad, l0a_mad, l0b_stage, aligned_valid_m, kMadN, kMadK,
                        is_last_k ? asc_unit_flag_mode::ENABLE_UPDATE : asc_unit_flag_mode::ENABLE_KEEP,
                        is_first_k);
                    notify<PIPE_M, PIPE_MTE1>(kL0Empty, l0b_stage_idx_);
                    l0b_stage_idx_ = (l0b_stage_idx_ + 1u) % kNumL0Stages;

                    if (!is_last_k) continue;

                    if (n_idx == 0u && pending_fix_.active) {
                        flush_pending();
                    }
                    copy_l0c_to_gm(out_dst + n_idx, l0c_mad, valid_m, kMadN, out_stride_elems, out_l2_hint);
                }
                wait_before_l0a_load_ = (kBlockN == kMadN);
                l0a_stage_idx_ = (l0a_stage_idx_ + 1u) % kNumL0Stages;
            }

            notify<PIPE_MTE1, PIPE_MTE2>(kL1AEmpty, l1_stage_idx_);
            l1_stage_idx_ = (l1_stage_idx_ + 1u) % kNumL1AStages;
            if ((sf_pair_idx + kSFPairsPerKBlock) % kNumSFPairsPerChunk == 0u ||
                k_idx + valid_k == num_k) {
                notify<PIPE_MTE1, PIPE_MTE2>(kSFEmpty, sf_stage_idx_);
                sf_stage_idx_ = (sf_stage_idx_ + 1u) % kNumSFStages;
            }
            if (pending_fix_.active && k_idx == early_flush_k) {
                flush_pending();
            }
        }

        {
            notify<PIPE_MTE2, PIPE_S>(kMte2Retire);
            if (!aborted_mid_tile) {
                prefetch_next();
            }
            const uint64_t mt0 = trace_.now();
            wait<PIPE_MTE2, PIPE_S>(kMte2Retire);
            trace_.record(mt0, trace_.now(), GmmTraceKind::kMte2Retire,
                          task.slot, task.n_tile, task.expert);
        }

        if (aborted_mid_tile) {
            flush_pending();
            return;
        }

        const event_t fev = next_fix_event();
        if (cfg.gmm_deferred_fix_publish != 0u) {
            asc_sync_notify(PIPE_FIX, PIPE_S, fev);
            pending_fix_.active = true;
            pending_fix_.is_linear1 = is_linear1;
            pending_fix_.slot = task.slot;
            pending_fix_.sig_ptr = ready_sig;
            pending_fix_.value = task.gen;
            pending_fix_.done_sig = nullptr;
            pending_fix_.done_val = 0u;
            pending_fix_.evt = fev;
        } else {
            const uint64_t ft0 = trace_.now();
            release_signal_after_fix(ready_sig, task.gen, static_cast<uint32_t>(fev));
            trace_.record(ft0, trace_.now(), GmmTraceKind::kFixSync,
                          task.slot, task.n_tile, task.expert);
        }

        const GmmTraceKind tk = is_shared
                                    ? (is_linear1 ? GmmTraceKind::kSharedGmm1Tile : GmmTraceKind::kSharedGmm2Tile)
                                    : (is_linear1 ? GmmTraceKind::kGmm1Tile : GmmTraceKind::kGmm2Tile);
        trace_.record(tile_t0, trace_.now(), tk, task.slot, task.n_tile, task.expert);
    }

    template <typename AbortFn>
    __aicore__ void execute(
        const RunConfig& cfg, const GmmTask& task, GmmDoneRecord& rec, AbortFn&& should_abort
    ) {
        execute_with_prefetch(cfg, task, rec, should_abort, []() __aicore__ {});
    }
};

}  // namespace wgs_harness

namespace deep_gemm::megamoe_pooled {

template <bool kEnableTrace, uint32_t kGmmL2, uint32_t kWReuse, bool kXReuse0, bool kOutReuse0>
struct GmmExecutorPrefetch<wgs_harness::AblationAicTileExecutor<kEnableTrace, kGmmL2, kWReuse, kXReuse0, kOutReuse0>, void> {
    template <typename AbortFn, typename PrefetchFn>
    __aicore__ static inline void execute(
        wgs_harness::AblationAicTileExecutor<kEnableTrace, kGmmL2, kWReuse, kXReuse0, kOutReuse0>& exec,
        const RunConfig& cfg, const GmmTask& task,
        GmmDoneRecord& rec, AbortFn&& should_abort, PrefetchFn&& prefetch_next
    ) {
        exec.execute_with_prefetch(cfg, task, rec, should_abort, prefetch_next);
    }
};

template <bool kEnableTrace, uint32_t kGmmL2, uint32_t kWReuse, bool kXReuse0, bool kOutReuse0>
struct GmmExecutorDeferredDone<wgs_harness::AblationAicTileExecutor<kEnableTrace, kGmmL2, kWReuse, kXReuse0, kOutReuse0>, void> {
    __aicore__ static inline bool try_attach_atomic(
        wgs_harness::AblationAicTileExecutor<kEnableTrace, kGmmL2, kWReuse, kXReuse0, kOutReuse0>& exec,
        __gm__ uint32_t* done_tiles_ptr
    ) {
        return exec.try_attach_deferred_done_atomic(done_tiles_ptr);
    }
};

template <bool kEnableTrace, uint32_t kGmmL2, uint32_t kWReuse, bool kXReuse0, bool kOutReuse0>
struct GmmExecutorTraceHook<wgs_harness::AblationAicTileExecutor<kEnableTrace, kGmmL2, kWReuse, kXReuse0, kOutReuse0>, void> {
    static constexpr bool kEnabled = kEnableTrace;
    __aicore__ static inline uint64_t now(
        const wgs_harness::AblationAicTileExecutor<kEnableTrace, kGmmL2, kWReuse, kXReuse0, kOutReuse0>& exec
    ) {
        return exec.trace_now();
    }
    __aicore__ static inline void record(
        wgs_harness::AblationAicTileExecutor<kEnableTrace, kGmmL2, kWReuse, kXReuse0, kOutReuse0>& exec,
        uint64_t t0, uint64_t t1, uint32_t kind, uint32_t slot, uint32_t n_tile, uint32_t expert
    ) {
        if constexpr (kEnableTrace) {
            exec.trace_record_raw(t0, t1, kind, slot, n_tile, expert);
        }
    }
};

}  // namespace deep_gemm::megamoe_pooled

namespace wgs_harness {

template <bool kEnableTrace, uint32_t kGmmL2, uint32_t kWReuse, bool kXReuse0 = false, bool kOutReuse0 = false>
__aicore__ inline void run_gmm_ablation_exec(
    const RunConfig& run, uint32_t local_id, bool external_dispatcher
) {
    auto* tbuf = kEnableTrace
                     ? reinterpret_cast<__gm__ GmmTraceBuffer*>(static_cast<uintptr_t>(run.gmm_trace_buf))
                     : nullptr;
    AblationAicTileExecutor<kEnableTrace, kGmmL2, kWReuse, kXReuse0, kOutReuse0> executor(tbuf, local_id);
    run_gmm_worker<DeviceMemOps>(run, local_id, executor, external_dispatcher);
    executor.finish();
}

template <bool kEnableTrace>
__aicore__ inline void dispatch_gmm_ablation(
    const RunConfig& run, uint32_t local_id, uint32_t pool_size, bool external_dispatcher
) {
    switch (run.gmm_trace_capacity) {
        case pack_gmm_ablation(kGmmL2AllBypass, kGmmWReuseNone):
            run_gmm_ablation_exec<kEnableTrace, kGmmL2AllBypass, kGmmWReuseNone>(
                run, local_id, external_dispatcher);
            break;
        case pack_gmm_ablation(kGmmL2WBypass, kGmmWReuseNone):
            run_gmm_ablation_exec<kEnableTrace, kGmmL2WBypass, kGmmWReuseNone>(
                run, local_id, external_dispatcher);
            break;
        case pack_gmm_ablation(kGmmL2NormalLV, kGmmWReuseNone):
            run_gmm_ablation_exec<kEnableTrace, kGmmL2NormalLV, kGmmWReuseNone>(
                run, local_id, external_dispatcher);
            break;
        case pack_gmm_ablation(kGmmL2NormalFV, kGmmWReuseNone):
            run_gmm_ablation_exec<kEnableTrace, kGmmL2NormalFV, kGmmWReuseNone>(
                run, local_id, external_dispatcher);
            break;
        case pack_gmm_ablation(kGmmL2Normal, kGmmWReuseExpert0):
            run_gmm_ablation_exec<kEnableTrace, kGmmL2Normal, kGmmWReuseExpert0>(
                run, local_id, external_dispatcher);
            break;
        case pack_gmm_ablation(kGmmL2Normal, kGmmWReuseTile0):
            run_gmm_ablation_exec<kEnableTrace, kGmmL2Normal, kGmmWReuseTile0>(
                run, local_id, external_dispatcher);
            break;
        case pack_gmm_ablation(kGmmL2Normal, kGmmWReuseShared):
            run_gmm_ablation_exec<kEnableTrace, kGmmL2Normal, kGmmWReuseShared>(
                run, local_id, external_dispatcher);
            break;
        case pack_gmm_ablation(kGmmL2Normal, kGmmWReuseRouted0):
            run_gmm_ablation_exec<kEnableTrace, kGmmL2Normal, kGmmWReuseRouted0>(
                run, local_id, external_dispatcher);
            break;
        case pack_gmm_ablation(kGmmL2Normal, kGmmWReuseShared, true, false):
            run_gmm_ablation_exec<kEnableTrace, kGmmL2Normal, kGmmWReuseShared, true, false>(
                run, local_id, external_dispatcher);
            break;
        case pack_gmm_ablation(kGmmL2Normal, kGmmWReuseShared, true, true):
            run_gmm_ablation_exec<kEnableTrace, kGmmL2Normal, kGmmWReuseShared, true, true>(
                run, local_id, external_dispatcher);
            break;
        default:
            if (external_dispatcher) {
                run_gmm_pool_external_dispatch(run, local_id, pool_size);
            } else {
                run_gmm_pool(run, local_id, pool_size);
            }
            break;
    }
}

template <bool kSupportTrace = true>
__aicore__ inline void run_gmm_pool_ablation(
    const RunConfig& run, uint32_t local_id, uint32_t pool_size, bool external_dispatcher
) {
    if (local_id >= pool_size || pool_size == 0u || pool_size > kMaxAICores) return;
    if (run.gmm_trace_capacity == 0u) {
        if (external_dispatcher) {
            run_gmm_pool_external_dispatch(run, local_id, pool_size);
        } else {
            run_gmm_pool(run, local_id, pool_size);
        }
        return;
    }
    if constexpr (kSupportTrace) {
        if (run.gmm_trace_enabled != 0u && run.gmm_trace_buf != 0u) {
            dispatch_gmm_ablation<true>(run, local_id, pool_size, external_dispatcher);
        } else {
            dispatch_gmm_ablation<false>(run, local_id, pool_size, external_dispatcher);
        }
    } else {
        dispatch_gmm_ablation<false>(run, local_id, pool_size, external_dispatcher);
    }
}

}  // namespace wgs_harness

#endif  // __CCE__
