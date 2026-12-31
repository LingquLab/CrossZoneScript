/*
 * Copyright (c) 2026 TileXR Project.
 *
 * 功能：按 Host/AICore 编译环境统一导出 CCU 影子探针公共接口（事件编码、Device 侧 CcuShadowProfiler 与 Host 侧汇总解码/时钟拟合/带宽换算）。
 * 调用关系：Host 与 AICore 调用方统一包含本文件；AICore 编译时自动转发引入 ccu/device/profiling.h。
 * 资源与生命周期：纯值类型与无状态计算函数，不分配或持有设备内存与运行时句柄。
 */

#ifndef TILEXR_COMM_CCU_PROFILING_H
#define TILEXR_COMM_CCU_PROFILING_H

#include <cstddef>
#include <cstdint>

#include "tilexr/profiling/types.h"

#if !defined(__CCE__) || !defined(__CCE_IS_AICORE__)
#include <algorithm>
#include <array>
#include <cmath>
#include <iomanip>
#include <set>
#include <sstream>
#include <string>
#include <utility>
#include <vector>
#include "tilexr/profiling/host.h"
#endif

namespace TileXR { namespace CcuProfiling {

// 非零事件编号写入 TileXR::Profiling::DirectWriter：单路基础 19 条，启用多路（最多 8 路）时最多 35 条单调记录。
enum CcuProfileEvent : uint32_t {
    WindowBegin = 901U,
    FirstCommitBegin = 902U,
    FirstCommitEnd = 903U,
    TailDrainBegin = 904U,
    DoneLastNegativeBegin = 905U,
    DoneObservedEnd = 906U,
    WindowEnd = 907U,

    // 多物理方向（如 FullMesh / 同·跨亲和组 CLOS 6口 / CLOS 2口）独立完成时刻里程碑（最多 8 路，按实际到达时间有序写出）。
    Path0DoneObserved = 908U,
    Path1DoneObserved = 909U,
    Path2DoneObserved = 910U,
    Path3DoneObserved = 911U,
    Path4DoneObserved = 912U,
    Path5DoneObserved = 913U,
    Path6DoneObserved = 914U,
    Path7DoneObserved = 915U,

    // 以 WindowEnd 为起点的单调累加链，用于在既有 records.v1 格式中无损传输寄存器累加值。
    PartitionAnchor = 920U,
    PartitionAfterXnPublish = 921U,
    PartitionAfterCommit = 922U,
    PartitionAfterResidualCreditWait = 923U,
    PartitionAfterTailDrain = 924U,

    PollAfterReadTotal = 925U,
    PollAfterMaxSingleRead = 926U,
    PollAfterMaxGap = 927U,

    CounterAfterXnWrites = 928U,
    CounterAfterCommits = 929U,
    CounterAfterCreditWaits = 930U,
    CounterAfterPollReads = 931U,

    // 多帧流水中各物理方向在每次信用同步点比最慢方向提前到达的累计空等周期（可选，当启用多路追踪时写出，最多 8 路）。
    Path0CreditSkewAfter = 932U,
    Path1CreditSkewAfter = 933U,
    Path2CreditSkewAfter = 934U,
    Path3CreditSkewAfter = 935U,
    Path4CreditSkewAfter = 936U,
    Path5CreditSkewAfter = 937U,
    Path6CreditSkewAfter = 938U,
    Path7CreditSkewAfter = 939U
};

constexpr uint32_t CCU_PROFILE_MAX_PATHS = 8U;
// 单路基础事件数（7 条时间轴里程碑 + 12 条累加锚点）；多路场景下每路额外增加 2 条事件，8 路满写最多 35 条。
constexpr uint32_t CCU_PROFILE_RECORD_COUNT = 19U;
constexpr uint32_t CCU_PROFILE_BASE_RECORD_COUNT = CCU_PROFILE_RECORD_COUNT;
constexpr uint32_t CCU_PROFILE_MAX_RECORD_COUNT =
    CCU_PROFILE_BASE_RECORD_COUNT + 2U * CCU_PROFILE_MAX_PATHS;
// 单路至 6 路（<= 31 条）保持 32 条兼容最小流容量；7..8 路（33..35 条）请通过 CcuProfileMinStreamRecords(pathCount) 申请 48 条。
constexpr uint32_t CCU_PROFILE_MIN_STREAM_RECORDS = 32U;

inline uint32_t CcuProfileRequiredRecords(uint32_t pathCount)
{
    const uint32_t clamped = (pathCount > CCU_PROFILE_MAX_PATHS) ? CCU_PROFILE_MAX_PATHS : pathCount;
    return CCU_PROFILE_BASE_RECORD_COUNT + 2U * clamped;
}

inline uint32_t CcuProfileMinStreamRecords(uint32_t pathCount)
{
    const uint32_t required = CcuProfileRequiredRecords(pathCount);
    const uint32_t minCap = (required > CCU_PROFILE_MIN_STREAM_RECORDS)
        ? required : CCU_PROFILE_MIN_STREAM_RECORDS;
    return ((minCap + 15U) / 16U) * 16U;
}

#if !defined(__CCE__) || !defined(__CCE_IS_AICORE__)

struct CcuLaneProfileSummary {
    uint64_t windowBeginCycle = 0U;
    uint64_t firstCommitBeginCycle = 0U;
    uint64_t firstCommitEndCycle = 0U;
    uint64_t tailDrainBeginCycle = 0U;
    uint64_t doneLastNegativeBeginCycle = 0U;
    uint64_t doneObservedEndCycle = 0U;
    uint64_t windowEndCycle = 0U;

    uint32_t trackedPathCount = 0U;
    std::array<uint64_t, CCU_PROFILE_MAX_PATHS> pathDoneCycles {};
    std::array<uint64_t, CCU_PROFILE_MAX_PATHS> pathCreditSkewCycles {};
    std::array<uint64_t, CCU_PROFILE_MAX_PATHS> pathTotalIdleWaitCycles {};
    std::array<uint64_t, CCU_PROFILE_MAX_PATHS> pathActiveSendCycles {};
    std::array<double, CCU_PROFILE_MAX_PATHS> pathDoneOffsetUs {};
    std::array<double, CCU_PROFILE_MAX_PATHS> pathActiveSendUs {};
    std::array<double, CCU_PROFILE_MAX_PATHS> pathIdleWaitUs {};

    uint64_t windowCycles = 0U;
    uint64_t xnPublishCycles = 0U;
    uint64_t commitCycles = 0U;
    uint64_t residualCreditWaitCycles = 0U;
    uint64_t tailDrainCycles = 0U;
    uint64_t otherWorkCycles = 0U;
    uint64_t doneObservationWindowCycles = 0U;

    uint64_t pollReadTotalCycles = 0U;
    uint64_t maxPollReadCycles = 0U;
    uint64_t maxPollGapCycles = 0U;

    uint64_t xnWriteCount = 0U;
    uint64_t commitCount = 0U;
    uint64_t creditWaitCount = 0U;
    uint64_t pollReadCount = 0U;

