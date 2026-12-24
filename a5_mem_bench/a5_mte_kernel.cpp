#include "kernel_operator.h"
#include <cstdint>

namespace {

constexpr uint32_t kVerifyUbBytes = 32U * 1024U; // 32 KiB = 4096 uint64_t
constexpr uint32_t kMaxTileBytes = 88U * 1024U;  // 2 * 88 KiB = 176 KiB <= AIV UB

__aicore__ inline uint64_t ExpectedWord(uint64_t roundId, uint64_t devId, uint64_t wordIdx)
{
    return (roundId << 40) ^ (devId << 32) ^ (wordIdx * 0x9E3779B97F4A7C15ULL) ^ 0xA5A55A5A12345678ULL;
}

__aicore__ inline void DcciFlushLine(__gm__ uint64_t* ptr)
{
    AscendC::GlobalTensor<uint64_t> t;
    t.SetGlobalBuffer(ptr, 8);
    AscendC::DataCacheCleanAndInvalid<uint64_t, AscendC::CacheLine::SINGLE_CACHE_LINE,
                                      AscendC::DcciDst::CACHELINE_OUT>(t);
}

__aicore__ inline void RunE2ECopy(
    __gm__ uint8_t* dstBase, __gm__ uint8_t* srcBase,
    uint64_t sliceBytes, uint32_t tileBytes,
    AscendC::LocalTensor<uint8_t>& ub0, AscendC::LocalTensor<uint8_t>& ub1,
    bool singleBuf)
{
    const uint64_t numTiles = sliceBytes / tileBytes;
    if (numTiles == 0) {
        return;
    }
    AscendC::GlobalTensor<uint8_t> dstGm, srcGm;
    dstGm.SetGlobalBuffer(dstBase, sliceBytes);
    srcGm.SetGlobalBuffer(srcBase, sliceBytes);

    if (singleBuf) {
        for (uint64_t t = 0; t < numTiles; ++t) {
            const uint64_t off = t * tileBytes;
            AscendC::DataCopy(ub0, srcGm[off], tileBytes);
            AscendC::SetFlag<AscendC::HardEvent::MTE2_MTE3>(EVENT_ID0);
            AscendC::WaitFlag<AscendC::HardEvent::MTE2_MTE3>(EVENT_ID0);
            AscendC::DataCopy(dstGm[off], ub0, tileBytes);
            AscendC::SetFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID0);
            AscendC::WaitFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID0);
        }
        return;
    }

    AscendC::SetFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID0);
    AscendC::SetFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID1);
    for (uint64_t t = 0; t < numTiles; ++t) {
        const uint64_t off = t * tileBytes;
        if ((t & 1ULL) == 0ULL) {
            AscendC::WaitFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID0);
            AscendC::DataCopy(ub0, srcGm[off], tileBytes);
            AscendC::SetFlag<AscendC::HardEvent::MTE2_MTE3>(EVENT_ID0);
            AscendC::WaitFlag<AscendC::HardEvent::MTE2_MTE3>(EVENT_ID0);
            AscendC::DataCopy(dstGm[off], ub0, tileBytes);
            AscendC::SetFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID0);
        } else {
            AscendC::WaitFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID1);
            AscendC::DataCopy(ub1, srcGm[off], tileBytes);
            AscendC::SetFlag<AscendC::HardEvent::MTE2_MTE3>(EVENT_ID1);
            AscendC::WaitFlag<AscendC::HardEvent::MTE2_MTE3>(EVENT_ID1);
            AscendC::DataCopy(dstGm[off], ub1, tileBytes);
            AscendC::SetFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID1);
        }
    }
    AscendC::WaitFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID0);
    AscendC::WaitFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID1);
}

__aicore__ inline void RunMte2Only(
    __gm__ uint8_t* srcBase, uint64_t sliceBytes, uint32_t tileBytes,
    AscendC::LocalTensor<uint8_t>& ub0, AscendC::LocalTensor<uint8_t>& ub1)
{
    const uint64_t numTiles = sliceBytes / tileBytes;
    if (numTiles == 0) {
        return;
    }
    AscendC::GlobalTensor<uint8_t> srcGm;
    srcGm.SetGlobalBuffer(srcBase, sliceBytes);
    for (uint64_t t = 0; t < numTiles; ++t) {
        const uint64_t off = t * tileBytes;
        if ((t & 1ULL) == 0ULL) {
            AscendC::DataCopy(ub0, srcGm[off], tileBytes);
        } else {
            AscendC::DataCopy(ub1, srcGm[off], tileBytes);
        }
    }
}

