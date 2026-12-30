/* Copyright (c) 2026 TileXR Project.
 * Shared Host/Device ABI for 8-node 64-rank CLOS-only URMA + MEM mixed-ratio benchmark.
 * Supports both multi-peer AllToAll (56 remote peers) and 64-rank Pairwise bidirectional control.
 * - URMA (1 core = 1 QP, default 16+8=24 cores): up to 64x64B per-peer WQE template table cached
 *   once in UB (4 KiB), 4B packed (peerIdx<<24 | chunkInPeer) tasks, 64-WQE 128-thread SIMT build.
 * - MEM (default 32 cores): 1 KiB UB per-peer base table + 16 KiB UB task cache + 128 KiB deep
 *   multi-chunk-per-event MTE2->MTE3 pipeline (4 MiB in flight across 32 cores).
 */
#pragma once
#include <cstdint>

namespace ClosScaleBench {

constexpr uint32_t kBbBytes = 64;
constexpr uint32_t kMaxBatch = 64;
constexpr uint32_t kFanoutThreads = 128;
constexpr uint32_t kMaxCores = 64;
constexpr uint32_t kMaxPeers = 64;

constexpr uint32_t kSqeFlagFencedCompletion = 0x2DU;

constexpr uint32_t kRoleIdle = 0U;
constexpr uint32_t kRoleUrmaSix = 1U;
constexpr uint32_t kRoleUrmaTwo = 2U;
constexpr uint32_t kRoleMem = 3U;

struct Batch {
    uint32_t idxByteOffset; // 32B-aligned offset into packed uint32_t task buffer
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
    uint64_t sqBase;
    uint64_t sqDoorbell;
    uint64_t sqHead;
    uint64_t sqTail;
    uint64_t cqBase;
    uint64_t cqDoorbell;
    uint64_t cqTail;
    uint64_t slotByteOffset;      // slot * totalBytes added to every peer slice base
    uint32_t peerTableByteOffset; // 32B-aligned offset into peerTables GM buffer
    uint32_t numPeers;            // active peers (1..kMaxPeers)
    uint32_t cqMask;
    uint32_t cqShift;
    uint32_t cqBegin;
    uint32_t cqeCount;
    uint32_t sqDepth;
    uint32_t finalHead;
    uint32_t firstBatch;
    uint32_t batches;
    uint32_t idxByteOffset; // 32B-aligned offset into packed uint32_t task buffer (for MEM)
    uint32_t totalTasks;    // total chunks for this core
    uint32_t chunkBytes;    // transfer granularity in bytes (multiple of 32)
    uint32_t role;
    uint32_t pad0;
    uint32_t pad1;
};
static_assert(sizeof(CoreDesc) == 128);

struct CoreTiming {
    uint64_t startCycle;
    uint64_t submitDoneCycle;
    uint64_t endCycle;
    uint32_t role;
    uint32_t taskCount;
};
static_assert(sizeof(CoreTiming) == 32);

} // namespace ClosScaleBench
