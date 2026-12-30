/* Copyright (c) 2026 TileXR Project.
 * Shared Host/Device ABI (v2 maxed-out baselines) for P2P CLOS URMA+MEM mixed-ratio bandwidth benchmark.
 * - URMA: 1 AIV core per QP (default 16+8=24 cores), 64B constant WQE template cached in UB,
 *         compact uint32_t chunk-index batches (up to 64 WQEs/SIMT VF_CALL, 2-stage double-buffered).
 * - MEM : N AIV cores (default 32), UB-cached chunk indices, full 128 KiB multi-chunk-per-event
 *         deep MTE2->MTE3 pipeline (up to 128 KiB in flight per core even at 512B/1KiB granularity).
 */
#pragma once
#include <cstdint>

namespace ClosP2pBench {

constexpr uint32_t kBbBytes = 64;
constexpr uint32_t kMaxBatch = 64;
constexpr uint32_t kFanoutThreads = 128;
constexpr uint32_t kMaxCores = 64;

// Ordinary WQE flag=0; final WQE in round sets RO|COMP_ORDER|FENCE|COMPLETION (0x2D).
constexpr uint32_t kSqeFlagFencedCompletion = 0x2DU;

constexpr uint32_t kRoleIdle = 0U;
constexpr uint32_t kRoleUrmaSix = 1U;
constexpr uint32_t kRoleUrmaTwo = 2U;
constexpr uint32_t kRoleMem = 3U;

struct Batch {
    uint32_t idxByteOffset; // 32-byte aligned offset into indices GM buffer
    uint32_t count;         // number of WQEs in this batch (1..kMaxBatch)
    uint32_t headStart;     // SQ head of first WQE in this batch
    uint32_t sqOffset;      // byte offset into SQ ring
    uint32_t firstBytes;    // contiguous SQ bytes before wrap
    uint32_t secondBytes;   // wrapped SQ bytes at offset 0
    uint32_t finalHead;     // SQ head after this batch (doorbell value)
    uint32_t isLastBatch;   // 1 if final batch of round
};
static_assert(sizeof(Batch) == 32);

struct CoreDesc {
    uint64_t wqeTemplate[8]; // 64B constant WQE template at offset 0 (32B aligned!)
    uint64_t sqBase;
    uint64_t sqDoorbell;
    uint64_t sqHead;
    uint64_t sqTail;
    uint64_t cqBase;
    uint64_t cqDoorbell;
    uint64_t cqTail;
    uint64_t localBase;
    uint64_t remoteBase;
    uint32_t cqMask;
    uint32_t cqShift;
    uint32_t cqBegin;
    uint32_t cqeCount;
    uint32_t sqDepth;
    uint32_t finalHead;
    uint32_t firstBatch;
    uint32_t batches;
    uint32_t idxByteOffset; // 32-byte aligned offset into indices GM buffer (for MEM)
    uint32_t totalTasks;    // total chunks for this core (URMA WQEs or MEM chunks)
    uint32_t chunkBytes;    // transfer granularity in bytes (multiple of 32)
    uint32_t role;
    uint32_t pad0;
    uint32_t pad1;
};
static_assert(sizeof(CoreDesc) == 192);

struct CoreTiming {
    uint64_t startCycle;
    uint64_t submitDoneCycle;
    uint64_t endCycle;
    uint32_t role;
    uint32_t taskCount;
};
static_assert(sizeof(CoreTiming) == 32);

} // namespace ClosP2pBench