__aicore__ inline void RunMte3Only(
    __gm__ uint8_t* dstBase, uint64_t sliceBytes, uint32_t tileBytes,
    AscendC::LocalTensor<uint8_t>& ub0, AscendC::LocalTensor<uint8_t>& ub1)
{
    const uint64_t numTiles = sliceBytes / tileBytes;
    if (numTiles == 0) {
        return;
    }
    AscendC::GlobalTensor<uint8_t> dstGm;
    dstGm.SetGlobalBuffer(dstBase, sliceBytes);
    for (uint64_t t = 0; t < numTiles; ++t) {
        const uint64_t off = t * tileBytes;
        if ((t & 1ULL) == 0ULL) {
            AscendC::DataCopy(dstGm[off], ub0, tileBytes);
        } else {
            AscendC::DataCopy(dstGm[off], ub1, tileBytes);
        }
    }
}

__aicore__ inline void ComputeBlockSlice(
    uint64_t totalBytes, uint32_t unitBytes, uint32_t blkId, uint32_t blkNum,
    uint64_t& myOff, uint64_t& myBytes)
{
    const uint64_t totalUnits = totalBytes / unitBytes;
    const uint64_t baseUnits = totalUnits / blkNum;
    const uint64_t remUnits = totalUnits % blkNum;
    const uint64_t myUnits = baseUnits + (blkId < remUnits ? 1ULL : 0ULL);
    const uint64_t startUnit = blkId * baseUnits + (blkId < remUnits ? blkId : remUnits);
    myOff = startUnit * unitBytes;
    myBytes = myUnits * unitBytes;
}

} // namespace

