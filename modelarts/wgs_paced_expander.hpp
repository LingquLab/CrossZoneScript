#pragma once

// Copyright (c) 2026, DeepGEMM Ascend contributors.
// Standalone harness wrapper adding configurable scalar pacing gaps for Pool W:
//   - w_slot_gap_us   = (run.reserved >> 16) & 0xff : quiet gap between consecutive slot expansions
//   - w_nblock_gap_us = (run.reserved >> 24) & 0xff : quiet gap between consecutive N512 blocks inside a slot

#ifdef __CCE__

#include <cstdint>
#include <deep_gemm/megamoe_pooled/weights/weights.hpp>

namespace wgs_harness {

using namespace deep_gemm;
using namespace deep_gemm::megamoe_pooled;
namespace w = deep_gemm::megamoe_pooled::weights;

constexpr uint64_t kCyclesPerUs = 1000ull;

template <uint32_t kMaxChunkK32 = w::kDefaultMaxChunkK32>
struct PacedAivK32DoubleBufferExpander {
    using Base = w::AivK32DoubleBufferExpander<kMaxChunkK32>;

    uint64_t slot_gap_cycles = 0u;
    uint64_t nblock_gap_cycles = 0u;
    uint32_t slots_started = 0u;

    template <typename StopFn>
    __aicore__ inline bool expand_worker_slice(
        const w::WeightsPlan& plan, uint32_t layer_idx, uint32_t expert, uint32_t slot,
        w::K32Range range, StopFn&& should_stop
    ) {
        if (range.count() == 0u) return true;

        if (slot_gap_cycles > 0u && slots_started > 0u) {
            DeviceMemOps::backoff(slot_gap_cycles);
        }
        ++slots_started;

        if (nblock_gap_cycles == 0u) {
            Base base{};
            return base.expand_worker_slice(plan, layer_idx, expert, slot, range, should_stop);
        }

        constexpr ub_ptr<uint8_t> packed(1u, Base::kMaxInBytes, 0u);
        constexpr ub_ptr<uint8_t> expanded(1u, Base::kMaxOutBytes, 2u * Base::kMaxInBytes);

        constexpr PipeEvent<PIPE_MTE2, PIPE_V> ev_in_full{0u};
        constexpr PipeEvent<PIPE_V, PIPE_MTE2> ev_in_empty{0u};
        constexpr PipeEvent<PIPE_V, PIPE_MTE3> ev_out_full{0u};
        constexpr PipeEvent<PIPE_MTE3, PIPE_V> ev_out_empty{0u};
        constexpr PipeEvent<PIPE_MTE3, PIPE_S> ev_n_drain{4u};

        const uint32_t K = plan.layer_k(layer_idx);
        const uint32_t n_blocks = plan.layer_n_blocks(layer_idx);
        const uint64_t slot_bytes = plan.layer_slot_bytes(layer_idx);
        const uint64_t w4_base = plan.layer_w4_base(layer_idx) + plan.layer_w4_expert_offset(layer_idx, expert);
        const uint64_t pool_base = plan.workspace_base + plan.layer_pool_region(layer_idx).offset;

        notify<PIPE_V, PIPE_MTE2>(ev_in_empty, 0u);
        notify<PIPE_V, PIPE_MTE2>(ev_in_empty, 1u);
        notify<PIPE_MTE3, PIPE_V>(ev_out_empty, 0u);
        notify<PIPE_MTE3, PIPE_V>(ev_out_empty, 1u);

        bool stopped = false;
        uint32_t step = 0u;
        for (uint32_t n = 0u; n < n_blocks; ++n) {
            if (should_stop()) {
                stopped = true;
                break;
            }
            for (uint32_t k32 = range.begin; k32 < range.end; ) {
                const uint32_t rem = range.end - k32;
                const uint32_t chunk = rem > kMaxChunkK32 ? kMaxChunkK32 : rem;
                const uint32_t buf = step & 1u;
                const uint32_t in_bytes = chunk * Base::kStripInBytes;
                const uint32_t out_bytes = chunk * Base::kStripOutBytes;

                auto* src = reinterpret_cast<__gm__ uint8_t*>(
                    static_cast<uintptr_t>(w4_base + w4_k32_slice_byte_offset(n, k32, K))
                );
                auto* dst = reinterpret_cast<__gm__ uint8_t*>(
                    static_cast<uintptr_t>(pool_base + w_pool_k32_slice_byte_offset(slot, n, k32, K, slot_bytes))
                );

                wait<PIPE_V, PIPE_MTE2>(ev_in_empty, buf);
                copy_gm_to_ub(packed[buf], src, in_bytes, asc_load_l2_cache_mode::NOTALLOC_KEEP);
                notify<PIPE_MTE2, PIPE_V>(ev_in_full, buf);

                wait<PIPE_MTE2, PIPE_V>(ev_in_full, buf);
                wait<PIPE_MTE3, PIPE_V>(ev_out_empty, buf);
                Base::cast_k32_chunk(chunk, packed[buf].ptr(), expanded[buf].ptr());
                notify<PIPE_V, PIPE_MTE2>(ev_in_empty, buf);
                notify<PIPE_V, PIPE_MTE3>(ev_out_full, buf);

                wait<PIPE_V, PIPE_MTE3>(ev_out_full, buf);
                copy_ub_to_gm(dst, expanded[buf], 1u, out_bytes, out_bytes,
                              asc_store_l2_cache_mode::NORMAL_FIRST_VICTIM);
                notify<PIPE_MTE3, PIPE_V>(ev_out_empty, buf);

                k32 += chunk;
                ++step;
            }
            if (n + 1u < n_blocks) {
                notify<PIPE_MTE3, PIPE_S>(ev_n_drain);
                wait<PIPE_MTE3, PIPE_S>(ev_n_drain);
                asc_sync_data_barrier(DSB_DDR);
                DeviceMemOps::backoff(nblock_gap_cycles);
            }
        }

        wait<PIPE_V, PIPE_MTE2>(ev_in_empty, 0u);
        wait<PIPE_V, PIPE_MTE2>(ev_in_empty, 1u);
        wait<PIPE_MTE3, PIPE_V>(ev_out_empty, 0u);
        wait<PIPE_MTE3, PIPE_V>(ev_out_empty, 1u);
        return !stopped;
    }

    __aicore__ inline void drain_writes() {
        Base base{};
        base.drain_writes();
    }

    __aicore__ inline void finish() {
        Base base{};
        base.finish();
    }
};

__aicore__ inline void run_weights_pool_paced(
    const RunConfig& run, uint32_t local_id, uint32_t pool_size,
    __gm__ w::WeightsTraceBuffer* trace_buf = nullptr
) {
    w::WeightsPlan plan{};
    w::load_weights_plan(run, plan);
    const uint32_t slot_gap_us = (run.reserved >> 16u) & 0xffu;
    const uint32_t nblock_gap_us = (run.reserved >> 24u) & 0xffu;
    if (slot_gap_us == 0u && nblock_gap_us == 0u) {
        w::run_weights_pool_with_plan<w::kDefaultMaxChunkK32>(plan, local_id, pool_size, trace_buf);
        return;
    }
    PacedAivK32DoubleBufferExpander<w::kDefaultMaxChunkK32> expander{};
    expander.slot_gap_cycles = static_cast<uint64_t>(slot_gap_us) * kCyclesPerUs;
    expander.nblock_gap_cycles = static_cast<uint64_t>(nblock_gap_us) * kCyclesPerUs;
    w::run_weights_worker<DeviceMemOps>(plan, local_id, pool_size, expander, trace_buf);
}

}  // namespace wgs_harness

#endif  // __CCE__