    double windowUs = 0.0;
    double xnPublishUs = 0.0;
    double commitUs = 0.0;
    double residualCreditWaitUs = 0.0;
    double tailDrainUs = 0.0;
    double otherWorkUs = 0.0;
    double doneObservationWindowUs = 0.0;
    double pollReadTotalUs = 0.0;
    double maxPollReadUs = 0.0;
    double maxPollGapUs = 0.0;
};

struct CcuAllToAllBandwidthMetrics {
    double windowSeconds = 0.0;
    double windowMs = 0.0;
    double perPeerGBps = 0.0;
    double txBusGBps = 0.0;
    double algorithmGBps = 0.0;
};

struct CcuTransferRateMetrics {
    double windowSeconds = 0.0;
    double windowMs = 0.0;
    double txGBps = 0.0;
    double txMpps = 0.0;
    double avgPacketBytes = 0.0;
};

// 通用传输速率换算：支持非均匀拓扑（如 8p 15 口、MoE 动态路由），同时给出十进制 GB/s 与包率 Mpps。
inline TileXR::Profiling::Status ComputeCcuTransferRates(
    uint64_t totalTxBytes,
    uint64_t totalPackets,
    double windowSeconds,
    CcuTransferRateMetrics* out)
{
    using TileXR::Profiling::Status;
    using TileXR::Profiling::StatusCode;
    if (out == nullptr || totalTxBytes == 0U || totalPackets == 0U || !(windowSeconds > 0.0)) {
        return Status(StatusCode::InvalidArgument,
                      "invalid CCU transfer rate parameters: totalTxBytes, totalPackets or windowSeconds");
    }
    CcuTransferRateMetrics m;
    m.windowSeconds = windowSeconds;
    m.windowMs = windowSeconds * 1.0e3;
    m.txGBps = static_cast<double>(totalTxBytes) / (windowSeconds * 1.0e9);
    m.txMpps = static_cast<double>(totalPackets) / (windowSeconds * 1.0e6);
    m.avgPacketBytes = static_cast<double>(totalTxBytes) / static_cast<double>(totalPackets);
    *out = m;
    return Status();
}

inline TileXR::Profiling::Status ComputeCcuAllToAllBandwidths(
    uint64_t bytesPerPeer,
    uint32_t rankCount,
    double windowSeconds,
    CcuAllToAllBandwidthMetrics* out)
{
    using TileXR::Profiling::Status;
    using TileXR::Profiling::StatusCode;
    if (out == nullptr || bytesPerPeer == 0U || rankCount < 2U || !(windowSeconds > 0.0)) {
        return Status(StatusCode::InvalidArgument,
                      "invalid CCU bandwidth parameters: bytesPerPeer, rankCount or windowSeconds");
    }
    const double peerBytes = static_cast<double>(bytesPerPeer);
    const double denom = windowSeconds * 1.0e9;
    CcuAllToAllBandwidthMetrics m;
    m.windowSeconds = windowSeconds;
    m.windowMs = windowSeconds * 1.0e3;
    m.perPeerGBps = peerBytes / denom;
    m.txBusGBps = (static_cast<double>(rankCount - 1U) * peerBytes) / denom;
    m.algorithmGBps = (static_cast<double>(rankCount) * peerBytes) / denom;
    *out = m;
    return Status();
}

// 使用三对短区间与长区间实测采样做差分线性斜率拟合，消除固定 Kernel 启动与流同步开销。
inline TileXR::Profiling::Status FitTwoDurationCounterHz(
    const uint64_t shortCycles[3],
    const double shortHostSeconds[3],
    const uint64_t longCycles[3],
    const double longHostSeconds[3],
    double* medianHz,
    double maxSpreadRatio = 1.02)
{
    using TileXR::Profiling::Status;
    using TileXR::Profiling::StatusCode;
    if (shortCycles == nullptr || shortHostSeconds == nullptr ||
        longCycles == nullptr || longHostSeconds == nullptr ||
        medianHz == nullptr || !(maxSpreadRatio >= 1.0)) {
        return Status(StatusCode::InvalidArgument, "missing counter calibration input");
    }
    std::array<double, 3> slopes {{0.0, 0.0, 0.0}};
    for (size_t i = 0U; i < 3U; ++i) {
        if (longCycles[i] <= shortCycles[i] || !(longHostSeconds[i] > shortHostSeconds[i]) ||
            !(shortHostSeconds[i] > 0.0)) {
            return Status(StatusCode::InvalidArgument,
                          "non-monotonic counter calibration duration pair");
        }
        slopes[i] = static_cast<double>(longCycles[i] - shortCycles[i]) /
            (longHostSeconds[i] - shortHostSeconds[i]);
        if (!(slopes[i] > 0.0)) {
            return Status(StatusCode::InvalidArgument, "non-positive calibrated counter slope");
        }
    }
    std::sort(slopes.begin(), slopes.end());
    if (slopes[2] / slopes[0] > maxSpreadRatio) {
        return Status(StatusCode::InvalidState,
                      "counter calibration spread exceeds stability threshold");
    }
    *medianHz = slopes[1];
    return Status();
}

inline TileXR::Profiling::Status DecodeCcuLaneSummary(
    const TileXR::Profiling::SnapshotStream& stream,
    double counterHz,
    CcuLaneProfileSummary* out)
{
    using TileXR::Profiling::Status;
    using TileXR::Profiling::StatusCode;
    if (out == nullptr || !(counterHz > 0.0)) {
        return Status(StatusCode::InvalidArgument, "invalid output pointer or counter frequency");
    }
    if (!stream.complete || stream.completion != TileXR::Profiling::Completion::COMMITTED ||
        stream.dropped != 0U) {
        return Status(StatusCode::Snapshot, "CCU profiling lane is incomplete or dropped records");
    }

    auto findEvent = [&](uint32_t id, uint64_t* timestamp) -> bool {
        for (size_t i = 0U; i < stream.records.size(); ++i) {
            if (stream.records[i].eventId == id) {
                *timestamp = stream.records[i].timestamp;
                return true;
            }
        }
        return false;
    };

    CcuLaneProfileSummary s;
    uint64_t anchor = 0U;
    uint64_t afterXn = 0U;
    uint64_t afterCommit = 0U;
    uint64_t afterCredit = 0U;
    uint64_t afterDrain = 0U;
    uint64_t afterPollRead = 0U;
    uint64_t afterMaxRead = 0U;
    uint64_t afterMaxGap = 0U;
    uint64_t afterXnCount = 0U;
    uint64_t afterCommitCount = 0U;
    uint64_t afterCreditCount = 0U;
    uint64_t afterPollCount = 0U;

    const bool ok =
        findEvent(WindowBegin, &s.windowBeginCycle) &&
        findEvent(FirstCommitBegin, &s.firstCommitBeginCycle) &&
        findEvent(FirstCommitEnd, &s.firstCommitEndCycle) &&
        findEvent(TailDrainBegin, &s.tailDrainBeginCycle) &&
        findEvent(DoneLastNegativeBegin, &s.doneLastNegativeBeginCycle) &&
        findEvent(DoneObservedEnd, &s.doneObservedEndCycle) &&
        findEvent(WindowEnd, &s.windowEndCycle) &&
        findEvent(PartitionAnchor, &anchor) &&
        findEvent(PartitionAfterXnPublish, &afterXn) &&
        findEvent(PartitionAfterCommit, &afterCommit) &&
        findEvent(PartitionAfterResidualCreditWait, &afterCredit) &&
        findEvent(PartitionAfterTailDrain, &afterDrain) &&
        findEvent(PollAfterReadTotal, &afterPollRead) &&
        findEvent(PollAfterMaxSingleRead, &afterMaxRead) &&
        findEvent(PollAfterMaxGap, &afterMaxGap) &&
        findEvent(CounterAfterXnWrites, &afterXnCount) &&
        findEvent(CounterAfterCommits, &afterCommitCount) &&
        findEvent(CounterAfterCreditWaits, &afterCreditCount) &&
        findEvent(CounterAfterPollReads, &afterPollCount);
    if (!ok) {
        return Status(StatusCode::Snapshot, "missing required CCU profiling events in stream");
    }

    if (s.windowEndCycle < s.windowBeginCycle ||
        s.firstCommitEndCycle < s.firstCommitBeginCycle ||
        s.doneObservedEndCycle < s.doneLastNegativeBeginCycle ||
        s.doneObservedEndCycle > s.windowEndCycle ||
        anchor != s.windowEndCycle ||
        afterXn < anchor ||
        afterCommit < afterXn ||
        afterCredit < afterCommit ||
        afterDrain < afterCredit ||
        afterPollRead < afterDrain ||
        afterMaxRead < afterPollRead ||
        afterMaxGap < afterMaxRead ||
        afterXnCount < afterMaxGap ||
        afterCommitCount < afterXnCount ||
        afterCreditCount < afterCommitCount ||
        afterPollCount < afterCreditCount) {
        return Status(StatusCode::Snapshot, "CCU profiling timestamps violate monotonic order");
    }

    s.windowCycles = s.windowEndCycle - s.windowBeginCycle;
    s.xnPublishCycles = afterXn - anchor;
    s.commitCycles = afterCommit - afterXn;
    s.residualCreditWaitCycles = afterCredit - afterCommit;
    s.tailDrainCycles = afterDrain - afterCredit;
    const uint64_t accounted =
        s.xnPublishCycles + s.commitCycles + s.residualCreditWaitCycles + s.tailDrainCycles;
    if (accounted > s.windowCycles) {
        return Status(StatusCode::Snapshot,
                      "disjoint CCU profiling sections exceed total window envelope");
    }
    s.otherWorkCycles = s.windowCycles - accounted;
    s.doneObservationWindowCycles = s.doneObservedEndCycle - s.doneLastNegativeBeginCycle;

    s.pollReadTotalCycles = afterPollRead - afterDrain;
    s.maxPollReadCycles = afterMaxRead - afterPollRead;
    s.maxPollGapCycles = afterMaxGap - afterMaxRead;
    if (s.maxPollReadCycles > s.pollReadTotalCycles) {
        return Status(StatusCode::Snapshot, "maximum single poll read exceeds total poll read time");
    }

    s.xnWriteCount = afterXnCount - afterMaxGap;
    s.commitCount = afterCommitCount - afterXnCount;
    s.creditWaitCount = afterCreditCount - afterCommitCount;
    s.pollReadCount = afterPollCount - afterCreditCount;

    const double toUs = 1.0e6 / counterHz;
    s.windowUs = static_cast<double>(s.windowCycles) * toUs;
    s.xnPublishUs = static_cast<double>(s.xnPublishCycles) * toUs;
    s.commitUs = static_cast<double>(s.commitCycles) * toUs;
    s.residualCreditWaitUs = static_cast<double>(s.residualCreditWaitCycles) * toUs;
    s.tailDrainUs = static_cast<double>(s.tailDrainCycles) * toUs;
    s.otherWorkUs = static_cast<double>(s.otherWorkCycles) * toUs;
    s.doneObservationWindowUs = static_cast<double>(s.doneObservationWindowCycles) * toUs;
    s.pollReadTotalUs = static_cast<double>(s.pollReadTotalCycles) * toUs;
    s.maxPollReadUs = static_cast<double>(s.maxPollReadCycles) * toUs;
    s.maxPollGapUs = static_cast<double>(s.maxPollGapCycles) * toUs;

    uint32_t pathDoneMask = 0U;
    uint32_t pathDoneCount = 0U;
    const uint64_t totalSendSpanCycles = (s.doneObservedEndCycle >= s.firstCommitBeginCycle)
        ? (s.doneObservedEndCycle - s.firstCommitBeginCycle) : 0ULL;
    for (uint32_t p = 0U; p < CCU_PROFILE_MAX_PATHS; ++p) {
        uint64_t pEnd = 0U;
        if (findEvent(Path0DoneObserved + p, &pEnd)) {
            if (pEnd < s.firstCommitBeginCycle || pEnd > s.doneObservedEndCycle) {
                return Status(StatusCode::Snapshot, "per-path CCU completion timestamp outside send span");
            }
            pathDoneMask |= (1U << p);
            s.pathDoneCycles[p] = pEnd;
            pathDoneCount = p + 1U;
        }
    }
    if (pathDoneCount > 0U && pathDoneMask != ((1U << pathDoneCount) - 1U)) {
        return Status(StatusCode::Snapshot, "non-contiguous per-path CCU completion events in stream");
    }

    uint32_t pathSkewMask = 0U;
    uint32_t pathSkewCount = 0U;
    std::array<uint64_t, CCU_PROFILE_MAX_PATHS> rawSkewAfter {};
    for (uint32_t p = 0U; p < CCU_PROFILE_MAX_PATHS; ++p) {
        uint64_t afterSkew = 0U;
        if (findEvent(Path0CreditSkewAfter + p, &afterSkew)) {
            pathSkewMask |= (1U << p);
            rawSkewAfter[p] = afterSkew;
            pathSkewCount = p + 1U;
        }
    }
    if (pathSkewCount > 0U && pathSkewMask != ((1U << pathSkewCount) - 1U)) {
        return Status(StatusCode::Snapshot, "non-contiguous per-path CCU credit skew events in stream");
    }

    s.trackedPathCount = (pathDoneCount >= pathSkewCount) ? pathDoneCount : pathSkewCount;
    uint64_t skewCursor = afterPollCount;
    for (uint32_t p = 0U; p < s.trackedPathCount; ++p) {
        if ((pathSkewMask & (1U << p)) != 0U) {
            if (rawSkewAfter[p] < skewCursor) {
                return Status(StatusCode::Snapshot, "non-monotonic per-path credit skew counter");
            }
            s.pathCreditSkewCycles[p] = rawSkewAfter[p] - skewCursor;
            skewCursor = rawSkewAfter[p];
        }
        if ((pathDoneMask & (1U << p)) == 0U) {
            s.pathDoneCycles[p] = s.doneObservedEndCycle;
        }
        const uint64_t tailEarlyCycles = s.doneObservedEndCycle - s.pathDoneCycles[p];
        uint64_t totalIdle = tailEarlyCycles + s.pathCreditSkewCycles[p];
        if (totalIdle > totalSendSpanCycles) {
            totalIdle = totalSendSpanCycles;
        }
        s.pathTotalIdleWaitCycles[p] = totalIdle;
        s.pathActiveSendCycles[p] = totalSendSpanCycles - totalIdle;
        s.pathDoneOffsetUs[p] = static_cast<double>(s.pathDoneCycles[p] - s.windowBeginCycle) * toUs;
        s.pathActiveSendUs[p] = static_cast<double>(s.pathActiveSendCycles[p]) * toUs;
        s.pathIdleWaitUs[p] = static_cast<double>(s.pathTotalIdleWaitCycles[p]) * toUs;
    }

    *out = s;
    return Status();
}

namespace Detail {

inline bool IsCcuPathDoneEvent(uint32_t eventId)
{
    return eventId >= Path0DoneObserved && eventId <= Path7DoneObserved;
}

inline bool IsCcuSummaryCarrierEvent(uint32_t eventId)
{
    return eventId >= PartitionAnchor && eventId <= Path7CreditSkewAfter;
}

inline std::string EscapeJsonString(const std::string& raw)
{
    std::string out;
    out.reserve(raw.size() + 8U);
    const char hex[] = "0123456789abcdef";
    for (size_t i = 0U; i < raw.size(); ++i) {
        const unsigned char c = static_cast<unsigned char>(raw[i]);
        switch (c) {
            case '"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\b': out += "\\b"; break;
            case '\f': out += "\\f"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default:
                if (c < 0x20U) {
                    out += "\\u00";
                    out += hex[(c >> 4U) & 0xFU];
                    out += hex[c & 0xFU];
                } else {
                    out += static_cast<char>(c);
                }
                break;
        }
    }
    return out;
}

inline std::string FormatJsonDouble(double val, int precision = 4)
{
    std::ostringstream oss;
    oss << std::fixed << std::setprecision(precision) << val;
    return oss.str();
}

} // namespace Detail

// 剥离 CcuShadowProfiler 末尾编码的累加锚点 (920..939)，保留真实硬件时间轴里程碑 (901..907)
// 及同一 CaptureSnapshot 内其他 AIV Recorder lane 的全部原始事件，可直接喂给 EncodeV1 与 tilexr_profiling。
// 注意：tilexr_profiling 拒绝任何未在 mapping.v2 声明的事件 ID；因此默认 keepPathMilestones=false 会同时剥离
// Path0..7DoneObserved (908..915) 以匹配默认 3 参数 BuildCcuTimelineMappingV2Json。
// 当需要把多路完成里程碑一并导入 tilexr_profiling 时，请置 keepPathMilestones=true 并向 BuildCcuTimelineMappingV2Json 传入对应 pathNames。
inline TileXR::Profiling::Status StripCcuSummaryRecordsForTimeline(
    const TileXR::Profiling::CaptureSnapshot& src,
    TileXR::Profiling::CaptureSnapshot* timelineOut,
    bool keepPathMilestones = false)
{
    using TileXR::Profiling::Status;
    using TileXR::Profiling::StatusCode;
    if (timelineOut == nullptr) {
        return Status(StatusCode::InvalidArgument, "timelineOut pointer must not be null");
    }
    TileXR::Profiling::CaptureSnapshot dst = src;
    for (size_t sIdx = 0U; sIdx < dst.streams.size(); ++sIdx) {
        TileXR::Profiling::SnapshotStream& stream = dst.streams[sIdx];
        std::vector<TileXR::Profiling::Record> filtered;
        filtered.reserve(stream.records.size());
        for (size_t rIdx = 0U; rIdx < stream.records.size(); ++rIdx) {
            const uint32_t eid = stream.records[rIdx].eventId;
            if (!Detail::IsCcuSummaryCarrierEvent(eid) &&
                (keepPathMilestones || !Detail::IsCcuPathDoneEvent(eid))) {
                filtered.push_back(stream.records[rIdx]);
            }
        }
        stream.records.swap(filtered);
    }
    *timelineOut = std::move(dst);
    return Status();
}

// 生成兼容 tilexr_profiling (mapping.v2) 的标准 CCU 时间轴事件映射 JSON，供 generate_reports 导出 Perfetto。
// 可选传入 pathNames（最多 CCU_PROFILE_MAX_PATHS 路）以声明 Path0..7DoneObserved (908..915) 对应的分路 stage。
inline TileXR::Profiling::Status BuildCcuTimelineMappingV2Json(
    double cyclesPerUs,
    const std::string& operatorName,
    std::string* jsonOut,
    const std::vector<std::string>& pathNames = {})
{
    using TileXR::Profiling::Status;
    using TileXR::Profiling::StatusCode;
    if (jsonOut == nullptr || operatorName.empty() || !std::isfinite(cyclesPerUs) || !(cyclesPerUs > 0.0) ||
        pathNames.size() > CCU_PROFILE_MAX_PATHS) {
        return Status(StatusCode::InvalidArgument,
                      "invalid cyclesPerUs, empty operatorName, pathNames count, or null jsonOut for CCU mapping.v2");
    }
    for (size_t p = 0U; p < pathNames.size(); ++p) {
        if (pathNames[p].empty()) {
            return Status(StatusCode::InvalidArgument, "empty pathName in BuildCcuTimelineMappingV2Json");
        }
    }
    const std::string opEsc = Detail::EscapeJsonString(operatorName);
    std::ostringstream oss;
    oss << "{\n"
        << "  \"schema\": \"tilexr_profiling_mapping.v2\",\n"
        << "  \"operator\": \"" << opEsc << "\",\n"
        << "  \"cycles_per_us\": " << Detail::FormatJsonDouble(cyclesPerUs, 6) << ",\n"
        << "  \"stages\": [\n"
        << "    {\"name\": \"ccu_alltoall_send_total\", \"category\": \"total\", \"critical\": true, "
        << "\"begin\": " << WindowBegin << ", \"end\": " << WindowEnd << "},\n"
        << "    {\"name\": \"ccu_first_frame_commit\", \"category\": \"issue\", \"parent\": \"ccu_alltoall_send_total\", "
        << "\"track\": \"ccu_send_timeline\", \"begin\": " << FirstCommitBegin << ", \"end\": " << FirstCommitEnd << "},\n"
        << "    {\"name\": \"ccu_pipelined_data_send\", \"category\": \"copy\", \"parent\": \"ccu_alltoall_send_total\", "
        << "\"track\": \"ccu_send_timeline\", \"begin\": " << FirstCommitEnd << ", \"end\": " << TailDrainBegin << "},\n"
        << "    {\"name\": \"ccu_in_flight_send_drain\", \"category\": \"wait\", \"parent\": \"ccu_alltoall_send_total\", "
        << "\"track\": \"ccu_send_timeline\", \"begin\": " << TailDrainBegin << ", \"end\": " << DoneObservedEnd << "},\n"
        << "    {\"name\": \"ccu_send_done_poll_window\", \"category\": \"sync\", \"parent\": \"ccu_alltoall_send_total\", "
        << "\"track\": \"ccu_send_done_visibility\", \"begin\": " << DoneLastNegativeBegin << ", \"end\": " << DoneObservedEnd << "}";
    for (size_t p = 0U; p < pathNames.size(); ++p) {
        const std::string pEsc = Detail::EscapeJsonString(pathNames[p]);
        oss << ",\n    {\"name\": \"ccu_path_" << p << "_" << pEsc
            << "\", \"category\": \"copy\", \"parent\": \"ccu_alltoall_send_total\", "
            << "\"track\": \"ccu_path_" << p << "\", \"begin\": " << FirstCommitBegin
            << ", \"end\": " << (Path0DoneObserved + static_cast<uint32_t>(p)) << "}";
    }
    oss << "\n  ]\n"
        << "}\n";
    *jsonOut = oss.str();
    return Status();
}

enum class CcuDataRouteKind : uint8_t {
    TransLocMemToRmtMem = 0U,
    TransLocMemToLocMsToRmtMem = 1U,
    TransLocMsToRmtMem = 2U,
    TransLocMsToRmtMs = 3U,
    TransLocMemToLocMs = 4U,
    TransLocMsToLocMem = 5U,
    TransRmtMemToLocMem = 6U,
    TransRmtMemToLocMs = 7U,
    TransLocMemToLocMem = 8U,
    SyncXn = 9U,
    SyncCke = 10U,