extern "C" __global__ __aicore__ void a5_verify_fill_kernel(
    uint64_t bufAddr, uint64_t outBuf,
    uint64_t numBytes, uint64_t roundId, uint64_t devId, uint32_t op)
{
    if constexpr (g_coreType != AscendC::AIV) {
        return;
    }
    const uint32_t blkId = AscendC::GetBlockIdx();
    const uint32_t blkNum = AscendC::GetBlockNum();

    // Unit is 32 bytes (4 uint64_t) for DataCopy alignment
    const uint64_t totalChunks32 = numBytes / 32ULL;
    const uint64_t baseC = totalChunks32 / blkNum;
    const uint64_t remC = totalChunks32 % blkNum;
    const uint64_t myC = baseC + (blkId < remC ? 1ULL : 0ULL);
    const uint64_t startC = blkId * baseC + (blkId < remC ? blkId : remC);
    const uint64_t startWord = startC * 4ULL;
    const uint64_t myWords = myC * 4ULL;

    AscendC::TPipe pipe;
    AscendC::TBuf<AscendC::QuePosition::VECCALC> tBuf;
    pipe.InitBuffer(tBuf, kVerifyUbBytes);
    auto ub64 = tBuf.Get<uint64_t>(kVerifyUbBytes / 8U);

    auto* gm64 = reinterpret_cast<__gm__ uint64_t*>(bufAddr);
    auto* out64 = reinterpret_cast<__gm__ uint64_t*>(outBuf);

    constexpr uint64_t kMaxWordsPerTile = kVerifyUbBytes / 8ULL; // 4096
    // Per-block output stride is 16 uint64_t (128 bytes) to avoid any cacheline false sharing
    const uint64_t outOff = static_cast<uint64_t>(blkId) * 16ULL;

    if (op == 0U) {
        AscendC::GlobalTensor<uint64_t> dstGm;
        dstGm.SetGlobalBuffer(gm64 + startWord, myWords);
        for (uint64_t done = 0; done < myWords; done += kMaxWordsPerTile) {
            uint64_t cnt = myWords - done;
            if (cnt > kMaxWordsPerTile) cnt = kMaxWordsPerTile;
            for (uint64_t i = 0; i < cnt; ++i) {
                ub64.SetValue(i, ExpectedWord(roundId, devId, startWord + done + i));
            }
            AscendC::SetFlag<AscendC::HardEvent::S_MTE3>(EVENT_ID0);
            AscendC::WaitFlag<AscendC::HardEvent::S_MTE3>(EVENT_ID0);
            AscendC::DataCopy(dstGm[done], ub64, static_cast<uint32_t>(cnt));
            AscendC::SetFlag<AscendC::HardEvent::MTE3_S>(EVENT_ID0);
            AscendC::WaitFlag<AscendC::HardEvent::MTE3_S>(EVENT_ID0);
        }
        AscendC::PipeBarrier<PIPE_ALL>();
        if (out64 != nullptr) {
            ub64.SetValue(0, 0ULL);
            ub64.SetValue(1, myWords);
            ub64.SetValue(2, 0ULL);
            ub64.SetValue(3, 0ULL);
            AscendC::SetFlag<AscendC::HardEvent::S_MTE3>(EVENT_ID0);
            AscendC::WaitFlag<AscendC::HardEvent::S_MTE3>(EVENT_ID0);
            AscendC::GlobalTensor<uint64_t> outGm;
            outGm.SetGlobalBuffer(out64 + outOff, 4);
            AscendC::DataCopy(outGm, ub64, 4U);
            AscendC::PipeBarrier<PIPE_ALL>();
        }
    } else {
        AscendC::GlobalTensor<uint64_t> srcGm;
        srcGm.SetGlobalBuffer(gm64 + startWord, myWords);
        uint64_t mismatches = 0ULL;
        uint64_t firstIdx = 0ULL;
        uint64_t firstGot = 0ULL;
        uint64_t firstExp = 0ULL;
        for (uint64_t done = 0; done < myWords; done += kMaxWordsPerTile) {
            uint64_t cnt = myWords - done;
            if (cnt > kMaxWordsPerTile) cnt = kMaxWordsPerTile;
            AscendC::DataCopy(ub64, srcGm[done], static_cast<uint32_t>(cnt));
            AscendC::SetFlag<AscendC::HardEvent::MTE2_S>(EVENT_ID0);
            AscendC::WaitFlag<AscendC::HardEvent::MTE2_S>(EVENT_ID0);
            for (uint64_t i = 0; i < cnt; ++i) {
                const uint64_t got = ub64.GetValue(i);
                const uint64_t exp = ExpectedWord(roundId, devId, startWord + done + i);
                if (got != exp) {
                    if (mismatches == 0ULL) {
                        firstIdx = startWord + done + i;
                        firstGot = got;
                        firstExp = exp;
                    }
                    ++mismatches;
                }
            }
        }
        AscendC::PipeBarrier<PIPE_ALL>();
        ub64.SetValue(0, mismatches);
        ub64.SetValue(1, firstIdx);
        ub64.SetValue(2, firstGot);
        ub64.SetValue(3, firstExp);
        AscendC::SetFlag<AscendC::HardEvent::S_MTE3>(EVENT_ID0);
        AscendC::WaitFlag<AscendC::HardEvent::S_MTE3>(EVENT_ID0);
        AscendC::GlobalTensor<uint64_t> outGm;
        outGm.SetGlobalBuffer(out64 + outOff, 4);
        AscendC::DataCopy(outGm, ub64, 4U);
        AscendC::PipeBarrier<PIPE_ALL>();
    }
}

