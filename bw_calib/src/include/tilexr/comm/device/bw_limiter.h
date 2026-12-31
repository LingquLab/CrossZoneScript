/*
 * Copyright (c) 2026 TileXR Project.
 *
 * 功能：提供 Ascend A5（Ascend 950DT）同 AICore 内 AIC 与 AIV 共享 BIU 的软件访存限速器、
 *       双路/三路水填充配额规划器，以及兼容 AscendC::DataCopy / AscendC::DataCopyPad 的首参重载封装。
 * 调用关系：Host 或 Device 侧通过 CoreBwPlan / BwLimiter 初始化限速配置，Device 算子直接调用
 *           TileXR::DataCopy / TileXR::DataCopyPad 替代原生搬运接口；依赖 tilexr/comm/args.h 与 Ascend C kernel_operator.h。
 * 资源与生命周期：仅使用标量寄存器状态，不分配 GM/UB 缓冲区、不修改硬件全局循环寄存器；
 *                 BwLimiter 实例由调用方在核内栈上持有，随 kernel 执行结束自然销毁。
 */

#ifndef TILEXR_COMM_DEVICE_BW_LIMITER_H
#define TILEXR_COMM_DEVICE_BW_LIMITER_H

#include <cstdint>

#include <tilexr/comm/args.h>

#if TILEXR_ASCENDC_AICORE_COMPILE
#define TILEXR_BW_INLINE FORCE_INLINE_AICORE
#else
#define TILEXR_BW_INLINE inline
#endif

namespace TileXR {

// 控流策略分支：直通 / 零等待小包队列自限速 / 中等切片叠加时钟令牌桶
enum class BwControlMode : uint8_t {
    BYPASS = 0U,
    GRANULARITY_ONLY = 1U,
    HYBRID_PACED = 2U,
};

// 多核带宽分配策略：严格封顶（零硬件经验依赖） / 工作守恒（水填充，允许余量接收核吃满剩余带宽）
enum class BwAllocationPolicy : uint8_t {
    STRICT_CAP = 0U,
    WORK_CONSERVING = 1U,
};

// 共享 BIU 通道方向：同核读 BIU 与写 BIU 物理独立
enum class BwChannel : uint8_t {
    READ = 0U,
    WRITE = 1U,
};

// 离线标定维度枚举（用于策略 2 实测分布查表与自动回退）
enum class BwSubject : uint8_t {
    AIC = 0U,
    AIV = 1U,
};

enum class BwMedium : uint8_t {
    HBM = 0U,
    L2 = 1U,
    P2P = 2U,
};

enum class BwConcurrency : uint8_t {
    SINGLE_CORE = 0U,
    ONE_C_ONE_V = 1U,
    ONE_C_TWO_V = 2U,
    FULL_CHIP = 3U,
};

enum class BwAccessPattern : uint8_t {
    CONTIGUOUS = 0U,
    STRIDED = 1U,
    ND2NZ = 2U,
};

// 单子核限速配置（POD 布局，Host 与 Device 共用）
struct alignas(8) BwLimiterConfig {
    uint32_t ticksPerByteQ16;  // 0 表示不启用时钟控速；否则为 round((timerFreqGHz / targetGBps) * 65536)
    uint32_t sliceBytes;       // 内部自动切片大小（对齐字节数）
    uint32_t maxBurstTicks;    // 阻塞恢复后的最大追赶钳位窗口（tick）
    uint8_t mode;              // 对应 BwControlMode
    uint8_t reserved[3];
};

// 单位换算与硬件对齐基础常数
constexpr float BW_GIB_TO_GB_F = 1.073741824f;
constexpr float BW_DEFAULT_TIMER_FREQ_GHZ = 1.0f;
constexpr uint32_t BW_MIN_SLICE_BYTES = 512U;
constexpr uint32_t BW_UB_ALIGN_BYTES = 32U;

TILEXR_BW_INLINE uint32_t BwAlignUpU32(uint32_t value, uint32_t alignment)
{
    if (alignment == 0U) {
        return value;
    }
    if (value == 0U) {
        return alignment;
    }
    const uint32_t rem = value % alignment;
    return rem == 0U ? value : (value + alignment - rem);
}

TILEXR_BW_INLINE uint32_t BwAlignDownU32(uint32_t value, uint32_t alignment)
{
    if (alignment == 0U) {
        return value;
    }
    return (value / alignment) * alignment;
}

TILEXR_BW_INLINE uint32_t BwAlignUp512(uint32_t value)
{
    return BwAlignUpU32(value, BW_MIN_SLICE_BYTES);
}

TILEXR_BW_INLINE uint64_t BwAlignUp64(uint64_t value, uint64_t alignment)
{
    if (alignment == 0ULL) {
        return value;
    }
    const uint64_t remainder = value % alignment;
    return remainder == 0ULL ? value : (value + alignment - remainder);
}

TILEXR_BW_INLINE uint32_t BwCalcMaxBurstTicks(uint32_t sliceBytes, uint32_t ticksPerByteQ16)
{
    if (sliceBytes == 0U || ticksPerByteQ16 == 0U) {
        return 0U;
    }
    const uint64_t sliceTicks =
        (static_cast<uint64_t>(sliceBytes) * static_cast<uint64_t>(ticksPerByteQ16) + 65535ULL) >> 16;
    const uint64_t burst = (sliceTicks * 2ULL > 64ULL) ? (sliceTicks * 2ULL) : 64ULL;
    return static_cast<uint32_t>(burst > 0xFFFFFFFFULL ? 0xFFFFFFFFULL : burst);
}

// 第二层：策略 3（HYBRID_PACED）切片大小的显式性能约束
// 下界由软件开销约束：S_min >= B_target * (overheadNs / maxOverheadRatio)
// 上界由突发间隔约束：S_max <= B_target * maxIntervalNs
struct BwPacingConstraints {
    float overheadNs;        // 单次切片计时、记账与发射额外开销 C（ns）
    float maxOverheadRatio;  // 允许软件开销占比上限 epsilon（0 < eps < 1）
    float maxIntervalNs;     // 允许最大单切片发送间隔 T_max（ns）
    uint32_t alignBytes;     // 切片对齐粒度（字节，须为 32B 整数倍，默认 512B）

