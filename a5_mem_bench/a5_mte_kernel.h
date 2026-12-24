#pragma once

#include <cstdint>

extern "C" {

void launch_a5_verify_fill_u64(
    uint32_t blockDim, void* stream,
    uint64_t bufAddr, uint64_t outBuf,
    uint64_t numBytes, uint64_t roundId, uint64_t devId, uint32_t op);

void launch_a5_mte_bw_u64(
    uint32_t blockDim, void* stream,
    uint64_t hostA, uint64_t hbmA,
    uint64_t hostB, uint64_t hbmB,
    uint64_t timingAddr, uint64_t sinkAddr,
    uint64_t totalBytes, uint64_t poolBytes,
    uint32_t tileBytes, uint32_t loops,
    uint32_t mode, uint32_t flags);

void launch_a5_mte_lat_u64(
    void* stream,
    uint64_t hostPool, uint64_t timingAddr,
    uint64_t poolBytes, uint32_t sizeBytes,
    uint32_t strideBytes, uint32_t iters,
    uint32_t mode, uint32_t doDcci);

void launch_a5_mte_gather_scatter_u64(
    uint32_t blockDim, void* stream,
    uint64_t hostPool, uint64_t hbmContig, uint64_t indicesAddr,
    uint64_t timingAddr,
    uint64_t numRows, uint32_t rowBytes, uint32_t loops, uint32_t dir);

} // extern "C"

inline void launch_a5_verify_fill(
    uint32_t blockDim, void* stream,
    void* bufAddr, void* outBuf,
    uint64_t numBytes, uint64_t roundId, uint64_t devId, uint32_t op)
{
    launch_a5_verify_fill_u64(
        blockDim, stream,
        reinterpret_cast<uintptr_t>(bufAddr), reinterpret_cast<uintptr_t>(outBuf),
        numBytes, roundId, devId, op);
}

inline void launch_a5_mte_bw(
    uint32_t blockDim, void* stream,
    void* hostA, void* hbmA,
    void* hostB, void* hbmB,
    void* timingAddr, void* sinkAddr,
    uint64_t totalBytes, uint64_t poolBytes,
    uint32_t tileBytes, uint32_t loops,
    uint32_t mode, uint32_t flags)
{
    launch_a5_mte_bw_u64(
        blockDim, stream,
        reinterpret_cast<uintptr_t>(hostA), reinterpret_cast<uintptr_t>(hbmA),
        reinterpret_cast<uintptr_t>(hostB), reinterpret_cast<uintptr_t>(hbmB),
        reinterpret_cast<uintptr_t>(timingAddr), reinterpret_cast<uintptr_t>(sinkAddr),
        totalBytes, poolBytes, tileBytes, loops, mode, flags);
}

inline void launch_a5_mte_lat(
    void* stream,
    void* hostPool, void* timingAddr,
    uint64_t poolBytes, uint32_t sizeBytes,
    uint32_t strideBytes, uint32_t iters,
    uint32_t mode, uint32_t doDcci)
{
    launch_a5_mte_lat_u64(
        stream,
        reinterpret_cast<uintptr_t>(hostPool), reinterpret_cast<uintptr_t>(timingAddr),
        poolBytes, sizeBytes, strideBytes, iters, mode, doDcci);
}

inline void launch_a5_mte_gather_scatter(
    uint32_t blockDim, void* stream,
    void* hostPool, void* hbmContig, void* indicesAddr,
    void* timingAddr,
    uint64_t numRows, uint32_t rowBytes, uint32_t loops, uint32_t dir)
{
    launch_a5_mte_gather_scatter_u64(
        blockDim, stream,
        reinterpret_cast<uintptr_t>(hostPool), reinterpret_cast<uintptr_t>(hbmContig),
        reinterpret_cast<uintptr_t>(indicesAddr), reinterpret_cast<uintptr_t>(timingAddr),
        numRows, rowBytes, loops, dir);
}