extern "C" __global__ __aicore__ void a5_mte_bw_kernel(
    uint64_t hostA, uint64_t hbmA,
    uint64_t hostB, uint64_t hbmB,
    uint64_t timingAddr, uint64_t sinkAddr,
    uint64_t totalBytes, uint64_t poolBytes,
    uint32_t tileBytes, uint32_t loops,
    uint32_t mode, uint32_t flags)
{
    if constexpr (g_coreType != AscendC::AIV) {
        return;
    }
    const uint32_t blkId = AscendC::GetBlockIdx();
    const uint32_t blkNum = AscendC::GetBlockNum();
    const bool singleBuf = ((flags & 1U) != 0U);

    if (tileBytes == 0U || tileBytes > kMaxTileBytes || (tileBytes & 31U) != 0U) {
        return;
    }

    AscendC::TPipe pipe;
    AscendC::TBuf<AscendC::QuePosition::VECCALC> tBuf;
    const uint32_t ubTotal = (mode == 6U) ? (tileBytes * 4U) : (tileBytes * 2U);
    pipe.InitBuffer(tBuf, ubTotal);
    auto ub0 = tBuf.GetWithOffset<uint8_t>(tileBytes, 0U);
    auto ub1 = tBuf.GetWithOffset<uint8_t>(tileBytes, tileBytes);

    // Pre-fill UB for MTE3-only / raw bidir modes
    if (mode == 3U || mode == 7U) {
        auto ub0_64 = ub0.ReinterpretCast<uint64_t>();
        auto ub1_64 = ub1.ReinterpretCast<uint64_t>();
        const uint32_t n64 = tileBytes / 8U;
        for (uint32_t i = 0; i < n64; ++i) {
            ub0_64.SetValue(i, 0x55AA0000ULL + i);
            ub1_64.SetValue(i, 0xAA550000ULL + i);
        }
        AscendC::SetFlag<AscendC::HardEvent::S_MTE3>(EVENT_ID0);
        AscendC::WaitFlag<AscendC::HardEvent::S_MTE3>(EVENT_ID0);
    }

    uint64_t myOff = 0ULL;
    uint64_t myBytes = 0ULL;
    if (mode == 5U) {
        // Split cores: even -> H2D on A, odd -> D2H on B
        const uint32_t evenNum = (blkNum + 1U) / 2U;
        const uint32_t oddNum = blkNum / 2U;
        if ((blkId & 1U) == 0U) {
            ComputeBlockSlice(totalBytes, tileBytes, blkId / 2U, evenNum, myOff, myBytes);
        } else if (oddNum > 0U) {
            ComputeBlockSlice(totalBytes, tileBytes, blkId / 2U, oddNum, myOff, myBytes);
        }
    } else {
        ComputeBlockSlice(totalBytes, tileBytes, blkId, blkNum, myOff, myBytes);
    }

    const uint64_t numSlides = (poolBytes >= totalBytes && totalBytes > 0ULL) ? (poolBytes / totalBytes) : 1ULL;

    AscendC::PipeBarrier<PIPE_ALL>();
    const uint64_t tStart = AscendC::GetSystemCycle();

    for (uint32_t lp = 0; lp < loops; ++lp) {
        const uint64_t slideOff = (numSlides > 1ULL) ? ((static_cast<uint64_t>(lp) % numSlides) * totalBytes) : 0ULL;
        const uint64_t off = slideOff + myOff;

        if (mode == 1U) {
            // H2D_MTE2_ONLY
            RunMte2Only(reinterpret_cast<__gm__ uint8_t*>(hostA) + off, myBytes, tileBytes, ub0, ub1);
        } else if (mode == 2U) {
            // H2D_E2E
            RunE2ECopy(reinterpret_cast<__gm__ uint8_t*>(hbmA) + off,
                       reinterpret_cast<__gm__ uint8_t*>(hostA) + off,
                       myBytes, tileBytes, ub0, ub1, singleBuf);
        } else if (mode == 3U) {
            // D2H_MTE3_ONLY
            RunMte3Only(reinterpret_cast<__gm__ uint8_t*>(hostA) + off, myBytes, tileBytes, ub0, ub1);
        } else if (mode == 4U) {
            // D2H_E2E
            RunE2ECopy(reinterpret_cast<__gm__ uint8_t*>(hostA) + off,
                       reinterpret_cast<__gm__ uint8_t*>(hbmA) + off,
                       myBytes, tileBytes, ub0, ub1, singleBuf);
        } else if (mode == 5U) {
            // BIDIR_SPLIT
            if ((blkId & 1U) == 0U) {
                RunE2ECopy(reinterpret_cast<__gm__ uint8_t*>(hbmA) + off,
                           reinterpret_cast<__gm__ uint8_t*>(hostA) + off,
                           myBytes, tileBytes, ub0, ub1, singleBuf);
            } else {
                RunE2ECopy(reinterpret_cast<__gm__ uint8_t*>(hostB) + off,
                           reinterpret_cast<__gm__ uint8_t*>(hbmB) + off,
                           myBytes, tileBytes, ub0, ub1, singleBuf);
            }
        } else if (mode == 6U) {
            // BIDIR_SAME_E2E: each core interleaves H2D(HostA->HbmA) & D2H(HbmB->HostB) per tile
            auto ub2 = tBuf.GetWithOffset<uint8_t>(tileBytes, tileBytes * 2U);
            auto ub3 = tBuf.GetWithOffset<uint8_t>(tileBytes, tileBytes * 3U);
            const uint64_t numTiles = myBytes / tileBytes;
            if (numTiles > 0ULL) {
                AscendC::GlobalTensor<uint8_t> gmHostA, gmHbmA, gmHostB, gmHbmB;
                gmHostA.SetGlobalBuffer(reinterpret_cast<__gm__ uint8_t*>(hostA) + off, myBytes);
                gmHbmA.SetGlobalBuffer(reinterpret_cast<__gm__ uint8_t*>(hbmA) + off, myBytes);
                gmHostB.SetGlobalBuffer(reinterpret_cast<__gm__ uint8_t*>(hostB) + off, myBytes);
                gmHbmB.SetGlobalBuffer(reinterpret_cast<__gm__ uint8_t*>(hbmB) + off, myBytes);
                AscendC::SetFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID0);
                AscendC::SetFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID1);
                AscendC::SetFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID2);
                AscendC::SetFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID3);
                for (uint64_t t = 0; t < numTiles; ++t) {
                    const uint64_t toff = t * tileBytes;
                    if ((t & 1ULL) == 0ULL) {
                        AscendC::WaitFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID0);
                        AscendC::DataCopy(ub0, gmHostA[toff], tileBytes);
                        AscendC::SetFlag<AscendC::HardEvent::MTE2_MTE3>(EVENT_ID0);
                        AscendC::WaitFlag<AscendC::HardEvent::MTE2_MTE3>(EVENT_ID0);
                        AscendC::DataCopy(gmHbmA[toff], ub0, tileBytes);
                        AscendC::SetFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID0);

                        AscendC::WaitFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID2);
                        AscendC::DataCopy(ub2, gmHbmB[toff], tileBytes);
                        AscendC::SetFlag<AscendC::HardEvent::MTE2_MTE3>(EVENT_ID2);
                        AscendC::WaitFlag<AscendC::HardEvent::MTE2_MTE3>(EVENT_ID2);
                        AscendC::DataCopy(gmHostB[toff], ub2, tileBytes);
                        AscendC::SetFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID2);
                    } else {
                        AscendC::WaitFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID1);
                        AscendC::DataCopy(ub1, gmHostA[toff], tileBytes);
                        AscendC::SetFlag<AscendC::HardEvent::MTE2_MTE3>(EVENT_ID1);
                        AscendC::WaitFlag<AscendC::HardEvent::MTE2_MTE3>(EVENT_ID1);
                        AscendC::DataCopy(gmHbmA[toff], ub1, tileBytes);
                        AscendC::SetFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID1);

                        AscendC::WaitFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID3);
                        AscendC::DataCopy(ub3, gmHbmB[toff], tileBytes);
                        AscendC::SetFlag<AscendC::HardEvent::MTE2_MTE3>(EVENT_ID3);
                        AscendC::WaitFlag<AscendC::HardEvent::MTE2_MTE3>(EVENT_ID3);
                        AscendC::DataCopy(gmHostB[toff], ub3, tileBytes);
                        AscendC::SetFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID3);
                    }
                }
                AscendC::WaitFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID0);
                AscendC::WaitFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID1);
                AscendC::WaitFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID2);
                AscendC::WaitFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID3);
            }
        } else if (mode == 7U) {
            // BIDIR_SAME_RAW: simultaneous MTE2 (HostA->ub0) + MTE3 (ub1->HostB) on same core
            const uint64_t numTiles = myBytes / tileBytes;
            if (numTiles > 0ULL) {
                AscendC::GlobalTensor<uint8_t> gmHostA, gmHostB;
                gmHostA.SetGlobalBuffer(reinterpret_cast<__gm__ uint8_t*>(hostA) + off, myBytes);
                gmHostB.SetGlobalBuffer(reinterpret_cast<__gm__ uint8_t*>(hostB) + off, myBytes);
                for (uint64_t t = 0; t < numTiles; ++t) {
                    const uint64_t toff = t * tileBytes;
                    AscendC::DataCopy(ub0, gmHostA[toff], tileBytes);
                    AscendC::DataCopy(gmHostB[toff], ub1, tileBytes);
                }
            }
        }
    }

    AscendC::PipeBarrier<PIPE_ALL>();
    const uint64_t tEnd = AscendC::GetSystemCycle();

    // Write back timing & anti-DCE via MTE3 with 128-byte (16 uint64_t) per-block stride (zero false sharing!)
    auto ub0_64 = ub0.ReinterpretCast<uint64_t>();
    auto ub1_64 = ub1.ReinterpretCast<uint64_t>();
    uint64_t sinkVal = ((mode == 1U || mode == 7U) ? (ub0_64.GetValue(0) ^ ub1_64.GetValue(0)) : 0ULL);
    ub0_64.SetValue(0, tStart);
    ub0_64.SetValue(1, tEnd);
    ub0_64.SetValue(2, sinkVal);
    ub0_64.SetValue(3, myBytes);
    AscendC::SetFlag<AscendC::HardEvent::S_MTE3>(EVENT_ID0);
    AscendC::WaitFlag<AscendC::HardEvent::S_MTE3>(EVENT_ID0);
    AscendC::GlobalTensor<uint64_t> tGm;
    tGm.SetGlobalBuffer(reinterpret_cast<__gm__ uint64_t*>(timingAddr) + static_cast<uint64_t>(blkId) * 16ULL, 4);
    AscendC::DataCopy(tGm, ub0_64, 4U);
    AscendC::PipeBarrier<PIPE_ALL>();
}