    TILEXR_BW_INLINE static BwPacingConstraints Default()
    {
        BwPacingConstraints c {};
        c.overheadNs = 5.0f;
        c.maxOverheadRatio = 0.05f;
        c.maxIntervalNs = 150.0f;
        c.alignBytes = BW_MIN_SLICE_BYTES;
        return c;
    }
};

// 第二层：性能约束推导出的合法切片区间与可行性判定结果
struct BwSliceRange {
    uint32_t minBytes;          // 对齐后的可行下界（受软件开销约束）
    uint32_t maxBytes;          // 对齐后的可行上界（受最大发送间隔约束）
    uint32_t recommendedBytes;  // 推荐候选切片（可行时取区间中点向下对齐；不可行时取 minBytes 优先控开销）
    bool feasible;              // 上下界存在交集且约束有效时为 true
};

// 第三层：策略 2（GRANULARITY_ONLY）离线标定场景描述
struct BwCalibrationScenario {
    BwSubject subject;
    BwChannel channel;
    BwMedium medium;
    BwConcurrency concurrency;
    BwAccessPattern pattern;
};

// 第三层：策略 2 单个拆包档位的离线实测分布（保存分布而非单一均值）
struct BwGranularityEntry {
    uint32_t sliceBytes;         // 拆包对齐粒度（字节）
    float medianGBps;            // 实测带宽中位数（GB/s）
    float p05GBps;               // 实测带宽下分位（波动下界，GB/s）
    float p95GBps;               // 实测带宽上分位（波动上界，GB/s）
    float totalThroughputGBps;   // 并发总吞吐中位数（GB/s）
    float kernelLatencyUs;       // 该拆包档位端到端算子耗时（us）
    float pacedKernelLatencyUs;  // 同场景下策略 3（HYBRID_PACED）端到端参考耗时（us）
    uint8_t subject;             // BwSubject
    uint8_t channel;             // BwChannel
    uint8_t medium;              // BwMedium
    uint8_t concurrency;         // BwConcurrency
    uint8_t pattern;             // BwAccessPattern
    uint8_t reserved[3];
};

// 芯片与存储介质标定参数：仅用于 WORK_CONSERVING 水填充规划与策略 2 理论搜索起点；
// STRICT_CAP 模式下不依赖此结构体中的 BIU 上限、RTT 与仲裁权重。
struct BwHardwareProfile {
    float readMaxGBps;            // 单 AICore 共享读 BIU 上限（十进制 GB/s）
    float writeMaxGBps;           // 单 AICore 共享写 BIU 上限（十进制 GB/s）
    float timerFreqGHz;           // 系统时钟频率（GHz）
    float rttNs;                  // 目标访存介质往返延迟（ns）
    float capSlackGBps;           // WORK_CONSERVING 水填充防抖动松弛量（GB/s）
    uint32_t aicQueueDepth;       // AIC 访存指令队列深度
    uint32_t aivQueueDepth;       // 单 AIV 访存指令队列深度
    uint32_t maxGranSliceBytes;   // GRANULARITY_ONLY 理论搜索最大切片（超出则直通）
    // 同核自然仲裁相对权重（以 AIC = 1.0 为基准）
    float readAivWeight;          // 常规读每 AIV 相对权重
    float readNd2NzAivWeight;     // AIC ND2NZ 读时每 AIV 相对权重
    float write1vAivWeight;       // 1C+1V 写时单 AIV 相对权重
    float write2vAivWeight;       // 1C+2V 写时每 AIV 相对权重

    TILEXR_BW_INLINE static BwHardwareProfile Ascend950DT()
    {
        BwHardwareProfile p {};
        p.readMaxGBps = 164.8f;
        p.writeMaxGBps = 211.0f;
        p.timerFreqGHz = BW_DEFAULT_TIMER_FREQ_GHZ;
        p.rttNs = 350.0f;
        p.capSlackGBps = 2.5f;
        p.aicQueueDepth = 32U;
        p.aivQueueDepth = 16U;
        p.maxGranSliceBytes = 2048U;
        p.readAivWeight = 2.0f;
        p.readNd2NzAivWeight = 3.8f;
        p.write1vAivWeight = 0.85f;
        p.write2vAivWeight = 3.05f;
        return p;
    }

    TILEXR_BW_INLINE float ChannelMaxGBps(BwChannel channel) const
    {
        return (channel == BwChannel::READ) ? readMaxGBps : writeMaxGBps;
    }

    TILEXR_BW_INLINE float AivNaturalWeight(
        BwChannel channel, uint32_t activeAivCount, bool aicIsNd2Nz) const
    {
        if (channel == BwChannel::READ) {
            return aicIsNd2Nz ? readNd2NzAivWeight : readAivWeight;
        }
        return (activeAivCount <= 1U) ? write1vAivWeight : write2vAivWeight;
    }
};

// 同 AICore 双路（1 AIC + 1 AIV）与三路（1 AIC + 2 AIV）带宽规划器
struct CoreBwPlan {
    BwLimiterConfig aicCfg;
    BwLimiterConfig aivCfg;   // 单 AIV 或对称双 AIV 默认配置
    BwLimiterConfig aiv0Cfg;  // AIV0（sub_block_id == 0）独立配置
    BwLimiterConfig aiv1Cfg;  // AIV1（sub_block_id == 1）独立配置

    TILEXR_BW_INLINE static BwLimiterConfig MakeBypass()
    {
        BwLimiterConfig cfg {};
        cfg.ticksPerByteQ16 = 0U;
        cfg.sliceBytes = 0U;
        cfg.maxBurstTicks = 0U;
        cfg.mode = static_cast<uint8_t>(BwControlMode::BYPASS);
        return cfg;
    }

    // 第二层：由软件开销约束与最大发送间隔约束推导 HYBRID_PACED 合法切片区间
    TILEXR_BW_INLINE static BwSliceRange ComputePacedSliceRange(
        float targetGBps,
        const BwPacingConstraints& constraints = BwPacingConstraints::Default())
    {
        const uint32_t align = (constraints.alignBytes == 0U)
            ? BW_MIN_SLICE_BYTES
            : BwAlignUpU32(constraints.alignBytes, BW_UB_ALIGN_BYTES);
        BwSliceRange range {align, 0U, align, false};
        if (targetGBps <= 0.0f ||
            constraints.overheadNs < 0.0f ||
            constraints.maxOverheadRatio <= 0.0f ||
            constraints.maxOverheadRatio >= 1.0f ||
            constraints.maxIntervalNs <= 0.0f) {
            return range;
        }

        const float minRaw =
            targetGBps * (constraints.overheadNs / constraints.maxOverheadRatio);
        const float maxRaw = targetGBps * constraints.maxIntervalNs;
        if (minRaw > 1.0e9f || maxRaw > 1.0e9f) {
            return range;
        }
        uint32_t minInt = static_cast<uint32_t>(minRaw);
        if (static_cast<float>(minInt) < minRaw) {
            ++minInt;
        }
        const uint32_t minAligned = BwAlignUpU32(minInt, align);

        const uint32_t maxAligned =
            (maxRaw > 0.0f) ? BwAlignDownU32(static_cast<uint32_t>(maxRaw), align) : 0U;

        range.minBytes = minAligned;
        range.maxBytes = maxAligned;
        if (minAligned <= maxAligned) {
            const uint32_t mid = minAligned + ((maxAligned - minAligned) / 2U);
            range.recommendedBytes = BwAlignDownU32(mid, align);
            if (range.recommendedBytes < minAligned) {
                range.recommendedBytes = minAligned;
            }
            range.feasible = true;
        } else {
            // 上下界无交集：明确标记 feasible=false，回退值优先满足软件开销下界
            range.recommendedBytes = minAligned;
            range.feasible = false;
        }
        return range;
    }

    // 第三层：策略 2 理论搜索起点（由稳态队列公式 g = targetGBps * rttNs / queueDepth 反推）；
    // 返回 0 表示目标带宽已超出小包自限速理论区间。
    TILEXR_BW_INLINE static uint32_t SelectGranularitySliceBytes(
        float targetGBps,
        bool isAic,
        uint32_t overrideSliceBytes,
        const BwHardwareProfile& profile)
    {
        if (overrideSliceBytes > 0U) {
            return BwAlignUp512(overrideSliceBytes);
        }
        const uint32_t queueDepth = isAic ? profile.aicQueueDepth : profile.aivQueueDepth;
        if (queueDepth == 0U || profile.rttNs <= 0.0f) {
            return 0U;
        }
        const float rawBytes = (targetGBps * profile.rttNs) / static_cast<float>(queueDepth);
        if (rawBytes <= 0.0f) {
            return BW_MIN_SLICE_BYTES;
        }
        const uint32_t slice = BwAlignUp512(static_cast<uint32_t>(rawBytes + 0.5f));
        const float estCapGBps =
            (static_cast<float>(queueDepth) * static_cast<float>(slice)) / profile.rttNs;
        if (slice > profile.maxGranSliceBytes || estCapGBps >= profile.readMaxGBps) {
            return 0U;
        }
        return slice;
    }