    // 历史兼容别名
    HbmToHbm = TransLocMemToRmtMem,
    HbmToMsToHbm = TransLocMemToLocMsToRmtMem,
    MsToHbm = TransLocMsToRmtMem,
    MsToMs = TransLocMsToRmtMs
};

inline const char* CcuDataRouteName(CcuDataRouteKind kind)
{
    switch (kind) {
        case CcuDataRouteKind::TransLocMemToRmtMem: return "TransLocMemToRmtMem";
        case CcuDataRouteKind::TransLocMemToLocMsToRmtMem: return "TransLocMemToLocMs+TransLocMsToRmtMem";
        case CcuDataRouteKind::TransLocMsToRmtMem: return "TransLocMsToRmtMem";
        case CcuDataRouteKind::TransLocMsToRmtMs: return "TransLocMsToRmtMs";
        case CcuDataRouteKind::TransLocMemToLocMs: return "TransLocMemToLocMs";
        case CcuDataRouteKind::TransLocMsToLocMem: return "TransLocMsToLocMem";
        case CcuDataRouteKind::TransRmtMemToLocMem: return "TransRmtMemToLocMem";
        case CcuDataRouteKind::TransRmtMemToLocMs: return "TransRmtMemToLocMs";
        case CcuDataRouteKind::TransLocMemToLocMem: return "TransLocMemToLocMem";
        case CcuDataRouteKind::SyncXn: return "SyncXn";
        case CcuDataRouteKind::SyncCke: return "SyncCke";
        default: return "TransLocMemToRmtMem";
    }
}

inline bool CcuRouteUsesOnChipMs(CcuDataRouteKind kind)
{
    switch (kind) {
        case CcuDataRouteKind::TransLocMemToLocMsToRmtMem:
        case CcuDataRouteKind::TransLocMsToRmtMem:
        case CcuDataRouteKind::TransLocMsToRmtMs:
        case CcuDataRouteKind::TransLocMemToLocMs:
        case CcuDataRouteKind::TransLocMsToLocMem:
        case CcuDataRouteKind::TransRmtMemToLocMs:
            return true;
        default:
            return false;
    }
}

struct CcuPerfettoPathSpec {
    std::string linkName;
    CcuDataRouteKind route = CcuDataRouteKind::TransLocMemToRmtMem;
    uint64_t bytes = 0U;
    uint32_t frames = 0U;
    uint32_t hwLoops = 0U;
    uint32_t msCount = 0U;
    uint32_t msBanks = 0U;
    // 可选：TransLocMemToLocMs+TransLocMsToRmtMem 首轮冷启动将第 0 个 Bank 预填到片上 MS 的耗时 (us)
    double msPrefillUs = 0.0;
    // 若 > 0 则使用显式该链路活跃发送耗时 (us)；否则若启用了 WaitMultiPath* 则使用真实捕获的 pathActiveSendUs[p]。
    double explicitActiveSendUs = 0.0;
    // 可选：总包数、Jetty 数与 SQ 深度；提供 packets 时自动输出包率 Mpps。
    uint64_t packets = 0U;
    uint32_t jettys = 0U;
    uint32_t sqDepth = 0U;
    // 可选：异步链路相对 firstCommitBeginCycle 的延迟起步偏移 (us)，如计算-通信流水等待上游门控就绪后才开始发包；
    // > 0 时先绘制 wait_upstream_gate 切片，有效发送耗时与带宽从真正起步时刻起算。
    double activeStartOffsetUs = 0.0;
    // 可选：延迟起步原因标签（如 "wait_gateway_stage_gate"）；为空时默认 "wait_upstream_gate"。
    std::string startWaitReason {};
};

struct CcuPerfettoLaneInput {
    uint32_t rank = 0U;
    uint32_t deviceId = 0U;
    uint32_t logicalLane = 0U;
    uint32_t launchId = 0U;
    double counterHz = 0.0;
    uint64_t bytesPerPeer = 0U;
    uint32_t rankCount = 0U;
    CcuDataRouteKind defaultRoute = CcuDataRouteKind::TransLocMemToRmtMem;
    double launchOffsetUs = 0.0;
    std::vector<CcuPerfettoPathSpec> paths;
    CcuLaneProfileSummary summary {};
    // 可选：双 Die 并发场景下的 CCU Die 编号（0/1）；-1 表示单 Die 兼容模式。
    int8_t dieId = -1;
    // 可选：0_aiv_controller 轨中 otherWorkUs 切片名称（默认 "aiv_loop_step"；多核协同算子可设为 "aiv_compute_and_overlap"）。
    std::string otherWorkLabel {};
};

// 计算与 RenderCcuPerfettoTraceJson 轨道对齐的 rank 进程 pid，便于外部计算/同步泳道挂入同一 rank 下展示。
inline uint32_t CcuPerfettoRankPid(uint32_t rank, uint32_t launchId = 0U)
{
    return launchId * 1000U + rank;
}

// 可选：附加到同一份 Perfetto 轨迹中的外部算子计算/同步泳道切片（如 Step0 构表、GatewayReduce、FinalReduce 尾、Host 同步）。
struct CcuPerfettoExtraSpan {
    uint32_t pid = 0U;
    std::string processName {};
    uint32_t tid = 0U;
    std::string trackName {};
    std::string name {};
    std::string category = "compute";
    double startUs = 0.0;
    double durationUs = 0.0;
    // 可选：点击切片时在 Perfetto 详情面板展示的附加说明（如核数、数据量等）。
    std::string detail {};
};

// 渲染完整的 CCU 异构剖析视图：
// 1) aiv_controller 轨：完整呈现 write_xn -> commit_cke -> wait_credit_cke -> wait_final_done_cke (含 DONE 可见窗)，不丢任何等待阶段；
// 2) 各物理网络链路轨：直接标明 CCU 微码指令名（如 TransLocMemToRmtMem / TransLocMemToLocMs+TransLocMsToRmtMem），支持异步延迟起步门控等待与快路等待最慢路的 [wait_slowest_link] 阶梯差值；
// 3) 可选 extraSpans：在 1-ns 同一时间网格下叠加外部 AIV 计算与 Host 同步泳道，单图闭环端到端关键路径。
inline TileXR::Profiling::Status RenderCcuPerfettoTraceJson(
    const std::vector<CcuPerfettoLaneInput>& lanes,
    const std::string& operatorName,
    std::string* jsonOut,
    const std::vector<CcuPerfettoExtraSpan>& extraSpans = {})
{
    using TileXR::Profiling::Status;
    using TileXR::Profiling::StatusCode;
    if (jsonOut == nullptr || lanes.empty() || operatorName.empty()) {
        return Status(StatusCode::InvalidArgument,
                      "empty lanes, empty operatorName, or null jsonOut for CCU Perfetto export");
    }
    for (size_t i = 0U; i < lanes.size(); ++i) {
        const CcuPerfettoLaneInput& item = lanes[i];
        if (!std::isfinite(item.counterHz) || !(item.counterHz > 0.0) ||
            !std::isfinite(item.launchOffsetUs) || item.launchOffsetUs < 0.0 ||
            item.summary.windowEndCycle < item.summary.windowBeginCycle ||
            item.paths.size() > CCU_PROFILE_MAX_PATHS ||
            item.dieId < -1) {
            return Status(StatusCode::InvalidArgument, "invalid counterHz, window, dieId, or path count in CcuPerfettoLaneInput");
        }
        for (size_t p = 0U; p < item.paths.size(); ++p) {
            if (!std::isfinite(item.paths[p].activeStartOffsetUs) || item.paths[p].activeStartOffsetUs < 0.0) {
                return Status(StatusCode::InvalidArgument, "invalid activeStartOffsetUs in CcuPerfettoPathSpec");
            }
        }
    }
    for (size_t i = 0U; i < extraSpans.size(); ++i) {
        const CcuPerfettoExtraSpan& sp = extraSpans[i];
        if (sp.name.empty() || !std::isfinite(sp.startUs) || sp.startUs < 0.0 ||
            !std::isfinite(sp.durationUs) || !(sp.durationUs > 0.0)) {
            return Status(StatusCode::InvalidArgument, "invalid extraSpan in RenderCcuPerfettoTraceJson");
        }
    }

    const std::string opEsc = Detail::EscapeJsonString(operatorName);
    std::ostringstream ev;
    bool firstEv = true;
    auto comma = [&]() -> const char* {
        if (firstEv) {
            firstEv = false;
            return "\n    ";
        }
        return ",\n    ";
    };
    auto toNs = [](double us) -> int64_t {
        return static_cast<int64_t>(std::llround(us * 1000.0));
    };
    auto fmtNsAsUs = [](int64_t ns) -> std::string {
        return Detail::FormatJsonDouble(static_cast<double>(ns) * 1.0e-3, 3);
    };
    std::set<uint32_t> emittedPids;
    std::set<std::pair<uint32_t, uint32_t>> emittedTids;

    for (size_t idx = 0U; idx < lanes.size(); ++idx) {
        const CcuPerfettoLaneInput& ln = lanes[idx];
        const CcuLaneProfileSummary& s = ln.summary;
        const uint32_t pid = CcuPerfettoRankPid(ln.rank, ln.launchId);
        const double toUs = 1.0e6 / ln.counterHz;
        const uint64_t baseCyc = s.windowBeginCycle;
        auto relUs = [&](uint64_t cyc) -> double {
            const double d = (cyc >= baseCyc) ? static_cast<double>(cyc - baseCyc) * toUs : 0.0;
            return ln.launchOffsetUs + d;
        };

        std::vector<CcuPerfettoPathSpec> activePaths = ln.paths;
        if (activePaths.empty()) {
            const uint64_t totTx = (ln.bytesPerPeer > 0U && ln.rankCount >= 2U)
                ? (static_cast<uint64_t>(ln.rankCount - 1U) * ln.bytesPerPeer) : 0ULL;
            CcuPerfettoPathSpec single;
            single.linkName = "ccu_link";
            single.route = ln.defaultRoute;
            single.bytes = totTx;
            activePaths.push_back(single);
        }

        if (emittedPids.insert(pid).second) {
            std::ostringstream procName;
            procName << "rank" << ln.rank << " (dev" << ln.deviceId << ")";
            ev << comma() << "{\"name\":\"process_name\",\"ph\":\"M\",\"pid\":" << pid
               << ",\"args\":{\"name\":\"" << procName.str() << "\"}}";
            ev << comma() << "{\"name\":\"process_sort_index\",\"ph\":\"M\",\"pid\":" << pid
               << ",\"args\":{\"sort_index\":" << pid << "}}";
        }

        const uint32_t dieSlot = (ln.dieId >= 0) ? static_cast<uint32_t>(ln.dieId) : 0U;
        const uint32_t tidBase = (dieSlot * 1000U + ln.logicalLane) * 10U;
        std::string diePrefix;
        if (ln.dieId >= 0) {
            std::ostringstream ds;
            ds << "die" << static_cast<int>(ln.dieId) << "_";
            diePrefix = ds.str();
        }

        // ── 轨道 0: AIV 控制核窗口聚合生命周期（write_xn / commit_cke / wait_credit_cke / wait_final_done_cke 100% 闭环） ──
        const uint32_t tidCtrl = tidBase + 0U;
        if (emittedTids.insert(std::make_pair(pid, tidCtrl)).second) {
            ev << comma() << "{\"name\":\"thread_name\",\"ph\":\"M\",\"pid\":" << pid
               << ",\"tid\":" << tidCtrl << ",\"args\":{\"name\":\"" << diePrefix
               << "0_aiv_controller (window-aggregated)\"}}";
            ev << comma() << "{\"name\":\"thread_sort_index\",\"ph\":\"M\",\"pid\":" << pid
               << ",\"tid\":" << tidCtrl << ",\"args\":{\"sort_index\":" << tidCtrl << "}}";
        }

        double cCurRawUs = ln.launchOffsetUs;
        int64_t cCurNs = toNs(cCurRawUs);
        auto nextSerialSpan = [&](double segUs, int64_t* outTsNs, int64_t* outDurNs) -> bool {
            if (!(segUs > 0.0)) return false;
            cCurRawUs += segUs;
            const int64_t endNs = std::max(cCurNs, toNs(cCurRawUs));
            const int64_t durNs = endNs - cCurNs;
            if (durNs <= 0) return false;
            *outTsNs = cCurNs;
            *outDurNs = durNs;
            cCurNs = endNs;
            return true;
        };
        auto pct = [&](double du) -> double {
            return (s.windowUs > 0.0) ? (du / s.windowUs * 100.0) : 0.0;
        };
        auto appendDieArg = [&]() {
            if (ln.dieId >= 0) {
                ev << ",\"die_id\":" << static_cast<int>(ln.dieId);
            }
        };
        int64_t segTsNs = 0, segDurNs = 0;
        if (nextSerialSpan(s.xnPublishUs, &segTsNs, &segDurNs)) {
            ev << comma() << "{\"name\":\"write_xn (" << s.xnWriteCount << ")\",\"cat\":\"issue\",\"ph\":\"X\""
               << ",\"pid\":" << pid << ",\"tid\":" << tidCtrl
               << ",\"ts\":" << fmtNsAsUs(segTsNs)
               << ",\"dur\":" << fmtNsAsUs(segDurNs)
               << ",\"args\":{\"role\":\"publish_dma_descriptors_to_ccu_xn\""
               << ",\"aggregated_over_window\":true"
               << ",\"xn_writes\":" << s.xnWriteCount
               << ",\"duration_us\":" << Detail::FormatJsonDouble(s.xnPublishUs, 4)
               << ",\"window_share_pct\":" << Detail::FormatJsonDouble(pct(s.xnPublishUs), 3);
            appendDieArg();
            ev << "}}";
        }
        if (nextSerialSpan(s.commitUs, &segTsNs, &segDurNs)) {
            ev << comma() << "{\"name\":\"commit_cke (" << s.commitCount << ")\",\"cat\":\"issue\",\"ph\":\"X\""
               << ",\"pid\":" << pid << ",\"tid\":" << tidCtrl
               << ",\"ts\":" << fmtNsAsUs(segTsNs)
               << ",\"dur\":" << fmtNsAsUs(segDurNs)
               << ",\"args\":{\"role\":\"trigger_ccu_via_commit_cke\""
               << ",\"aggregated_over_window\":true"
               << ",\"commits\":" << s.commitCount
               << ",\"duration_us\":" << Detail::FormatJsonDouble(s.commitUs, 4)
               << ",\"window_share_pct\":" << Detail::FormatJsonDouble(pct(s.commitUs), 3);
            appendDieArg();
            ev << "}}";
        }
        if (nextSerialSpan(s.otherWorkUs, &segTsNs, &segDurNs)) {
            const std::string otherName = ln.otherWorkLabel.empty()
                ? std::string("aiv_loop_step") : Detail::EscapeJsonString(ln.otherWorkLabel);
            ev << comma() << "{\"name\":\"" << otherName << "\",\"cat\":\"other\",\"ph\":\"X\""
               << ",\"pid\":" << pid << ",\"tid\":" << tidCtrl
               << ",\"ts\":" << fmtNsAsUs(segTsNs)
               << ",\"dur\":" << fmtNsAsUs(segDurNs)
               << ",\"args\":{\"aggregated_over_window\":true"
               << ",\"duration_us\":" << Detail::FormatJsonDouble(s.otherWorkUs, 4)
               << ",\"window_share_pct\":" << Detail::FormatJsonDouble(pct(s.otherWorkUs), 3);
            appendDieArg();
            ev << "}}";
        }
        if (nextSerialSpan(s.residualCreditWaitUs, &segTsNs, &segDurNs)) {
            ev << comma() << "{\"name\":\"wait_credit_cke (" << s.creditWaitCount << " waits, "
               << Detail::FormatJsonDouble(pct(s.residualCreditWaitUs), 1) << "%)\",\"cat\":\"wait\",\"ph\":\"X\""
               << ",\"pid\":" << pid << ",\"tid\":" << tidCtrl
               << ",\"ts\":" << fmtNsAsUs(segTsNs)
               << ",\"dur\":" << fmtNsAsUs(segDurNs)
               << ",\"args\":{\"role\":\"aiv_blocked_waiting_ccu_to_return_frame_slot_credit\""
               << ",\"aggregated_over_window\":true"
               << ",\"credit_waits\":" << s.creditWaitCount
               << ",\"duration_us\":" << Detail::FormatJsonDouble(s.residualCreditWaitUs, 4)
               << ",\"window_share_pct\":" << Detail::FormatJsonDouble(pct(s.residualCreditWaitUs), 3)
               << ",\"poll_reads_total\":" << s.pollReadCount
               << ",\"max_single_poll_us\":" << Detail::FormatJsonDouble(s.maxPollReadUs, 4);
            appendDieArg();
            ev << "}}";
        }
        if (nextSerialSpan(s.tailDrainUs, &segTsNs, &segDurNs)) {
            ev << comma() << "{\"name\":\"wait_final_done_cke (tail drain "
               << Detail::FormatJsonDouble(s.tailDrainUs, 1) << " us)\",\"cat\":\"wait\",\"ph\":\"X\""
               << ",\"pid\":" << pid << ",\"tid\":" << tidCtrl
               << ",\"ts\":" << fmtNsAsUs(segTsNs)
               << ",\"dur\":" << fmtNsAsUs(segDurNs)
               << ",\"args\":{\"role\":\"aiv_waiting_final_in_flight_ccu_frames_to_finish\""
               << ",\"aggregated_over_window\":true"
               << ",\"duration_us\":" << Detail::FormatJsonDouble(s.tailDrainUs, 4)
               << ",\"window_share_pct\":" << Detail::FormatJsonDouble(pct(s.tailDrainUs), 3)
               << ",\"done_poll_uncertainty_us\":" << Detail::FormatJsonDouble(s.doneObservationWindowUs, 4);
            appendDieArg();
            ev << "}}";
        }

        // ── 轨道 1..N: 各物理链路方向独立轨道（算清各自真实完成时刻、排名与快路等慢路的 wait_slowest_link 阶梯！） ──
        const double sendStartUs = relUs(s.firstCommitBeginCycle);
        const double totalSendSpanUs = (s.doneObservedEndCycle > s.firstCommitBeginCycle)
            ? (static_cast<double>(s.doneObservedEndCycle - s.firstCommitBeginCycle) * toUs)
            : s.windowUs;

        std::vector<double> linkStartOffUs(activePaths.size(), 0.0);
        std::vector<double> linkActiveUs(activePaths.size(), totalSendSpanUs);
        std::vector<double> linkFinishUs(activePaths.size(), totalSendSpanUs);
        bool hasIndependentFinish = false;
        for (size_t p = 0U; p < activePaths.size(); ++p) {
            const double startOff = std::min(totalSendSpanUs, activePaths[p].activeStartOffsetUs);
            linkStartOffUs[p] = startOff;
            const double availSpan = std::max(0.0, totalSendSpanUs - startOff);
            if (activePaths[p].explicitActiveSendUs > 0.0) {
                linkActiveUs[p] = std::min(availSpan, activePaths[p].explicitActiveSendUs);
                hasIndependentFinish = true;
            } else if (p < s.trackedPathCount && s.pathActiveSendUs[p] > 0.0) {
                const double rawActive = std::min(totalSendSpanUs, s.pathActiveSendUs[p]);
                linkActiveUs[p] = std::max(0.0, rawActive - startOff);
                hasIndependentFinish = true;
            } else {
                linkActiveUs[p] = availSpan;
            }
            linkFinishUs[p] = startOff + linkActiveUs[p];
        }

        // 计算各链路完成先后名次 (1 = 最先完成, N = 最后完成即木桶短板 Bottleneck)
        std::vector<size_t> orderIdx(activePaths.size());
        for (size_t p = 0U; p < activePaths.size(); ++p) orderIdx[p] = p;
        std::stable_sort(orderIdx.begin(), orderIdx.end(), [&](size_t a, size_t b) {
            return linkFinishUs[a] < linkFinishUs[b];
        });
        std::vector<size_t> finishRank(activePaths.size(), 1U);
        for (size_t pos = 0U; pos < orderIdx.size(); ++pos) {
            finishRank[orderIdx[pos]] = pos + 1U;
        }
        const size_t slowestIdx = orderIdx.back();
        const double slowestFinishUs = linkFinishUs[slowestIdx];
        const std::string slowestLinkName = Detail::EscapeJsonString(
            activePaths[slowestIdx].linkName.empty() ? "slowest_link" : activePaths[slowestIdx].linkName);

        for (size_t p = 0U; p < activePaths.size(); ++p) {
            const CcuPerfettoPathSpec& ps = activePaths[p];
            const uint32_t tid = tidBase + 1U + static_cast<uint32_t>(p);
            const std::string linkEsc = Detail::EscapeJsonString(ps.linkName.empty() ? "link" : ps.linkName);
            const char* routeStr = CcuDataRouteName(ps.route);
            const bool isMsPipeline = (ps.route == CcuDataRouteKind::TransLocMemToLocMsToRmtMem);
            const bool usesMs = CcuRouteUsesOnChipMs(ps.route);

            if (emittedTids.insert(std::make_pair(pid, tid)).second) {
                ev << comma() << "{\"name\":\"thread_name\",\"ph\":\"M\",\"pid\":" << pid
                   << ",\"tid\":" << tid << ",\"args\":{\"name\":\"" << diePrefix << (p + 1U) << "_" << linkEsc
                   << " [" << routeStr << "]\"}}";
                ev << comma() << "{\"name\":\"thread_sort_index\",\"ph\":\"M\",\"pid\":" << pid
                   << ",\"tid\":" << tid << ",\"args\":{\"sort_index\":" << tid << "}}";
            }

            const double startOffUs = linkStartOffUs[p];
            const double actUs = linkActiveUs[p];
            const double finishOffUs = linkFinishUs[p];
            const double idleWaitUs = (hasIndependentFinish && slowestFinishUs > finishOffUs + 1e-4)
                ? (slowestFinishUs - finishOffUs) : 0.0;
            const bool isBottleneck = hasIndependentFinish && (p == slowestIdx) && (activePaths.size() > 1U);

            const bool hasBytes = (ps.bytes > 0U && actUs > 0.0);
            const double mib = static_cast<double>(ps.bytes) / 1048576.0;
            const double netBwGbps = hasBytes ? (static_cast<double>(ps.bytes) / (actUs * 1.0e3)) : 0.0;
            const bool hasPackets = (ps.packets > 0U && actUs > 0.0);
            const double netMpps = hasPackets ? (static_cast<double>(ps.packets) / actUs) : 0.0;

            int64_t linkCurNs = toNs(sendStartUs);
            // 若该链路非 t=0 起步（如等待上游 GatewayReduce 门控），先绘制前置门控等待段，确保带宽与有效发送时长精准。
            if (startOffUs > 0.0) {
                const int64_t gateEndNs = std::max(linkCurNs, toNs(sendStartUs + startOffUs));
                const int64_t gateDurNs = gateEndNs - linkCurNs;
                if (gateDurNs > 0) {
                    const std::string waitLabel = ps.startWaitReason.empty()
                        ? std::string("wait_upstream_gate") : Detail::EscapeJsonString(ps.startWaitReason);
                    ev << comma() << "{\"name\":\"" << waitLabel << " ("
                       << Detail::FormatJsonDouble(startOffUs, 1) << " us)\",\"cat\":\"wait\",\"ph\":\"X\""
                       << ",\"pid\":" << pid << ",\"tid\":" << tid
                       << ",\"ts\":" << fmtNsAsUs(linkCurNs)
                       << ",\"dur\":" << fmtNsAsUs(gateDurNs)
                       << ",\"args\":{\"reason\":\"" << waitLabel << "\""
                       << ",\"link\":\"" << linkEsc << "\""
                       << ",\"active_start_offset_us\":" << Detail::FormatJsonDouble(startOffUs, 4);
                    appendDieArg();
                    ev << "}}";
                    linkCurNs = gateEndNs;
                }
            }
            const double activeBaseUs = sendStartUs + startOffUs;
            // 若是 TransLocMemToLocMs+TransLocMsToRmtMem 且提供了首轮 Bank 0 预填耗时，则先画出冷启动本地 TransLocMemToLocMs 预填段
            if (isMsPipeline && ps.msPrefillUs > 0.0 && ps.msPrefillUs < actUs) {
                const int64_t preEndNs = std::max(linkCurNs, toNs(activeBaseUs + ps.msPrefillUs));
                const int64_t preDurNs = preEndNs - linkCurNs;
                if (preDurNs > 0) {
                    const uint64_t bank0Bytes = (ps.msCount > 0U && ps.msBanks > 0U)
                        ? (static_cast<uint64_t>(ps.msCount / ps.msBanks) * 4096ULL) : 0ULL;
                    ev << comma() << "{\"name\":\"TransLocMemToLocMs (Bank0 prefill)\",\"cat\":\"setup\",\"ph\":\"X\""
                       << ",\"pid\":" << pid << ",\"tid\":" << tid
                       << ",\"ts\":" << fmtNsAsUs(linkCurNs)
                       << ",\"dur\":" << fmtNsAsUs(preDurNs)
                       << ",\"args\":{\"ccu_instruction\":\"TransLocMemToLocMs\""
                       << ",\"stage\":\"cold_fill_first_ms_bank_from_local_mem\""
                       << ",\"bank0_kib\":" << (bank0Bytes / 1024ULL)
                       << ",\"duration_us\":" << Detail::FormatJsonDouble(ps.msPrefillUs, 4);
                    appendDieArg();
                    ev << "}}";
                    linkCurNs = preEndNs;
                }
            }
            const int64_t mainEndNs = std::max(linkCurNs, toNs(sendStartUs + finishOffUs));
            const int64_t mainDurNs = (actUs > 0.0) ? std::max<int64_t>(1, mainEndNs - linkCurNs) : 0;

            std::ostringstream finishStr;
            if (!hasIndependentFinish && activePaths.size() > 1U) {
                finishStr << "shared_barrier (enable WaitMultiPath* to split)";
            } else if (activePaths.size() == 1U) {
                finishStr << "1/1";
            } else if (finishRank[p] == 1U) {
                finishStr << "1/" << activePaths.size() << " (fastest)";
            } else if (isBottleneck) {
                finishStr << finishRank[p] << "/" << activePaths.size() << " (slowest bottleneck)";
            } else {
                finishStr << finishRank[p] << "/" << activePaths.size();
            }

            std::ostringstream sliceTitle;
            sliceTitle << routeStr;
            if (hasBytes) {
                sliceTitle << " | " << Detail::FormatJsonDouble(mib, 1) << " MiB @ "
                           << Detail::FormatJsonDouble(netBwGbps, 2) << " GB/s";
            }
            if (isBottleneck) {
                sliceTitle << " [BOTTLENECK]";
            }

            if (mainDurNs > 0) {
                ev << comma() << "{\"name\":\"" << sliceTitle.str() << "\",\"cat\":\"copy\",\"ph\":\"X\""
                   << ",\"pid\":" << pid << ",\"tid\":" << tid
                   << ",\"ts\":" << fmtNsAsUs(linkCurNs)
                   << ",\"dur\":" << fmtNsAsUs(mainDurNs)
                   << ",\"args\":{\"ccu_instruction\":\"" << routeStr << "\""
                   << ",\"route\":\"" << routeStr << "\""
                   << ",\"link\":\"" << linkEsc << "\""
                   << ",\"finish_order\":\"" << finishStr.str() << "\""
                   << ",\"bytes\":" << ps.bytes
                   << ",\"mib\":" << Detail::FormatJsonDouble(mib, 3)
                   << ",\"active_send_us\":" << Detail::FormatJsonDouble(actUs, 4)
                   << ",\"early_idle_wait_us\":" << Detail::FormatJsonDouble(idleWaitUs, 4)
                   << ",\"link_bw_gbps\":" << (hasBytes ? Detail::FormatJsonDouble(netBwGbps, 4) : "null");
                if (startOffUs > 0.0) {
                    ev << ",\"active_start_offset_us\":" << Detail::FormatJsonDouble(startOffUs, 4);
                }
                if (hasPackets) {
                    ev << ",\"packets\":" << ps.packets
                       << ",\"mpps\":" << Detail::FormatJsonDouble(netMpps, 4);
                }
                if (ps.jettys > 0U) ev << ",\"jettys\":" << ps.jettys;
                if (ps.sqDepth > 0U) ev << ",\"sq_depth\":" << ps.sqDepth;
                appendDieArg();

                // 针对不同 CCU 指令路径输出真正反映其物理行为机制的专属指标
                if (!usesMs) {
                    // TransLocMemToRmtMem 等零片上 MS 占用指令特性
                    ev << ",\"onchip_ms_used\":0";
                    if (ps.frames > 0U) ev << ",\"hbm_frames\":" << ps.frames;
                    if (ps.hwLoops > 0U) ev << ",\"hw_loops\":" << ps.hwLoops;
                } else {
                    // TransLocMemToLocMs / TransLocMsToRmtMem / TransLocMsToRmtMs 片上 MS 容量与环形周转特性
                    if (ps.msCount > 0U) {
                        const uint64_t poolBytes = static_cast<uint64_t>(ps.msCount) * 4096ULL;
                        ev << ",\"ms_count\":" << ps.msCount
                           << ",\"ms_kib\":" << (poolBytes / 1024ULL);
                        if (isMsPipeline && ps.msBanks > 0U) {
                            const double ringRounds = (poolBytes > 0U)
                                ? (static_cast<double>(ps.bytes) / static_cast<double>(poolBytes)) : 0.0;
                            const double bankTurnaroundUs = (ringRounds > 0.0)
                                ? (actUs / (ringRounds * static_cast<double>(ps.msBanks))) : 0.0;
                            ev << ",\"ms_banks\":" << ps.msBanks
                               << ",\"ring_rounds\":" << Detail::FormatJsonDouble(ringRounds, 2)
                               << ",\"bank_turnaround_us\":" << Detail::FormatJsonDouble(bankTurnaroundUs, 3);
                        }
                    }
                    if (ps.hwLoops > 0U) ev << ",\"hw_loops\":" << ps.hwLoops;
                }
                ev << "}}";
                linkCurNs += mainDurNs;
            }

            // 快路提前发完后紧接画出醒目的 wait_slowest_link 空等段，一眼看清谁先完成、在等谁！
            if (idleWaitUs > 0.0) {
                const int64_t waitEndNs = std::max(linkCurNs, toNs(sendStartUs + finishOffUs + idleWaitUs));
                const int64_t waitDurNs = waitEndNs - linkCurNs;
                if (waitDurNs > 0) {
                    ev << comma() << "{\"name\":\"wait_slowest_link (early +"
                       << Detail::FormatJsonDouble(idleWaitUs, 1) << " us, waiting " << slowestLinkName
                       << ")\",\"cat\":\"wait\",\"ph\":\"X\""
                       << ",\"pid\":" << pid << ",\"tid\":" << tid
                       << ",\"ts\":" << fmtNsAsUs(linkCurNs)
                       << ",\"dur\":" << fmtNsAsUs(waitDurNs)
                       << ",\"args\":{\"reason\":\"link_finished_early_waiting_for_bottleneck_link\""
                       << ",\"finished_link\":\"" << linkEsc << "\""
                       << ",\"waiting_for_bottleneck\":\"" << slowestLinkName << "\""
                       << ",\"early_idle_wait_us\":" << Detail::FormatJsonDouble(idleWaitUs, 4);
                    appendDieArg();
                    ev << "}}";
                }
            }
        }
    }

    // ── 可选外部泳道：在统一 1-ns 时间网格上叠加 AIV 计算段与 Host 同步段 ──
    for (size_t i = 0U; i < extraSpans.size(); ++i) {
        const CcuPerfettoExtraSpan& sp = extraSpans[i];
        if (!sp.processName.empty() && emittedPids.insert(sp.pid).second) {
            ev << comma() << "{\"name\":\"process_name\",\"ph\":\"M\",\"pid\":" << sp.pid
               << ",\"args\":{\"name\":\"" << Detail::EscapeJsonString(sp.processName) << "\"}}";
            ev << comma() << "{\"name\":\"process_sort_index\",\"ph\":\"M\",\"pid\":" << sp.pid
               << ",\"args\":{\"sort_index\":" << sp.pid << "}}";
        }
        if (!sp.trackName.empty() && emittedTids.insert(std::make_pair(sp.pid, sp.tid)).second) {
            ev << comma() << "{\"name\":\"thread_name\",\"ph\":\"M\",\"pid\":" << sp.pid
               << ",\"tid\":" << sp.tid
               << ",\"args\":{\"name\":\"" << Detail::EscapeJsonString(sp.trackName) << "\"}}";
            ev << comma() << "{\"name\":\"thread_sort_index\",\"ph\":\"M\",\"pid\":" << sp.pid
               << ",\"tid\":" << sp.tid
               << ",\"args\":{\"sort_index\":" << sp.tid << "}}";
        }
        const int64_t sNs = std::max<int64_t>(0, toNs(sp.startUs));
        const int64_t eNs = std::max<int64_t>(sNs + 1, toNs(sp.startUs + sp.durationUs));
        const std::string catEsc = sp.category.empty()
            ? std::string("compute") : Detail::EscapeJsonString(sp.category);
        ev << comma() << "{\"name\":\"" << Detail::EscapeJsonString(sp.name) << "\",\"cat\":\"" << catEsc
           << "\",\"ph\":\"X\",\"pid\":" << sp.pid << ",\"tid\":" << sp.tid
           << ",\"ts\":" << fmtNsAsUs(sNs) << ",\"dur\":" << fmtNsAsUs(eNs - sNs);
        if (!sp.detail.empty()) {
            ev << ",\"args\":{\"detail\":\"" << Detail::EscapeJsonString(sp.detail) << "\"}";
        }
        ev << "}";
    }

    std::ostringstream out;
    out << "{\n"
        << "  \"displayTimeUnit\": \"us\",\n"
        << "  \"traceEvents\": [" << ev.str() << "\n  ],\n"
        << "  \"metadata\": {\n"
        << "    \"schema\": \"tilexr_perfetto_trace.v1\",\n"
        << "    \"producer\": \"tilexr_ccu_prof\",\n"
        << "    \"operator\": \"" << opEsc << "\",\n"
        << "    \"lane_count\": " << lanes.size() << "\n"
        << "  }\n"
        << "}\n";
    *jsonOut = out.str();
    return Status();
}

#endif // !AICORE

} } // namespace TileXR::CcuProfiling

#if defined(__CCE__) && defined(__CCE_IS_AICORE__)
#include "tilexr/comm/ccu/device/profiling.h"
#endif

#endif // TILEXR_COMM_CCU_PROFILING_H