extern "C" __global__ __aicore__ void a5_mte_lat_kernel(
    uint64_t hostPool, uint64_t timingAddr,
    uint64_t poolBytes, uint32_t sizeBytes,
    uint32_t strideBytes, uint32_t iters,
    uint32_t mode, uint32_t doDcci)
{
    if constexpr (g_coreType != AscendC::AIV) {
        return;
    }
    if (AscendC::GetBlockIdx() != 0U) {
        return;
    }
    if (sizeBytes < 32U || sizeBytes > 65536U || (sizeBytes & 31U) != 0U) {
        return;
    }

    AscendC::TPipe pipe;
    AscendC::TBuf<AscendC::QuePosition::VECCALC> tBuf;
    pipe.InitBuffer(tBuf, 65536U);
    auto ub = tBuf.Get<uint8_t>(65536U);
    auto ub64 = ub.ReinterpretCast<uint64_t>();

    const uint64_t maxSlots = (strideBytes > 0U && poolBytes >= strideBytes) ? (poolBytes / strideBytes) : 1ULL;
    auto* basePtr = reinterpret_cast<__gm__ uint8_t*>(hostPool);
    AscendC::GlobalTensor<uint8_t> gm8;
    gm8.SetGlobalBuffer(basePtr, poolBytes);

    // Pre-init UB for D2H modes
    for (uint32_t k = 0; k < sizeBytes / 8U; ++k) {
        ub64.SetValue(k, 0xCAFEBABE00000000ULL + k);
    }
    AscendC::SetFlag<AscendC::HardEvent::S_MTE3>(EVENT_ID0);
    AscendC::WaitFlag<AscendC::HardEvent::S_MTE3>(EVENT_ID0);
    AscendC::PipeBarrier<PIPE_ALL>();

    uint64_t acc = 0ULL;
    const uint64_t tStart = AscendC::GetSystemCycle();

    if (mode == 0U || mode == 1U) {
        // H2D: 0 = Cold (stride + optional DCCI), 1 = Warm (off=0)
        for (uint32_t i = 0; i < iters; ++i) {
            // Data-dependent zero term prevents speculative pipelining across iterations
            const uint64_t dep = (acc ^ acc);
            const uint64_t off = (mode == 0U) ? (((static_cast<uint64_t>(i) % maxSlots) * strideBytes) + dep) : dep;
            if (mode == 0U && doDcci != 0U) {
                DcciFlushLine(reinterpret_cast<__gm__ uint64_t*>(basePtr + off));
            }
            AscendC::DataCopy(ub, gm8[off], sizeBytes);
            AscendC::SetFlag<AscendC::HardEvent::MTE2_S>(EVENT_ID0);
            AscendC::WaitFlag<AscendC::HardEvent::MTE2_S>(EVENT_ID0);
            acc ^= ub64.GetValue(0);
        }
    } else {
        // D2H: 2 = Cold (stride), 3 = Warm (off=0)
        for (uint32_t i = 0; i < iters; ++i) {
            const uint64_t dep = (acc ^ acc);
            const uint64_t off = (mode == 2U) ? (((static_cast<uint64_t>(i) % maxSlots) * strideBytes) + dep) : dep;
            ub64.SetValue(0, acc + i);
            AscendC::SetFlag<AscendC::HardEvent::S_MTE3>(EVENT_ID0);
            AscendC::WaitFlag<AscendC::HardEvent::S_MTE3>(EVENT_ID0);
            AscendC::DataCopy(gm8[off], ub, sizeBytes);
            AscendC::SetFlag<AscendC::HardEvent::MTE3_S>(EVENT_ID0);
            AscendC::WaitFlag<AscendC::HardEvent::MTE3_S>(EVENT_ID0);
            acc ^= static_cast<uint64_t>(i) + 1ULL;
        }
    }

    AscendC::PipeBarrier<PIPE_ALL>();
    const uint64_t tEnd = AscendC::GetSystemCycle();

    ub64.SetValue(0, tStart);
    ub64.SetValue(1, tEnd);
    ub64.SetValue(2, acc);
    ub64.SetValue(3, iters);
    AscendC::SetFlag<AscendC::HardEvent::S_MTE3>(EVENT_ID0);
    AscendC::WaitFlag<AscendC::HardEvent::S_MTE3>(EVENT_ID0);
    AscendC::GlobalTensor<uint64_t> tGm;
    tGm.SetGlobalBuffer(reinterpret_cast<__gm__ uint64_t*>(timingAddr), 4);
    AscendC::DataCopy(tGm, ub64, 4U);
    AscendC::PipeBarrier<PIPE_ALL>();
}