    // 节拍控速切片选择：显式指定 overrideSliceBytes 时直接对齐使用，否则按第二层约束区间推导
    TILEXR_BW_INLINE static uint32_t SelectPacedSliceBytes(
        float targetGBps,
        uint32_t overrideSliceBytes = 0U,
        const BwPacingConstraints& constraints = BwPacingConstraints::Default())
    {
        if (overrideSliceBytes > 0U) {
            const uint32_t align = (constraints.alignBytes == 0U)
                ? BW_MIN_SLICE_BYTES
                : BwAlignUpU32(constraints.alignBytes, BW_UB_ALIGN_BYTES);
            return BwAlignUpU32(overrideSliceBytes, align);
        }
        return ComputePacedSliceRange(targetGBps, constraints).recommendedBytes;
    }

    // 构造单子核限速配置（十进制 GB/s）；HYBRID_PACED 仅依赖 targetGBps、timerFreqGHz 与性能约束
    TILEXR_BW_INLINE static BwLimiterConfig MakeSingleCoreConfigGB(
        float targetGBps,
        bool isAic = false,
        BwControlMode mode = BwControlMode::HYBRID_PACED,
        uint32_t overrideSliceBytes = 0U,
        const BwPacingConstraints& constraints = BwPacingConstraints::Default(),
        const BwHardwareProfile& profile = BwHardwareProfile::Ascend950DT())
    {
        if (mode == BwControlMode::BYPASS || targetGBps <= 0.0f) {
            return MakeBypass();
        }

        if (mode == BwControlMode::GRANULARITY_ONLY) {
            const uint32_t slice =
                SelectGranularitySliceBytes(targetGBps, isAic, overrideSliceBytes, profile);
            if (slice == 0U) {
                return MakeBypass();
            }
            BwLimiterConfig cfg {};
            cfg.ticksPerByteQ16 = 0U;
            cfg.sliceBytes = slice;
            cfg.maxBurstTicks = 0U;
            cfg.mode = static_cast<uint8_t>(BwControlMode::GRANULARITY_ONLY);
            return cfg;
        }

        const uint32_t slice = SelectPacedSliceBytes(targetGBps, overrideSliceBytes, constraints);
        const float timerFreqGHz =
            (profile.timerFreqGHz > 0.0f) ? profile.timerFreqGHz : BW_DEFAULT_TIMER_FREQ_GHZ;
        const float tpbQ16Float = (timerFreqGHz / targetGBps) * 65536.0f;
        const uint32_t tpbQ16 = (tpbQ16Float < 1.0f) ? 1U : static_cast<uint32_t>(tpbQ16Float + 0.5f);
        const uint32_t maxBurst = BwCalcMaxBurstTicks(slice, tpbQ16);

        BwLimiterConfig cfg {};
        cfg.ticksPerByteQ16 = tpbQ16;
        cfg.sliceBytes = slice;
        cfg.maxBurstTicks = maxBurst;
        cfg.mode = static_cast<uint8_t>(BwControlMode::HYBRID_PACED);
        return cfg;
    }

    // 构造单子核限速配置（二进制 GiB/s，与 msprof 口径一致）
    TILEXR_BW_INLINE static BwLimiterConfig MakeSingleCoreConfigGiB(
        float targetGiBps,
        bool isAic = false,
        BwControlMode mode = BwControlMode::HYBRID_PACED,
        uint32_t overrideSliceBytes = 0U,
        const BwPacingConstraints& constraints = BwPacingConstraints::Default(),
        const BwHardwareProfile& profile = BwHardwareProfile::Ascend950DT())
    {
        return MakeSingleCoreConfigGB(
            targetGiBps * BW_GIB_TO_GB_F, isAic, mode, overrideSliceBytes, constraints, profile);
    }

    // 第三层：基于离线实测分布决策策略 2，否则自动回退到策略 3（HYBRID_PACED）
    // 启用策略 2 须同时满足：
    // 1. 场景五元组完全匹配；
    // 2. 实测分布上下界 [p05GBps, p95GBps] 全部落在 targetGBps * [1 - maxRelError, 1 + maxRelError] 内；
    // 3. 端到端算子耗时严格优于同场景策略 3（kernelLatencyUs < pacedKernelLatencyUs）。
    TILEXR_BW_INLINE static BwLimiterConfig SelectConfigWithCalibrationGB(
        float targetGBps,
        float maxRelError,
        const BwCalibrationScenario& scenario,
        const BwGranularityEntry* entries,
        uint32_t entryCount,
        const BwPacingConstraints& constraints = BwPacingConstraints::Default(),
        const BwHardwareProfile& profile = BwHardwareProfile::Ascend950DT())
    {
        const bool isAic = (scenario.subject == BwSubject::AIC);
        if (targetGBps <= 0.0f) {
            return MakeBypass();
        }
        if (entries != nullptr && entryCount > 0U && maxRelError >= 0.0f) {
            const float loGBps = targetGBps * (1.0f - maxRelError);
            const float hiGBps = targetGBps * (1.0f + maxRelError);
            const uint32_t hintSlice =
                SelectGranularitySliceBytes(targetGBps, isAic, 0U, profile);

            bool found = false;
            uint32_t bestSlice = 0U;
            float bestLatencyUs = 0.0f;
            float bestMedianErr = 0.0f;
            uint32_t bestHintDist = 0U;

            for (uint32_t i = 0U; i < entryCount; ++i) {
                const BwGranularityEntry& e = entries[i];
                if (e.sliceBytes == 0U ||
                    e.subject != static_cast<uint8_t>(scenario.subject) ||
                    e.channel != static_cast<uint8_t>(scenario.channel) ||
                    e.medium != static_cast<uint8_t>(scenario.medium) ||
                    e.concurrency != static_cast<uint8_t>(scenario.concurrency) ||
                    e.pattern != static_cast<uint8_t>(scenario.pattern)) {
                    continue;
                }
                if (e.p05GBps <= 0.0f || e.p05GBps > e.p95GBps ||
                    e.p05GBps < loGBps || e.p95GBps > hiGBps) {
                    continue;
                }
                if (e.kernelLatencyUs <= 0.0f ||
                    e.pacedKernelLatencyUs <= 0.0f ||
                    e.kernelLatencyUs >= e.pacedKernelLatencyUs) {
                    continue;
                }

                const float medErr = (e.medianGBps >= targetGBps)
                    ? (e.medianGBps - targetGBps)
                    : (targetGBps - e.medianGBps);
                const uint32_t hintDist = (hintSlice == 0U)
                    ? 0U
                    : ((e.sliceBytes >= hintSlice) ? (e.sliceBytes - hintSlice) : (hintSlice - e.sliceBytes));

                const bool better = !found ||
                    (e.kernelLatencyUs < bestLatencyUs) ||
                    (e.kernelLatencyUs == bestLatencyUs && medErr < bestMedianErr) ||
                    (e.kernelLatencyUs == bestLatencyUs && medErr == bestMedianErr && hintDist < bestHintDist);
                if (better) {
                    found = true;
                    bestSlice = e.sliceBytes;
                    bestLatencyUs = e.kernelLatencyUs;
                    bestMedianErr = medErr;
                    bestHintDist = hintDist;
                }
            }

            if (found) {
                BwLimiterConfig cfg {};
                cfg.ticksPerByteQ16 = 0U;
                cfg.sliceBytes = BwAlignUpU32(bestSlice, BW_UB_ALIGN_BYTES);
                cfg.maxBurstTicks = 0U;
                cfg.mode = static_cast<uint8_t>(BwControlMode::GRANULARITY_ONLY);
                return cfg;
            }
        }

        // 未找到满足分布误差与端到端收益条件的拆包档位，自动回退到策略 3（HYBRID_PACED）
        return MakeSingleCoreConfigGB(
            targetGBps, isAic, BwControlMode::HYBRID_PACED, 0U, constraints, profile);
    }

