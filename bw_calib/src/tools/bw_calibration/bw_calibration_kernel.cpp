/*
 * Copyright (c) 2026 TileXR Project.
 *
 * 功能：实现 Ascend A5（dav-3510）离线带宽标定 MIX 内核，覆盖 AIC/AIV、读/写、HBM/L2/P2P、
 *       单核/1C+1V/1C+2V/全片并发以及连续/Stride/ND2NZ 搬运模式。
 * 调用关系：由 bw_calibration.cpp 通过 aclrtBinaryLoadFromFile / aclrtLaunchKernelWithHostArgs 启动；
 *           调用 TileXR::BwLimiter 与 TileXR::DataCopy 等头文件接口。
 * 资源与生命周期：仅使用核内栈上 BwLimiter 与本地片上缓冲（UB / L1 / L0C），GM 缓冲与采样区由 Host 持有。
 */

#include "kernel_operator.h"
#include <tilexr/comm/device/bw_limiter.h>

#include "calib_abi.h"

namespace {

using namespace TileXR;
using namespace TileXRBwCalib;

__aicore__ inline uint32_t LoadFlagUncached(__gm__ uint32_t* ptr)
{
    AscendC::GlobalTensor<uint32_t> gFlag;
    gFlag.SetGlobalBuffer(ptr, 32U);
    AscendC::DataCacheCleanAndInvalid<uint32_t, AscendC::CacheLine::SINGLE_CACHE_LINE,
                                      AscendC::DcciDst::CACHELINE_OUT>(gFlag);
    AscendC::PipeBarrier<PIPE_ALL>();
    return *reinterpret_cast<volatile __gm__ uint32_t*>(ptr);
}

__aicore__ inline void StoreFlagUncached(__gm__ uint32_t* ptr, uint32_t value)
{
    *reinterpret_cast<volatile __gm__ uint32_t*>(ptr) = value;
    AscendC::PipeBarrier<PIPE_ALL>();
    AscendC::GlobalTensor<uint32_t> gFlag;
    gFlag.SetGlobalBuffer(ptr, 32U);
    AscendC::DataCacheCleanAndInvalid<uint32_t, AscendC::CacheLine::SINGLE_CACHE_LINE,
                                      AscendC::DcciDst::CACHELINE_OUT>(gFlag);
    AscendC::PipeBarrier<PIPE_ALL>();
}

__aicore__ inline void StoreStatUncached(
    __gm__ CalibCoreStat* slot, uint64_t tBegin, uint64_t tEnd, uint64_t bytes)
{
    auto* vSlot = reinterpret_cast<volatile __gm__ CalibCoreStat*>(slot);
    vSlot->tBegin = tBegin;
    vSlot->tEnd = tEnd;
    vSlot->bytes = bytes;
    vSlot->magic = CALIB_STAT_MAGIC;
    vSlot->valid = 1U;
    AscendC::PipeBarrier<PIPE_ALL>();
    AscendC::GlobalTensor<uint64_t> gSlot;
    gSlot.SetGlobalBuffer(reinterpret_cast<__gm__ uint64_t*>(slot), CALIB_STAT_WORDS);
    AscendC::DataCacheCleanAndInvalid<uint64_t, AscendC::CacheLine::SINGLE_CACHE_LINE,
                                      AscendC::DcciDst::CACHELINE_OUT>(gSlot);
    AscendC::PipeBarrier<PIPE_ALL>();
}

// 纯标准 Ascend C 跨 AIC/AIV 起跑屏障（每核独占 128B 缓存行，无原子指令依赖）
__aicore__ inline void SyncStartBarrier(
    const CalibKernelArgs& args, bool isAic, uint32_t coreId)
{
    // 单核模式无需跨核屏障
    if ((args.aicActive == 0U && args.aivMask == (1ULL << coreId)) ||
        (args.aivActive == 0U && args.aicMask == (1U << coreId))) {
        return;
    }
    auto* prof = reinterpret_cast<__gm__ CalibProfBlock*>(args.profAddr);
    if (isAic) {
        StoreFlagUncached(&prof->aicReady[coreId].flag, 1U);
    } else {
        StoreFlagUncached(&prof->aivReady[coreId].flag, 1U);
    }

    const bool isLeader =
        ((args.leaderIsAic != 0U) == isAic) && (args.leaderId == coreId);
    if (isLeader) {
        if (args.aicActive != 0U) {
            for (uint32_t c = 0U; c < args.aicCount && c < CALIB_MAX_AIC; ++c) {
                if (((args.aicMask >> c) & 1U) != 0U) {
                    while (LoadFlagUncached(&prof->aicReady[c].flag) == 0U) {
                    }
                }
            }
        }
        if (args.aivActive != 0U) {
            const uint32_t maxAiv = args.aicCount * 2U;
            for (uint32_t v = 0U; v < maxAiv && v < CALIB_MAX_AIV; ++v) {
                if (((args.aivMask >> v) & 1ULL) != 0ULL) {
                    while (LoadFlagUncached(&prof->aivReady[v].flag) == 0U) {
                    }
                }
            }
        }
        StoreFlagUncached(&prof->goSlot.flag, 1U);
    } else {
        while (LoadFlagUncached(&prof->goSlot.flag) == 0U) {
        }
    }
}

#if defined(__DAV_C310_CUBE__)
__aicore__ inline void RunAic(const CalibKernelArgs& args, uint32_t aicId)
{
    const bool isSubject = (args.subject == static_cast<uint8_t>(BwSubject::AIC));
    const bool isRead = (args.channel == static_cast<uint8_t>(BwChannel::READ));
    const bool isL2 = (args.medium == static_cast<uint8_t>(BwMedium::L2));
    const uint32_t ringBytes = (args.aicRingBytes >= CALIB_CALL_BYTES) ? args.aicRingBytes : CALIB_AIC_RING_BYTES;
    const uint32_t ringMask = isL2 ? 0U : ((ringBytes / CALIB_CALL_BYTES) - 1U);

    auto* basePtr = reinterpret_cast<__gm__ uint8_t*>(
        args.aicBufAddr + static_cast<uint64_t>(aicId) * ringBytes);

    AscendC::TPipe pipe;
    BwLimiter lim;
    lim.Init(args.aicCfg);

    auto* prof = reinterpret_cast<__gm__ CalibProfBlock*>(args.profAddr);

    if (isRead) {
        AscendC::TBuf<AscendC::TPosition::A1> l1Buf;
        pipe.InitBuffer(l1Buf, CALIB_CALL_BYTES * 2U);
        AscendC::LocalTensor<uint8_t> l10 = l1Buf.GetWithOffset<uint8_t>(CALIB_CALL_BYTES, 0U);
        AscendC::LocalTensor<uint8_t> l11 =
            l1Buf.GetWithOffset<uint8_t>(CALIB_CALL_BYTES, CALIB_CALL_BYTES);
        AscendC::LocalTensor<uint16_t> l10H =
            l1Buf.GetWithOffset<uint16_t>(CALIB_CALL_BYTES / 2U, 0U);
        AscendC::LocalTensor<uint16_t> l11H =
            l1Buf.GetWithOffset<uint16_t>(CALIB_CALL_BYTES / 2U, CALIB_CALL_BYTES);

        AscendC::GlobalTensor<uint8_t> gBuf;
        gBuf.SetGlobalBuffer(basePtr, ringBytes);
        AscendC::GlobalTensor<uint16_t> gBufH;
        gBufH.SetGlobalBuffer(reinterpret_cast<__gm__ uint16_t*>(basePtr), ringBytes / 2U);

        // L2 场景在起跑屏障前先预热驻留工作集
        if (isL2) {
            AscendC::DataCopy(l10, gBuf, CALIB_CALL_BYTES);
            AscendC::PipeBarrier<PIPE_ALL>();
        }

        SyncStartBarrier(args, true, aicId);
        const uint64_t t0 = static_cast<uint64_t>(AscendC::GetSystemCycle());
        lim.ResetClock();

        uint64_t doneBytes = 0ULL;
        uint32_t idx = 0U;
        while (true) {
            const uint64_t off = static_cast<uint64_t>(idx & ringMask) * CALIB_CALL_BYTES;
            const bool odd = ((idx & 1U) != 0U);
            if (args.pattern == static_cast<uint8_t>(BwAccessPattern::CONTIGUOUS)) {
                TileXR::DataCopy(lim, odd ? l11 : l10, gBuf[off], CALIB_CALL_BYTES);
                doneBytes += CALIB_CALL_BYTES;
            } else if (args.pattern == static_cast<uint8_t>(BwAccessPattern::STRIDED)) {
                AscendC::DataCopyParams params(32U, 32U, 32U, 0U);
                TileXR::DataCopy(lim, odd ? l11 : l10, gBuf[off], params);
                doneBytes += 32768ULL;
            } else {
                // ND2NZ：128 行 x 256 half（64 KiB），按 16 行 x (sliceBytes/32) 列切片以兼容 512B 粒度扫描
                const uint32_t slice = lim.IsBypass() ? CALIB_CALL_BYTES : lim.SliceBytes();
                const AscendC::LocalTensor<uint16_t>& dstH = odd ? l11H : l10H;
                const uint64_t offH = off / 2ULL;
                if (lim.IsBypass() || slice >= CALIB_CALL_BYTES) {
                    AscendC::Nd2NzParams ndp(1U, 128U, 256U, 0ULL, 256ULL, 128U, 1U, 0U);
                    AscendC::DataCopy(dstH, gBufH[offH], ndp);
                } else if (slice < 8192U) {
                    // 小切片（512B ~ 4096B）：每次搬 16 行 x curD 列（curD = slice / 32 half）
                    const uint32_t curD = (slice / 32U >= 16U) ? ((slice / 32U) & ~15U) : 16U;
                    const uint32_t stepBytes = 16U * curD * 2U;
                    for (uint32_t r = 0U; r < 128U; r += 16U) {
                        for (uint32_t d = 0U; d < 256U; d += curD) {
                            const uint32_t cols = (d + curD <= 256U) ? curD : (256U - d);
                            lim.Acquire((cols == curD) ? stepBytes : (16U * cols * 2U));
                            AscendC::Nd2NzParams ndp(1U, 16U, cols, 0ULL, 256ULL, 16U, 1U, 0U);
                            AscendC::DataCopy(dstH[r * 256U + d * 16U],
                                              gBufH[offH + static_cast<uint64_t>(r) * 256ULL + d],
                                              ndp);
                        }
                    }
                } else {
                    const uint32_t stripRows = ((slice / 512U) >= 16U) ? (((slice / 512U) / 16U) * 16U) : 16U;
                    for (uint32_t r = 0U; r < 128U; r += stripRows) {
                        const uint16_t curRows = static_cast<uint16_t>(
                            (r + stripRows <= 128U) ? stripRows : (128U - r));
                        lim.Acquire(static_cast<uint32_t>(curRows) * 512U);
                        AscendC::Nd2NzParams ndp(1U, curRows, 256U, 0ULL, 256ULL, curRows, 1U, 0U);
                        AscendC::DataCopy(dstH[r * 256U],
                                          gBufH[offH + static_cast<uint64_t>(r) * 256ULL],
                                          ndp);
                    }
                }
                doneBytes += CALIB_CALL_BYTES;
            }
            ++idx;
            if (args.targetNs > 0ULL) {
                if ((static_cast<uint64_t>(AscendC::GetSystemCycle()) - t0) >= args.targetNs) {
                    break;
                }
            } else if (isSubject) {
                if (doneBytes >= args.fixedBytes) {
                    break;
                }
            } else {
                if ((idx & 3U) == 0U && LoadFlagUncached(&prof->stopSlot.flag) != 0U) {
                    break;
                }
            }
        }
        AscendC::PipeBarrier<PIPE_ALL>();
        const uint64_t t1 = static_cast<uint64_t>(AscendC::GetSystemCycle());
        if (args.targetNs == 0ULL && isSubject) {
            StoreFlagUncached(&prof->stopSlot.flag, 1U);
        }
        StoreStatUncached(&prof->aic[aicId], t0, t1, doneBytes);
    } else {
        // AIC 写通道：L0C -> GM via Fixpipe（float，每片 nSize=16 或 64）
        AscendC::TBuf<AscendC::TPosition::CO1> l0cBuf;
        pipe.InitBuffer(l0cBuf, CALIB_CALL_BYTES);
        AscendC::LocalTensor<float> l0c = l0cBuf.GetWithOffset<float>(CALIB_CALL_BYTES / 4U, 0U);
        AscendC::GlobalTensor<float> gDst;
        gDst.SetGlobalBuffer(reinterpret_cast<__gm__ float*>(basePtr), ringBytes / 4U);

        if (isL2) {
            AscendC::FixpipeParamsC310<AscendC::CO2Layout::ROW_MAJOR> warmP(64U, 128U, 128U, 64U);
            AscendC::Fixpipe<float, float, AscendC::CFG_ROW_MAJOR>(gDst, l0c, warmP);
            AscendC::PipeBarrier<PIPE_ALL>();
        }

        SyncStartBarrier(args, true, aicId);
        const uint64_t t0 = static_cast<uint64_t>(AscendC::GetSystemCycle());
        lim.ResetClock();

        const bool isStrided = (args.pattern == static_cast<uint8_t>(BwAccessPattern::STRIDED));
        const uint32_t slice = lim.IsBypass() ? 32768U : lim.SliceBytes();
        const uint16_t nSize = (slice >= 4096U) ? 64U : 16U;
        const uint32_t rowBytes = static_cast<uint32_t>(nSize) * 4U;
        const uint16_t mSize = static_cast<uint16_t>(
            (slice / rowBytes > 0U) ? ((slice / rowBytes <= 128U) ? (slice / rowBytes) : 128U) : 1U);
        const uint32_t stepBytes = static_cast<uint32_t>(mSize) * rowBytes;
        const uint32_t dstStride = isStrided ? (static_cast<uint32_t>(nSize) * 2U) : static_cast<uint32_t>(nSize);
        const uint32_t stepsPerChunk = (32768U / stepBytes > 0U) ? (32768U / stepBytes) : 1U;

        uint64_t doneBytes = 0ULL;
        uint32_t idx = 0U;
        while (true) {
            const uint64_t chunkOffF = (static_cast<uint64_t>(idx & ringMask) * CALIB_CALL_BYTES) / 4ULL;
            for (uint32_t s = 0U; s < stepsPerChunk; ++s) {
                lim.Acquire(stepBytes);
                AscendC::FixpipeParamsC310<AscendC::CO2Layout::ROW_MAJOR> fp(nSize, mSize, mSize, dstStride);
                const uint64_t offF = chunkOffF + static_cast<uint64_t>(s) * (static_cast<uint64_t>(mSize) * dstStride);
                AscendC::Fixpipe<float, float, AscendC::CFG_ROW_MAJOR>(gDst[offF], l0c, fp);
                doneBytes += stepBytes;
            }
            ++idx;
            if (args.targetNs > 0ULL) {
                if ((static_cast<uint64_t>(AscendC::GetSystemCycle()) - t0) >= args.targetNs) {
                    break;
                }
            } else if (isSubject) {
                if (doneBytes >= args.fixedBytes) {
                    break;
                }
            } else {
                if ((idx & 3U) == 0U && LoadFlagUncached(&prof->stopSlot.flag) != 0U) {
                    break;
                }
            }
        }
        AscendC::PipeBarrier<PIPE_ALL>();
        const uint64_t t1 = static_cast<uint64_t>(AscendC::GetSystemCycle());
        if (args.targetNs == 0ULL && isSubject) {
            StoreFlagUncached(&prof->stopSlot.flag, 1U);
        }
        StoreStatUncached(&prof->aic[aicId], t0, t1, doneBytes);
    }
}
#endif // __DAV_C310_CUBE__

#if defined(__DAV_C310_VEC__)
__aicore__ inline void RunAiv(const CalibKernelArgs& args, uint32_t aivId)
{
    const bool isSubject = (args.subject == static_cast<uint8_t>(BwSubject::AIV));
    const bool isRead = (args.channel == static_cast<uint8_t>(BwChannel::READ));
    const bool isL2 = (args.medium == static_cast<uint8_t>(BwMedium::L2));
    const bool isP2P = (args.medium == static_cast<uint8_t>(BwMedium::P2P));
    const uint32_t ringBytes = (args.aivRingBytes >= CALIB_CALL_BYTES) ? args.aivRingBytes : CALIB_AIV_RING_BYTES;
    const uint32_t ringMask = isL2 ? 0U : ((ringBytes / CALIB_CALL_BYTES) - 1U);

    const uint64_t gmBase = (!isRead && isP2P && args.peerBufAddr != 0ULL)
        ? args.peerBufAddr
        : args.aivBufAddr;
    auto* basePtr = reinterpret_cast<__gm__ uint8_t*>(
        gmBase + static_cast<uint64_t>(aivId) * ringBytes);

    AscendC::TPipe pipe;
    AscendC::TBuf<AscendC::QuePosition::VECCALC> tBuf;
    pipe.InitBuffer(tBuf, CALIB_CALL_BYTES * 2U);
    AscendC::LocalTensor<uint8_t> ub0 = tBuf.GetWithOffset<uint8_t>(CALIB_CALL_BYTES, 0U);
    AscendC::LocalTensor<uint8_t> ub1 =
        tBuf.GetWithOffset<uint8_t>(CALIB_CALL_BYTES, CALIB_CALL_BYTES);

    AscendC::GlobalTensor<uint8_t> gBuf;
    gBuf.SetGlobalBuffer(basePtr, ringBytes);

    if (isL2) {
        if (isRead) {
            AscendC::DataCopy(ub0, gBuf, CALIB_CALL_BYTES);
        } else {
            AscendC::DataCopy(gBuf, ub0, CALIB_CALL_BYTES);
        }
        AscendC::PipeBarrier<PIPE_ALL>();
    }

    BwLimiter lim;
    lim.Init(args.aivCfg);
    auto* prof = reinterpret_cast<__gm__ CalibProfBlock*>(args.profAddr);

    SyncStartBarrier(args, false, aivId);
    const uint64_t t0 = static_cast<uint64_t>(AscendC::GetSystemCycle());
    lim.ResetClock();

    uint64_t doneBytes = 0ULL;
    uint32_t idx = 0U;
    while (true) {
        const uint64_t off = static_cast<uint64_t>(idx & ringMask) * CALIB_CALL_BYTES;
        const AscendC::LocalTensor<uint8_t>& ub = ((idx & 1U) != 0U) ? ub1 : ub0;
        if (args.pattern == static_cast<uint8_t>(BwAccessPattern::STRIDED)) {
            if (isRead) {
                AscendC::DataCopyParams p(32U, 32U, 32U, 0U);
                TileXR::DataCopy(lim, ub, gBuf[off], p);
            } else {
                AscendC::DataCopyParams p(32U, 32U, 0U, 32U);
                TileXR::DataCopy(lim, gBuf[off], ub, p);
            }
            doneBytes += 32768ULL;
        } else {
            if (isRead) {
                TileXR::DataCopy(lim, ub, gBuf[off], CALIB_CALL_BYTES);
            } else {
                TileXR::DataCopy(lim, gBuf[off], ub, CALIB_CALL_BYTES);
            }
            doneBytes += CALIB_CALL_BYTES;
        }
        ++idx;
        if (args.targetNs > 0ULL) {
            if ((static_cast<uint64_t>(AscendC::GetSystemCycle()) - t0) >= args.targetNs) {
                break;
            }
        } else if (isSubject) {
            if (doneBytes >= args.fixedBytes) {
                break;
            }
        } else {
            if ((idx & 3U) == 0U && LoadFlagUncached(&prof->stopSlot.flag) != 0U) {
                break;
            }
        }
    }

    AscendC::PipeBarrier<PIPE_ALL>();
    const uint64_t t1 = static_cast<uint64_t>(AscendC::GetSystemCycle());
    if (args.targetNs == 0ULL && isSubject) {
        StoreFlagUncached(&prof->stopSlot.flag, 1U);
    }
    StoreStatUncached(&prof->aiv[aivId], t0, t1, doneBytes);
}
#endif // __DAV_C310_VEC__

} // namespace

extern "C" __global__ __aicore__ void tilexr_bw_calib_kernel(CalibKernelArgs args)
{
#if defined(__DAV_C310_CUBE__)
    const uint32_t aicId = static_cast<uint32_t>(AscendC::GetBlockIdx());
    if (args.aicActive != 0U && aicId < CALIB_MAX_AIC && ((args.aicMask >> aicId) & 1U) != 0U) {
        RunAic(args, aicId);
    }
#elif defined(__DAV_C310_VEC__)
    const uint32_t aivId = static_cast<uint32_t>(AscendC::GetBlockIdx());
    if (args.aivActive != 0U && aivId < CALIB_MAX_AIV && ((args.aivMask >> aivId) & 1ULL) != 0ULL) {
        RunAiv(args, aivId);
    }
#endif
}