extern "C" __global__ __aicore__ void a5_mte_gather_scatter_kernel(
    uint64_t hostPool, uint64_t hbmContig, uint64_t indicesAddr,
    uint64_t timingAddr,
    uint64_t numRows, uint32_t rowBytes, uint32_t loops, uint32_t dir)
{
    if constexpr (g_coreType != AscendC::AIV) {
        return;
    }
    const uint32_t blkId = AscendC::GetBlockIdx();
    const uint32_t blkNum = AscendC::GetBlockNum();

    const uint64_t baseR = numRows / blkNum;
    const uint64_t remR = numRows % blkNum;
    const uint64_t myR = baseR + (blkId < remR ? 1ULL : 0ULL);
    const uint64_t startR = blkId * baseR + (blkId < remR ? blkId : remR);

    // Chunk size <= 64 KiB so double buffer <= 128 KiB (supports rowBytes up to 128 KiB+)
    const uint32_t chunkBytes = (rowBytes <= 65536U) ? rowBytes : 65536U;

    AscendC::TPipe pipe;
    AscendC::TBuf<AscendC::QuePosition::VECCALC> tBuf;
    pipe.InitBuffer(tBuf, chunkBytes * 2U);
    auto ub0 = tBuf.GetWithOffset<uint8_t>(chunkBytes, 0U);
    auto ub1 = tBuf.GetWithOffset<uint8_t>(chunkBytes, chunkBytes);

    auto* poolPtr = reinterpret_cast<__gm__ uint8_t*>(hostPool);
    auto* contigPtr = reinterpret_cast<__gm__ uint8_t*>(hbmContig);
    auto* idxPtr = reinterpret_cast<__gm__ uint32_t*>(indicesAddr);

    AscendC::PipeBarrier<PIPE_ALL>();
    const uint64_t tStart = AscendC::GetSystemCycle();

    if (myR > 0ULL) {
        AscendC::SetFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID0);
        AscendC::SetFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID1);
        uint64_t step = 0ULL;
        for (uint32_t lp = 0; lp < loops; ++lp) {
            for (uint64_t r = 0; r < myR; ++r) {
                const uint64_t rowId = startR + r;
                const uint64_t poolRow = static_cast<uint64_t>(idxPtr[rowId]);
                const uint64_t poolOff = poolRow * rowBytes;
                const uint64_t contigOff = rowId * rowBytes;

                for (uint32_t sub = 0; sub < rowBytes; sub += chunkBytes) {
                    const uint32_t sz = (rowBytes - sub < chunkBytes) ? (rowBytes - sub) : chunkBytes;
                    AscendC::GlobalTensor<uint8_t> gPool, gContig;
                    gPool.SetGlobalBuffer(poolPtr + poolOff + sub, sz);
                    gContig.SetGlobalBuffer(contigPtr + contigOff + sub, sz);

                    const bool s0 = ((step & 1ULL) == 0ULL);
                    ++step;
                    if (s0) {
                        AscendC::WaitFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID0);
                        if (dir == 0U) {
                            AscendC::DataCopy(ub0, gPool, sz);
                            AscendC::SetFlag<AscendC::HardEvent::MTE2_MTE3>(EVENT_ID0);
                            AscendC::WaitFlag<AscendC::HardEvent::MTE2_MTE3>(EVENT_ID0);
                            AscendC::DataCopy(gContig, ub0, sz);
                        } else {
                            AscendC::DataCopy(ub0, gContig, sz);
                            AscendC::SetFlag<AscendC::HardEvent::MTE2_MTE3>(EVENT_ID0);
                            AscendC::WaitFlag<AscendC::HardEvent::MTE2_MTE3>(EVENT_ID0);
                            AscendC::DataCopy(gPool, ub0, sz);
                        }
                        AscendC::SetFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID0);
                    } else {
                        AscendC::WaitFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID1);
                        if (dir == 0U) {
                            AscendC::DataCopy(ub1, gPool, sz);
                            AscendC::SetFlag<AscendC::HardEvent::MTE2_MTE3>(EVENT_ID1);
                            AscendC::WaitFlag<AscendC::HardEvent::MTE2_MTE3>(EVENT_ID1);
                            AscendC::DataCopy(gContig, ub1, sz);
                        } else {
                            AscendC::DataCopy(ub1, gContig, sz);
                            AscendC::SetFlag<AscendC::HardEvent::MTE2_MTE3>(EVENT_ID1);
                            AscendC::WaitFlag<AscendC::HardEvent::MTE2_MTE3>(EVENT_ID1);
                            AscendC::DataCopy(gPool, ub1, sz);
                        }
                        AscendC::SetFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID1);
                    }
                }
            }
        }
        AscendC::WaitFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID0);
        AscendC::WaitFlag<AscendC::HardEvent::MTE3_MTE2>(EVENT_ID1);
    }

    AscendC::PipeBarrier<PIPE_ALL>();
    const uint64_t tEnd = AscendC::GetSystemCycle();

    auto ub0_64 = ub0.ReinterpretCast<uint64_t>();
    ub0_64.SetValue(0, tStart);
    ub0_64.SetValue(1, tEnd);
    ub0_64.SetValue(2, myR);
    ub0_64.SetValue(3, static_cast<uint64_t>(rowBytes));
    AscendC::SetFlag<AscendC::HardEvent::S_MTE3>(EVENT_ID0);
    AscendC::WaitFlag<AscendC::HardEvent::S_MTE3>(EVENT_ID0);
    AscendC::GlobalTensor<uint64_t> tGm;
    tGm.SetGlobalBuffer(reinterpret_cast<__gm__ uint64_t*>(timingAddr) + static_cast<uint64_t>(blkId) * 16ULL, 4);
    AscendC::DataCopy(tGm, ub0_64, 4U);
    AscendC::PipeBarrier<PIPE_ALL>();
}