    // 第一层：严格限速规划快捷入口（零硬件经验参数依赖，仅需目标带宽、时钟频率与性能约束）
    TILEXR_BW_INLINE static CoreBwPlan MakeStrictPlanGB(
        float aicTargetGBps,
        float aiv0TargetGBps,
        float aiv1TargetGBps = 0.0f,
        uint32_t overrideSliceBytes = 0U,
        const BwPacingConstraints& constraints = BwPacingConstraints::Default(),
        float timerFreqGHz = BW_DEFAULT_TIMER_FREQ_GHZ)
    {
        BwHardwareProfile clockOnly {};
        clockOnly.timerFreqGHz = (timerFreqGHz > 0.0f) ? timerFreqGHz : BW_DEFAULT_TIMER_FREQ_GHZ;

        CoreBwPlan plan {MakeBypass(), MakeBypass(), MakeBypass(), MakeBypass()};
        if (aicTargetGBps > 0.0f) {
            plan.aicCfg = MakeSingleCoreConfigGB(
                aicTargetGBps, true, BwControlMode::HYBRID_PACED,
                overrideSliceBytes, constraints, clockOnly);
        }
        if (aiv0TargetGBps > 0.0f) {
            plan.aiv0Cfg = MakeSingleCoreConfigGB(
                aiv0TargetGBps, false, BwControlMode::HYBRID_PACED,
                overrideSliceBytes, constraints, clockOnly);
        }
        if (aiv1TargetGBps > 0.0f) {
            plan.aiv1Cfg = MakeSingleCoreConfigGB(
                aiv1TargetGBps, false, BwControlMode::HYBRID_PACED,
                overrideSliceBytes, constraints, clockOnly);
        } else {
            plan.aiv1Cfg = plan.aiv0Cfg;
        }
        plan.aivCfg = plan.aiv0Cfg;
        return plan;
    }

    // 统一同核多路规划（1 AIC + 1~2 AIV 独立配额，十进制 GB/s）：
    // - STRICT_CAP（默认）：各活跃核严格按各自目标限速，不依赖 BIU 上限/RTT/自然仲裁权重；
    // - WORK_CONSERVING：基于硬件 Profile 执行最多 3 轮迭代加权水填充，允许最后未超配核 BYPASS 吃满剩余带宽。
    TILEXR_BW_INLINE static CoreBwPlan Make3WayPlanGB(
        float aicTargetGBps,
        float aiv0TargetGBps,
        float aiv1TargetGBps,
        BwChannel channel = BwChannel::READ,
        bool aicIsNd2Nz = false,
        BwControlMode mode = BwControlMode::HYBRID_PACED,
        uint32_t overrideSliceBytes = 0U,
        BwAllocationPolicy policy = BwAllocationPolicy::STRICT_CAP,
        const BwPacingConstraints& constraints = BwPacingConstraints::Default(),
        const BwHardwareProfile& profile = BwHardwareProfile::Ascend950DT())
    {
        CoreBwPlan plan {MakeBypass(), MakeBypass(), MakeBypass(), MakeBypass()};
        if (mode == BwControlMode::BYPASS) {
            return plan;
        }

        const float rawTargets[3] = {aicTargetGBps, aiv0TargetGBps, aiv1TargetGBps};
        const bool isAic[3] = {true, false, false};
        const bool active[3] = {rawTargets[0] > 0.0f, rawTargets[1] > 0.0f, rawTargets[2] > 0.0f};

        if (policy == BwAllocationPolicy::STRICT_CAP) {
            BwLimiterConfig cfgs[3] = {MakeBypass(), MakeBypass(), MakeBypass()};
            for (int i = 0; i < 3; ++i) {
                if (active[i]) {
                    cfgs[i] = MakeSingleCoreConfigGB(
                        rawTargets[i], isAic[i], mode, overrideSliceBytes, constraints, profile);
                }
            }
            plan.aicCfg = cfgs[0];
            plan.aiv0Cfg = cfgs[1];
            plan.aiv1Cfg = cfgs[2];
            plan.aivCfg = cfgs[1];
            return plan;
        }

        const float bmax = profile.ChannelMaxGBps(channel);
        const uint32_t activeAivCount =
            (active[1] ? 1U : 0U) + (active[2] ? 1U : 0U);
        const float aivWeight = profile.AivNaturalWeight(channel, activeAivCount, aicIsNd2Nz);
        const float weights[3] = {1.0f, aivWeight, aivWeight};

        const float reqSum = (active[0] ? rawTargets[0] : 0.0f) +
                             (active[1] ? rawTargets[1] : 0.0f) +
                             (active[2] ? rawTargets[2] : 0.0f);
        // WORK_CONSERVING 下若总需求超上限，按需求比例等比缩放到 bmax 以保持各核配比一致
        const float scale = (reqSum > bmax && reqSum > 0.0f) ? (bmax / reqSum) : 1.0f;
        const float targets[3] = {
            rawTargets[0] * scale, rawTargets[1] * scale, rawTargets[2] * scale};

        bool capped[3] = {false, false, false};
        float remBw = bmax;
        // 最多 3 轮迭代加权水填充：每轮基于一致的 (roundRemBw, wSum) 快照判断超配核，
        // 当仅剩 1 个未限速核时停止封顶，允许该核 BYPASS 吃满剩余带宽。
        for (int round = 0; round < 3; ++round) {
            float wSum = 0.0f;
            int uncappedCount = 0;
            for (int i = 0; i < 3; ++i) {
                if (active[i] && !capped[i]) {
                    wSum += weights[i];
                    ++uncappedCount;
                }
            }
            if (uncappedCount <= 1 || wSum <= 0.0f) {
                break;
            }

            const float roundRemBw = remBw;
            bool newlyCapped = false;
            for (int i = 0; i < 3; ++i) {
                if (active[i] && !capped[i]) {
                    const float natShare = roundRemBw * (weights[i] / wSum);
                    if (natShare > targets[i] + profile.capSlackGBps) {
                        capped[i] = true;
                        remBw -= targets[i];
                        newlyCapped = true;
                    }
                }
            }
            if (!newlyCapped) {
                break;
            }
        }

        BwLimiterConfig cfgs[3] = {MakeBypass(), MakeBypass(), MakeBypass()};
        for (int i = 0; i < 3; ++i) {
            if (capped[i]) {
                const float capBw = (targets[i] > 0.5f) ? targets[i] : 0.5f;
                cfgs[i] = MakeSingleCoreConfigGB(
                    capBw, isAic[i], mode, overrideSliceBytes, constraints, profile);
            }
        }
        plan.aicCfg = cfgs[0];
        plan.aiv0Cfg = cfgs[1];
        plan.aiv1Cfg = cfgs[2];
        plan.aivCfg = cfgs[1];
        return plan;
    }

