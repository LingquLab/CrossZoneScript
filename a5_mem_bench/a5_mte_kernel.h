#pragma once

#include <cstdint>

extern "C" {

// op: 0 = fill deterministic pattern, 1 = verify deterministic pattern
// outBuf: uint64_t[blockDim * 4] -> per block: [mismatch_count, first_bad_idx, first_got, first_exp]
void launch_a5_verify_fill(
    uint32_t blockDim, void* stream,
    void* bufAddr, void* outBuf,
    uint64_t numBytes, uint64_t roundId, uint64_t devId, uint32_t op);

// mode:
//   1 = H2D_MTE2_ONLY (HostA -> UB)
//   2 = H2D_E2E       (HostA -> UB -> HbmA)
//   3 = D2H_MTE3_ONLY (UB -> HostA)
//   4 = D2H_E2E       (HbmA -> UB -> HostA)
//   5 = BIDIR_SPLIT   (even blocks: HostA->HbmA, odd blocks: HbmB->HostB)
//   6 = BIDIR_SAME_E2E (each block: HostA->HbmA and HbmB->HostB)
//   7 = BIDIR_SAME_RAW (each block: MTE2 HostA->ub0 + MTE3 ub1->HostB)
// flags: bit0 = 1 -> single-buffer (disable ping-pong) for P2 ablation
// timingAddr: uint64_t[blockDim * 2] -> [tStart, tEnd] per block
// sinkAddr:   uint64_t[blockDim]     -> anti-DCE sink
void launch_a5_mte_bw(
    uint32_t blockDim, void* stream,
    void* hostA, void* hbmA,
    void* hostB, void* hbmB,
    void* timingAddr, void* sinkAddr,
    uint64_t totalBytes, uint64_t poolBytes,
    uint32_t tileBytes, uint32_t loops,
    uint32_t mode, uint32_t flags);

// Single-AIV serial dependent latency probe (must launch with blockDim == 1)
// mode: 0 = H2D_COLD, 1 = H2D_WARM, 2 = D2H_COLD, 3 = D2H_WARM
// timingAddr: uint64_t[4] -> [tStart, tEnd, sinkVal, iters]
void launch_a5_mte_lat(
    void* stream,
    void* hostPool, void* timingAddr,
    uint64_t poolBytes, uint32_t sizeBytes,
    uint32_t strideBytes, uint32_t iters,
    uint32_t mode, uint32_t doDcci);

// P4: Discrete Gather H2D (dir=0: hostPool[idx] -> hbmContig[i])
//     or Scatter D2H (dir=1: hbmContig[i] -> hostPool[idx])
void launch_a5_mte_gather_scatter(
    uint32_t blockDim, void* stream,
    void* hostPool, void* hbmContig, void* indicesAddr,
    void* timingAddr,
    uint64_t numRows, uint32_t rowBytes, uint32_t loops, uint32_t dir);

} // extern "C"
