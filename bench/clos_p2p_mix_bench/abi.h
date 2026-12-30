/* Copyright (c) 2026 TileXR Project.
 * Shared Host/Device ABI for P2P CLOS URMA+MEM mixed-ratio bandwidth benchmark.
 * - URMA: 1 AIV core per QP (e.g., 16 six-port + 8 two-port = 24 cores), single-SGE WRITE, 2-stage double-buffered.
 * - MEM : N AIV cores (default 32), dynamic multi-slot pipelined MTE2->MTE3 remote HBM write.
 */
#pragma once
#include <cstdint>

namespace ClosP2pBench {

constexpr uint32_t kBbBytes = 64;
constexpr uint32_t kMaxBatch = 32;
constexpr uint32_t kFanoutThreads = 128;
constexpr uint32_t kMaxCores = 64;

// Ordinary WQE flag=0; final WQE in round sets RO|COMP_ORDER|FENCE|COMPLETION (0x2D).
constexpr uint32_t kSqeFlagFencedCompletion = 0x2DU;

constexpr uint32_t kRoleIdle = 0U;
constexpr uint32_t kRoleUrmaSix = 1U;
constexpr uint32_t kRoleUrmaTwo = 2U;
constexpr uint32_t kRoleMem = 3U;

enum Column : uint32_t {
    OutWord,
    Head,
    Control,
    TargetHint,
    Tp,
    Segment,
    Eid0,
    Eid1,
    Eid2,
    Eid3,
    RemoteToken,
    RemoteLo,
    RemoteHi,
    LocalToken,
    LocalLo,
    LocalHi,
    SgeCount,
    Length,
    ColumnCount
};

struct Batch {
    uint32_t columnsOffset;
    uint32_t count;
    uint32_t pitch;
    uint32_t firstBytes;
    uint32_t secondBytes;
    uint32_t finalHead;
    uint32_t sqOffset;
    uint32_t reserved;
};
static_assert(sizeof(Batch) == 32);

struct MemTask {
    uint64_t src;
    uint64_t dst;
    uint32_t bytes;
    uint32_t reserved;
};
static_assert(sizeof(MemTask) == 24);

struct CoreDesc {
    uint64_t sqBase;
    uint64_t sqDoorbell;
    uint64_t sqHead;
    uint64_t sqTail;
    uint64_t cqBase;
    uint64_t cqDoorbell;
    uint64_t cqTail;
    uint32_t cqMask;
    uint32_t cqShift;
    uint32_t cqBegin;
    uint32_t cqeCount;
    uint32_t firstBatch;
    uint32_t batches;
    uint32_t finalHead;
    uint32_t role;
    uint32_t memOffset;
    uint32_t memCount;
};
static_assert(sizeof(CoreDesc) == 96);

struct CoreTiming {
    uint64_t startCycle;
    uint64_t submitDoneCycle;
    uint64_t endCycle;
    uint32_t role;
    uint32_t taskCount;
};
static_assert(sizeof(CoreTiming) == 32);

} // namespace ClosP2pBench