    // 规划 1 AIC + 1~2 AIV 对称目标配额（十进制 GB/s），直接复用三路规划器
    TILEXR_BW_INLINE static CoreBwPlan MakePlanGB(
        float aicTargetGBps,
        float aivTotalTargetGBps,
        BwChannel channel = BwChannel::READ,
        uint32_t activeAivPerAic = 1U,
        bool aicIsNd2Nz = false,
        BwControlMode mode = BwControlMode::HYBRID_PACED,
        uint32_t overrideSliceBytes = 0U,
        BwAllocationPolicy policy = BwAllocationPolicy::STRICT_CAP,
        const BwPacingConstraints& constraints = BwPacingConstraints::Default(),
        const BwHardwareProfile& profile = BwHardwareProfile::Ascend950DT())
    {
        if (activeAivPerAic <= 1U) {
            CoreBwPlan plan = Make3WayPlanGB(
                aicTargetGBps, aivTotalTargetGBps, 0.0f,
                channel, aicIsNd2Nz, mode, overrideSliceBytes, policy, constraints, profile);
            plan.aiv1Cfg = plan.aiv0Cfg;
            return plan;
        }
        const float perAiv = aivTotalTargetGBps / static_cast<float>(activeAivPerAic);
        return Make3WayPlanGB(
            aicTargetGBps, perAiv, perAiv,
            channel, aicIsNd2Nz, mode, overrideSliceBytes, policy, constraints, profile);
    }

    TILEXR_BW_INLINE static CoreBwPlan MakePlanGiB(
        float aicTargetGiBps,
        float aivTotalTargetGiBps,
        BwChannel channel = BwChannel::READ,
        uint32_t activeAivPerAic = 1U,
        bool aicIsNd2Nz = false,
        BwControlMode mode = BwControlMode::HYBRID_PACED,
        uint32_t overrideSliceBytes = 0U,
        BwAllocationPolicy policy = BwAllocationPolicy::STRICT_CAP,
        const BwPacingConstraints& constraints = BwPacingConstraints::Default(),
        const BwHardwareProfile& profile = BwHardwareProfile::Ascend950DT())
    {
        return MakePlanGB(
            aicTargetGiBps * BW_GIB_TO_GB_F,
            aivTotalTargetGiBps * BW_GIB_TO_GB_F,
            channel,
            activeAivPerAic,
            aicIsNd2Nz,
            mode,
            overrideSliceBytes,
            policy,
            constraints,
            profile);
    }

    TILEXR_BW_INLINE static CoreBwPlan Make3WayPlanGiB(
        float aicTargetGiBps,
        float aiv0TargetGiBps,
        float aiv1TargetGiBps,
        BwChannel channel = BwChannel::READ,
        bool aicIsNd2Nz = false,
        BwControlMode mode = BwControlMode::HYBRID_PACED,
        uint32_t overrideSliceBytes = 0U,
        BwAllocationPolicy policy = BwAllocationPolicy::STRICT_CAP,
        const BwPacingConstraints& constraints = BwPacingConstraints::Default(),
        const BwHardwareProfile& profile = BwHardwareProfile::Ascend950DT())
    {
        return Make3WayPlanGB(
            aicTargetGiBps * BW_GIB_TO_GB_F,
            aiv0TargetGiBps * BW_GIB_TO_GB_F,
            aiv1TargetGiBps * BW_GIB_TO_GB_F,
            channel,
            aicIsNd2Nz,
            mode,
            overrideSliceBytes,
            policy,
            constraints,
            profile);
    }
};

// 编译期零开销直通标签：传入 NoOpBwLimiter 时经标签派发直接调用原生搬运接口
struct NoOpBwLimiter {
    TILEXR_BW_INLINE void Init(const BwLimiterConfig&) {}
    TILEXR_BW_INLINE void InitGB(
        float, bool = false, BwControlMode = BwControlMode::BYPASS, uint32_t = 0U,
        const BwPacingConstraints& = BwPacingConstraints::Default(),
        const BwHardwareProfile& = BwHardwareProfile::Ascend950DT()) {}
    TILEXR_BW_INLINE void InitGiB(
        float, bool = false, BwControlMode = BwControlMode::BYPASS, uint32_t = 0U,
        const BwPacingConstraints& = BwPacingConstraints::Default(),
        const BwHardwareProfile& = BwHardwareProfile::Ascend950DT()) {}
    TILEXR_BW_INLINE void ResetClock() {}
    TILEXR_BW_INLINE void Acquire(uint32_t) {}
    TILEXR_BW_INLINE void Charge(uint32_t) {}
    TILEXR_BW_INLINE bool IsBypass() const { return true; }
    TILEXR_BW_INLINE uint32_t SliceBytes() const { return 0U; }
};

#if TILEXR_ASCENDC_AICORE_COMPILE

// 核内跨调用有状态带宽控流器：同一核的读通道与写通道应各自持有独立实例
class BwLimiter {
public:
    __aicore__ inline BwLimiter() : cfg_ {}, baseTick_(0ULL), nextRelQ16_(0ULL), pendingBytes_(0U) {}

    __aicore__ inline void Init(const BwLimiterConfig& cfg)
    {
        cfg_ = cfg;
        baseTick_ = static_cast<uint64_t>(AscendC::GetSystemCycle());
        nextRelQ16_ = 0ULL;
        pendingBytes_ = 0U;
    }

    // 纯 Device 侧初始化入口（十进制 GB/s），无需 Host 参与
    __aicore__ inline void InitGB(
        float targetGBps,
        bool isAic = false,
        BwControlMode mode = BwControlMode::HYBRID_PACED,
        uint32_t overrideSliceBytes = 0U,
        const BwPacingConstraints& constraints = BwPacingConstraints::Default(),
        const BwHardwareProfile& profile = BwHardwareProfile::Ascend950DT())
    {
        Init(CoreBwPlan::MakeSingleCoreConfigGB(
            targetGBps, isAic, mode, overrideSliceBytes, constraints, profile));
    }

    // 纯 Device 侧初始化入口（二进制 GiB/s，与 msprof 口径一致），无需 Host 参与
    __aicore__ inline void InitGiB(
        float targetGiBps,
        bool isAic = false,
        BwControlMode mode = BwControlMode::HYBRID_PACED,
        uint32_t overrideSliceBytes = 0U,
        const BwPacingConstraints& constraints = BwPacingConstraints::Default(),
        const BwHardwareProfile& profile = BwHardwareProfile::Ascend950DT())
    {
        Init(CoreBwPlan::MakeSingleCoreConfigGiB(
            targetGiBps, isAic, mode, overrideSliceBytes, constraints, profile));
    }

    __aicore__ inline void ResetClock()
    {
        baseTick_ = static_cast<uint64_t>(AscendC::GetSystemCycle());
        nextRelQ16_ = 0ULL;
        pendingBytes_ = 0U;
    }