extern "C" {

void launch_a5_verify_fill_u64(
    uint32_t blockDim, void* stream,
    uint64_t bufAddr, uint64_t outBuf,
    uint64_t numBytes, uint64_t roundId, uint64_t devId, uint32_t op)
{
    a5_verify_fill_kernel<<<blockDim, nullptr, stream>>>(
        bufAddr, outBuf, numBytes, roundId, devId, op);
}

void launch_a5_mte_bw_u64(
    uint32_t blockDim, void* stream,
    uint64_t hostA, uint64_t hbmA,
    uint64_t hostB, uint64_t hbmB,
    uint64_t timingAddr, uint64_t sinkAddr,
    uint64_t totalBytes, uint64_t poolBytes,
    uint32_t tileBytes, uint32_t loops,
    uint32_t mode, uint32_t flags)
{
    a5_mte_bw_kernel<<<blockDim, nullptr, stream>>>(
        hostA, hbmA, hostB, hbmB, timingAddr, sinkAddr,
        totalBytes, poolBytes, tileBytes, loops, mode, flags);
}

void launch_a5_mte_lat_u64(
    void* stream,
    uint64_t hostPool, uint64_t timingAddr,
    uint64_t poolBytes, uint32_t sizeBytes,
    uint32_t strideBytes, uint32_t iters,
    uint32_t mode, uint32_t doDcci)
{
    a5_mte_lat_kernel<<<1, nullptr, stream>>>(
        hostPool, timingAddr, poolBytes, sizeBytes, strideBytes, iters, mode, doDcci);
}

void launch_a5_mte_gather_scatter_u64(
    uint32_t blockDim, void* stream,
    uint64_t hostPool, uint64_t hbmContig, uint64_t indicesAddr,
    uint64_t timingAddr,
    uint64_t numRows, uint32_t rowBytes, uint32_t loops, uint32_t dir)
{
    a5_mte_gather_scatter_kernel<<<blockDim, nullptr, stream>>>(
        hostPool, hbmContig, indicesAddr, timingAddr, numRows, rowBytes, loops, dir);
}

} // extern "C"
