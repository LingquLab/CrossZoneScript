#pragma once

// Copyright (c) 2026, MegaMoE Single-NPU Memory Contention Microbenchmark Suite.
// Reserved slot for Step 5:
//   - Step 5a: topk_weights (24 KiB) cached scatter vs 24 KiB MTE2->UB vs uncached
//   - Step 5b: Multi-core asc_atomic_add / asc_atomic_cas scaling under Probe C (L2 load)

#ifdef __CCE__

#include "bench_common.hpp"
#include "device_primitives.hpp"

namespace a5_mem_bench::dev {

__aicore__ inline void run_step5_stub(const BenchArgs&, uint32_t) {
    // Intentionally reserved for Phase 2 extension.
}

}  // namespace a5_mem_bench::dev

#endif  // __CCE__