    // 运行期动态调整速率（预留给闭环比例反馈调用）：
    // 1. 调速前先按旧速率结清已下发但尚未计时的 pendingBytes_；
    // 2. 更新每字节耗时并按当前 sliceBytes 同步重算 maxBurstTicks，避免提速后突发窗口残留过大。
    __aicore__ inline void UpdateRateQ16(uint32_t newTicksPerByteQ16)
    {
        if (pendingBytes_ > 0U) {
            Charge(pendingBytes_);
            pendingBytes_ = 0U;
        }
        cfg_.ticksPerByteQ16 = newTicksPerByteQ16;
        cfg_.maxBurstTicks = BwCalcMaxBurstTicks(cfg_.sliceBytes, newTicksPerByteQ16);
    }

    __aicore__ inline bool IsBypass() const
    {
        return cfg_.mode == static_cast<uint8_t>(BwControlMode::BYPASS) || cfg_.sliceBytes == 0U;
    }

    __aicore__ inline uint32_t SliceBytes() const { return cfg_.sliceBytes; }

    __aicore__ inline uint32_t MaxBurstTicks() const { return cfg_.maxBurstTicks; }

    __aicore__ inline BwControlMode Mode() const { return static_cast<BwControlMode>(cfg_.mode); }

    // 混调记账：同核同方向存在未封装的原生搬运调用时，补记已发射字节数以保持总速率准确
    __aicore__ inline void Charge(uint32_t bytes)
    {
        if (cfg_.mode != static_cast<uint8_t>(BwControlMode::HYBRID_PACED) ||
            cfg_.ticksPerByteQ16 == 0U) {
            return;
        }
        nextRelQ16_ += static_cast<uint64_t>(bytes) * static_cast<uint64_t>(cfg_.ticksPerByteQ16);
    }

    // 在下发一个子切片前获取时间预算：
    // 1. 单笔小于 sliceBytes 时先累积至 pendingBytes_，凑满后再读时钟以消除小块轮询开销；
    // 2. 使用相对时间 elapsed 防止 64 位绝对时间戳左移溢出；
    // 3. 若因计算/同步落后过多，将追赶窗口钳位在 maxBurstTicks 内，防止恢复瞬间放出洪峰。
    __aicore__ inline void Acquire(uint32_t bytes)
    {
        if (cfg_.mode != static_cast<uint8_t>(BwControlMode::HYBRID_PACED) ||
            cfg_.ticksPerByteQ16 == 0U) {
            return;
        }
        const uint32_t totalBytes = pendingBytes_ + bytes;
        if (totalBytes < cfg_.sliceBytes) {
            pendingBytes_ = totalBytes;
            return;
        }
        pendingBytes_ = 0U;

        uint64_t elapsed = static_cast<uint64_t>(AscendC::GetSystemCycle()) - baseTick_;
        const uint64_t release = nextRelQ16_ >> 16;
        while (elapsed < release) {
            elapsed = static_cast<uint64_t>(AscendC::GetSystemCycle()) - baseTick_;
        }

        const uint64_t costQ16 =
            static_cast<uint64_t>(totalBytes) * static_cast<uint64_t>(cfg_.ticksPerByteQ16);
        const uint64_t maxLagQ16 = static_cast<uint64_t>(cfg_.maxBurstTicks) << 16;
        const uint64_t elapsedQ16 = elapsed << 16;
        if (elapsedQ16 > nextRelQ16_ + maxLagQ16) {
            nextRelQ16_ = elapsedQ16 + costQ16;
        } else {
            nextRelQ16_ += costQ16;
        }
    }

private:
    BwLimiterConfig cfg_;
    uint64_t baseTick_;
    uint64_t nextRelQ16_;
    uint32_t pendingBytes_;
};

namespace BwDetail {

struct NoOpTag {};
struct ActiveTag {};

__aicore__ inline NoOpTag LimiterTag(const NoOpBwLimiter&) { return NoOpTag {}; }
__aicore__ inline ActiveTag LimiterTag(const BwLimiter&) { return ActiveTag {}; }

// 1D GM <-> UB 通用实现
template <typename T, typename DstTensor, typename SrcTensor>
__aicore__ inline void DataCopy1DImpl(
    NoOpTag, NoOpBwLimiter&, const DstTensor& dst,
    const SrcTensor& src, uint32_t calCount)
{
    AscendC::DataCopy(dst, src, calCount);
}

template <typename T, typename DstTensor, typename SrcTensor>
__aicore__ inline void DataCopy1DImpl(
    ActiveTag, BwLimiter& lim, const DstTensor& dst,
    const SrcTensor& src, uint32_t calCount)
{
    if (lim.IsBypass() || calCount == 0U) {
        AscendC::DataCopy(dst, src, calCount);
        return;
    }
    const uint32_t sliceBytes = lim.SliceBytes();
    const uint32_t minElems =
        (BW_UB_ALIGN_BYTES / sizeof(T) > 0U) ? (BW_UB_ALIGN_BYTES / sizeof(T)) : 1U;
    uint32_t sliceElems = sliceBytes / static_cast<uint32_t>(sizeof(T));
    if (sliceElems < minElems) {
        sliceElems = minElems;
    }
    sliceElems = (sliceElems / minElems) * minElems;

    for (uint32_t off = 0U; off < calCount; off += sliceElems) {
        const uint32_t cur = (off + sliceElems <= calCount) ? sliceElems : (calCount - off);
        lim.Acquire(cur * static_cast<uint32_t>(sizeof(T)));
        AscendC::DataCopy(dst[off], src[off], cur);
    }
}

// 2D DataCopyParams GM <-> UB 通用实现
template <typename T, typename DstTensor, typename SrcTensor>
__aicore__ inline void DataCopy2DImpl(
    NoOpTag, NoOpBwLimiter&, const DstTensor& dst,
    const SrcTensor& src, const AscendC::DataCopyParams& params)
{
    AscendC::DataCopy(dst, src, params);
}

template <typename T, typename DstTensor, typename SrcTensor>
__aicore__ inline void DataCopy2DImpl(
    ActiveTag, BwLimiter& lim, const DstTensor& dst,
    const SrcTensor& src, const AscendC::DataCopyParams& params)
{
    if (lim.IsBypass() || params.blockCount == 0U || params.blockLen == 0U) {
        AscendC::DataCopy(dst, src, params);
        return;
    }

    const uint32_t sliceBytes = lim.SliceBytes();
    const uint32_t blockBytes = static_cast<uint32_t>(params.blockLen) * BW_UB_ALIGN_BYTES;
    const uint64_t srcRowElems =
        (static_cast<uint64_t>(params.blockLen) + params.srcStride) * BW_UB_ALIGN_BYTES / sizeof(T);
    const uint64_t dstRowElems =
        (static_cast<uint64_t>(params.blockLen) + params.dstStride) * BW_UB_ALIGN_BYTES / sizeof(T);

    if (params.blockCount > 1U && blockBytes <= sliceBytes) {
        const uint32_t rowsStep = (sliceBytes / blockBytes > 0U) ? (sliceBytes / blockBytes) : 1U;
        for (uint32_t r = 0U; r < params.blockCount; r += rowsStep) {
            const uint16_t curRows = static_cast<uint16_t>(
                (r + rowsStep <= params.blockCount) ? rowsStep : (params.blockCount - r));
            lim.Acquire(static_cast<uint32_t>(curRows) * blockBytes);
            AscendC::DataCopyParams subParams(
                curRows, params.blockLen, params.srcStride, params.dstStride);
            AscendC::DataCopy(dst[static_cast<uint64_t>(r) * dstRowElems],
                              src[static_cast<uint64_t>(r) * srcRowElems],
                              subParams);
        }
    } else {
        const uint32_t sliceBlocks =
            (sliceBytes / BW_UB_ALIGN_BYTES > 0U) ? (sliceBytes / BW_UB_ALIGN_BYTES) : 1U;
        const uint32_t blockElems = BW_UB_ALIGN_BYTES / static_cast<uint32_t>(sizeof(T));
        for (uint32_t r = 0U; r < params.blockCount; ++r) {
            const uint64_t srcBase = static_cast<uint64_t>(r) * srcRowElems;
            const uint64_t dstBase = static_cast<uint64_t>(r) * dstRowElems;
            for (uint32_t b = 0U; b < params.blockLen; b += sliceBlocks) {
                const uint16_t curBlocks = static_cast<uint16_t>(
                    (b + sliceBlocks <= params.blockLen) ? sliceBlocks : (params.blockLen - b));
                lim.Acquire(static_cast<uint32_t>(curBlocks) * BW_UB_ALIGN_BYTES);
                AscendC::DataCopyParams subParams(1U, curBlocks, 0U, 0U);
                AscendC::DataCopy(dst[dstBase + static_cast<uint64_t>(b) * blockElems],
                                  src[srcBase + static_cast<uint64_t>(b) * blockElems],
                                  subParams);
            }
        }
    }
}

// DataCopyPad GM -> UB
template <typename T>
__aicore__ inline void DataCopyPadGm2UbImpl(
    NoOpTag, NoOpBwLimiter&, const AscendC::LocalTensor<T>& dst,
    const AscendC::GlobalTensor<T>& src,
    const AscendC::DataCopyExtParams& copyParams,
    const AscendC::DataCopyPadExtParams<T>& padParams)
{
    AscendC::DataCopyPad(dst, src, copyParams, padParams);
}

template <typename T>
__aicore__ inline void DataCopyPadGm2UbImpl(
    ActiveTag, BwLimiter& lim, const AscendC::LocalTensor<T>& dst,
    const AscendC::GlobalTensor<T>& src,
    const AscendC::DataCopyExtParams& copyParams,
    const AscendC::DataCopyPadExtParams<T>& padParams)
{
    if (lim.IsBypass() || copyParams.blockCount == 0U || copyParams.blockLen == 0U) {
        AscendC::DataCopyPad(dst, src, copyParams, padParams);
        return;
    }

    // 负 stride 或非元素对齐字节步长安全回退到整块控流
    if (copyParams.srcStride < 0 || copyParams.dstStride < 0) {
        lim.Acquire(static_cast<uint32_t>(copyParams.blockCount) * copyParams.blockLen);
        AscendC::DataCopyPad(dst, src, copyParams, padParams);
        return;
    }

    // Ascend C 中 isPad=false 仅控制是否写入 paddingValue，leftPadding / rightPadding 仍占位生效
    const uint64_t gmRowBytes =
        static_cast<uint64_t>(copyParams.blockLen) + static_cast<uint64_t>(copyParams.srcStride);
    const uint64_t leftPadBytes = static_cast<uint64_t>(padParams.leftPadding) * sizeof(T);
    const uint64_t rightPadBytes = static_cast<uint64_t>(padParams.rightPadding) * sizeof(T);
    const uint64_t ubRowBytes =
        BwAlignUp64(leftPadBytes + copyParams.blockLen + rightPadBytes, BW_UB_ALIGN_BYTES) +
        static_cast<uint64_t>(copyParams.dstStride) * BW_UB_ALIGN_BYTES;

    if ((gmRowBytes % sizeof(T)) != 0ULL || (ubRowBytes % sizeof(T)) != 0ULL) {
        lim.Acquire(static_cast<uint32_t>(copyParams.blockCount) * copyParams.blockLen);
        AscendC::DataCopyPad(dst, src, copyParams, padParams);
        return;
    }

    const uint64_t gmRowElems = gmRowBytes / sizeof(T);
    const uint64_t ubRowElems = ubRowBytes / sizeof(T);
    const uint32_t sliceBytes = lim.SliceBytes();

    if (copyParams.blockCount > 1U && copyParams.blockLen <= sliceBytes) {
        // 按整行块分批，100% 保留 stride 与 left/rightPadding 语义
        const uint32_t rowsStep = (sliceBytes / copyParams.blockLen > 0U) ? (sliceBytes / copyParams.blockLen) : 1U;
        for (uint32_t r = 0U; r < copyParams.blockCount; r += rowsStep) {
            const uint16_t curRows = static_cast<uint16_t>(
                (r + rowsStep <= copyParams.blockCount) ? rowsStep : (copyParams.blockCount - r));
            lim.Acquire(static_cast<uint32_t>(curRows) * copyParams.blockLen);
            AscendC::DataCopyExtParams subCopy = copyParams;
            subCopy.blockCount = curRows;
            AscendC::DataCopyPad(dst[static_cast<uint64_t>(r) * ubRowElems],
                                 src[static_cast<uint64_t>(r) * gmRowElems],
                                 subCopy,
                                 padParams);
        }
        return;
    }

    // 超宽行切列保护：无论 isPad 真假，只要 leftPadding > 0，切列都会破坏后续切片 UB 偏移与 32B 对齐，回退按整行发
    const bool canSliceCols = (padParams.leftPadding == 0U) &&
                              ((sliceBytes % sizeof(T)) == 0U);
    if (!canSliceCols) {
        for (uint32_t r = 0U; r < copyParams.blockCount; ++r) {
            lim.Acquire(copyParams.blockLen);
            AscendC::DataCopyExtParams subCopy = copyParams;
            subCopy.blockCount = 1U;
            subCopy.srcStride = 0;
            subCopy.dstStride = 0;
            AscendC::DataCopyPad(dst[static_cast<uint64_t>(r) * ubRowElems],
                                 src[static_cast<uint64_t>(r) * gmRowElems],
                                 subCopy,
                                 padParams);
        }
        return;
    }

    // 无 leftPadding 时按 512B 对齐切列，仅末片透传 rightPadding
    AscendC::DataCopyPadExtParams<T> midPad = padParams;
    midPad.isPad = false;
    midPad.leftPadding = 0U;
    midPad.rightPadding = 0U;

    AscendC::DataCopyPadExtParams<T> tailPad = padParams;
    tailPad.leftPadding = 0U;

    for (uint32_t r = 0U; r < copyParams.blockCount; ++r) {
        const uint64_t srcBase = static_cast<uint64_t>(r) * gmRowElems;
        const uint64_t dstBase = static_cast<uint64_t>(r) * ubRowElems;
        for (uint32_t off = 0U; off < copyParams.blockLen; off += sliceBytes) {
            const uint32_t cur =
                (off + sliceBytes <= copyParams.blockLen) ? sliceBytes : (copyParams.blockLen - off);
            const bool isLast = (off + cur >= copyParams.blockLen);
            lim.Acquire(cur);
            AscendC::DataCopyExtParams subCopy = copyParams;
            subCopy.blockCount = 1U;
            subCopy.blockLen = cur;
            subCopy.srcStride = 0;
            subCopy.dstStride = 0;
            AscendC::DataCopyPad(dst[dstBase + off / sizeof(T)],
                                 src[srcBase + off / sizeof(T)],
                                 subCopy,
                                 isLast ? tailPad : midPad);
        }
    }
}

// DataCopyPad UB -> GM
template <typename T>
__aicore__ inline void DataCopyPadUb2GmImpl(
    NoOpTag, NoOpBwLimiter&, const AscendC::GlobalTensor<T>& dst,
    const AscendC::LocalTensor<T>& src,
    const AscendC::DataCopyExtParams& copyParams)
{
    AscendC::DataCopyPad(dst, src, copyParams);
}

template <typename T>
__aicore__ inline void DataCopyPadUb2GmImpl(
    ActiveTag, BwLimiter& lim, const AscendC::GlobalTensor<T>& dst,
    const AscendC::LocalTensor<T>& src,
    const AscendC::DataCopyExtParams& copyParams)
{
    if (lim.IsBypass() || copyParams.blockCount == 0U || copyParams.blockLen == 0U) {
        AscendC::DataCopyPad(dst, src, copyParams);
        return;
    }

    if (copyParams.srcStride < 0 || copyParams.dstStride < 0) {
        lim.Acquire(static_cast<uint32_t>(copyParams.blockCount) * copyParams.blockLen);
        AscendC::DataCopyPad(dst, src, copyParams);
        return;
    }

    const uint64_t ubRowBytes =
        BwAlignUp64(copyParams.blockLen, BW_UB_ALIGN_BYTES) +
        static_cast<uint64_t>(copyParams.srcStride) * BW_UB_ALIGN_BYTES;
    const uint64_t gmRowBytes =
        static_cast<uint64_t>(copyParams.blockLen) + static_cast<uint64_t>(copyParams.dstStride);

    if ((ubRowBytes % sizeof(T)) != 0ULL || (gmRowBytes % sizeof(T)) != 0ULL) {
        lim.Acquire(static_cast<uint32_t>(copyParams.blockCount) * copyParams.blockLen);
        AscendC::DataCopyPad(dst, src, copyParams);
        return;
    }

    const uint64_t ubRowElems = ubRowBytes / sizeof(T);
    const uint64_t gmRowElems = gmRowBytes / sizeof(T);
    const uint32_t sliceBytes = lim.SliceBytes();

    if (copyParams.blockCount > 1U && copyParams.blockLen <= sliceBytes) {
        const uint32_t rowsStep = (sliceBytes / copyParams.blockLen > 0U) ? (sliceBytes / copyParams.blockLen) : 1U;
        for (uint32_t r = 0U; r < copyParams.blockCount; r += rowsStep) {
            const uint16_t curRows = static_cast<uint16_t>(
                (r + rowsStep <= copyParams.blockCount) ? rowsStep : (copyParams.blockCount - r));
            lim.Acquire(static_cast<uint32_t>(curRows) * copyParams.blockLen);
            AscendC::DataCopyExtParams subCopy = copyParams;
            subCopy.blockCount = curRows;
            AscendC::DataCopyPad(dst[static_cast<uint64_t>(r) * gmRowElems],
                                 src[static_cast<uint64_t>(r) * ubRowElems],
                                 subCopy);
        }
        return;
    }

    for (uint32_t r = 0U; r < copyParams.blockCount; ++r) {
        const uint64_t srcBase = static_cast<uint64_t>(r) * ubRowElems;
        const uint64_t dstBase = static_cast<uint64_t>(r) * gmRowElems;
        for (uint32_t off = 0U; off < copyParams.blockLen; off += sliceBytes) {
            const uint32_t cur =
                (off + sliceBytes <= copyParams.blockLen) ? sliceBytes : (copyParams.blockLen - off);
            lim.Acquire(cur);
            AscendC::DataCopyExtParams subCopy = copyParams;
            subCopy.blockCount = 1U;
            subCopy.blockLen = cur;
            subCopy.srcStride = 0;
            subCopy.dstStride = 0;
            AscendC::DataCopyPad(dst[dstBase + off / sizeof(T)],
                                 src[srcBase + off / sizeof(T)],
                                 subCopy);
        }
    }
}

} // namespace BwDetail

// ============================================================================
// 公共 Device 侧首参限速搬运重载（与 AscendC::DataCopy / DataCopyPad 参数保持一致）
// 约束：不支持与 Ascend C 硬件 Loop Mode（SetLoopModePara）同时启用；若需使用
//       Loop Mode，请直接调用原生 AscendC 搬运并在外部按总搬运字节数调用 lim.Acquire / lim.Charge。
// ============================================================================

template <typename LimiterT, typename T>
__aicore__ inline void DataCopy(
    LimiterT& lim,
    const AscendC::LocalTensor<T>& dst,
    const AscendC::GlobalTensor<T>& src,
    uint32_t calCount)
{
    BwDetail::DataCopy1DImpl<T>(BwDetail::LimiterTag(lim), lim, dst, src, calCount);
}

template <typename LimiterT, typename T>
__aicore__ inline void DataCopy(
    LimiterT& lim,
    const AscendC::GlobalTensor<T>& dst,
    const AscendC::LocalTensor<T>& src,
    uint32_t calCount)
{
    BwDetail::DataCopy1DImpl<T>(BwDetail::LimiterTag(lim), lim, dst, src, calCount);
}

template <typename LimiterT, typename T>
__aicore__ inline void DataCopy(
    LimiterT& lim,
    const AscendC::LocalTensor<T>& dst,
    const AscendC::GlobalTensor<T>& src,
    const AscendC::DataCopyParams& params)
{
    BwDetail::DataCopy2DImpl<T>(BwDetail::LimiterTag(lim), lim, dst, src, params);
}

template <typename LimiterT, typename T>
__aicore__ inline void DataCopy(
    LimiterT& lim,
    const AscendC::GlobalTensor<T>& dst,
    const AscendC::LocalTensor<T>& src,
    const AscendC::DataCopyParams& params)
{
    BwDetail::DataCopy2DImpl<T>(BwDetail::LimiterTag(lim), lim, dst, src, params);
}

template <typename LimiterT, typename T>
__aicore__ inline void DataCopyPad(
    LimiterT& lim,
    const AscendC::LocalTensor<T>& dst,
    const AscendC::GlobalTensor<T>& src,
    const AscendC::DataCopyExtParams& copyParams,
    const AscendC::DataCopyPadExtParams<T>& padParams)
{
    BwDetail::DataCopyPadGm2UbImpl(BwDetail::LimiterTag(lim), lim, dst, src, copyParams, padParams);
}

template <typename LimiterT, typename T>
__aicore__ inline void DataCopyPad(
    LimiterT& lim,
    const AscendC::GlobalTensor<T>& dst,
    const AscendC::LocalTensor<T>& src,
    const AscendC::DataCopyExtParams& copyParams)
{
    BwDetail::DataCopyPadUb2GmImpl(BwDetail::LimiterTag(lim), lim, dst, src, copyParams);
}

#endif // TILEXR_ASCENDC_AICORE_COMPILE

} // namespace TileXR

#undef TILEXR_BW_INLINE

#endif // TILEXR_COMM_DEVICE_BW_LIMITER_H
