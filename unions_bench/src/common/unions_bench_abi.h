/*
 * Copyright (c) 2026 TileXR Project.
 *
 * 功能：定义 A5 Pod Unions 与带宽压测程序 Host/Device 共享 ABI、流表结构、时间戳记录与错误码。
 * 调用关系：Host 驱动（unions_bench_main.cpp）填充并下发至 GM，MEM 与 URMA 压测 kernel 读取执行并回写状态与时间戳。
 * 资源与生命周期：均为纯 POD 结构体，不持有任何显存或通信句柄；GM 缓冲由 Host 分配并在 stream 同步后释放。
 */
#ifndef TILEXR_UNIONS_BENCH_ABI_H
#define TILEXR_UNIONS_BENCH_ABI_H

#include <cstdint>
#include <tilexr/diagnostics/clock_model.h>

namespace TileXR {
namespace UnionsBench {

constexpr uint64_t kBenchMagic = UINT64_C(0x54585542554E494F); // "TXUBUNIO"
constexpr uint32_t kBenchAbiVersion = 1U;
constexpr uint32_t kMaxSendFlowsPerRank = 256U;
constexpr uint32_t kMaxRecvFlowsPerRank = 512U; // 支持多核/多QP独立接收槽，消除发端 SyncAll
constexpr uint32_t kFlagSlotStrideBytes = 64U; // 每条接收槽独占 64B CacheLine，避免伪共享
constexpr uint32_t kMaxBatchWqes = 16U;        // 单批连续 UB WQE 上限（16 * 64B = 1024B）
constexpr uint32_t kMaxSafeUdmaWqes = 12000U;  // 留足余量，严防触发 16384 CQ Wrap 边界

// 压测传输后端枚举
enum BenchBackend : uint32_t {
    kBackendMemMteWrite = 0U, // AIV 多缓冲 MTE / SIMT 写 peerMems[dst]（MEM 主路径）
    kBackendMemMteRead  = 1U, // AIV 多缓冲 MTE 读 peerMems[src]（MEM 对照路径）
    kBackendUrmaUdmaPut = 2U, // TileXR UDMA 批量 Put / ProfilePut（URMA 主路径）
    kBackendUrmaUdmaGet = 3U, // TileXR UDMA 批量 Get（URMA 对照路径）
};

// 拓扑层级标记
enum TrafficTier : uint32_t {
    kTierIntraBoxFm   = 0U, // 框内 FullMesh (L0)
    kTierIntraCabClos = 1U, // 柜内跨框 Clos (L1)
    kTierInterCabClos = 2U, // 跨柜 Clos (L2)
};

// 流量角色标记
enum FlowRole : uint32_t {
    kRoleMain   = 0U, // 主压测流
    kRoleVictim = 1U, // 受害者探测流（监测拥塞外溢）
};

// 物理平面标记
enum PlaneTag : uint32_t {
    kPlaneAuto  = 0U,
    kPlaneClos6 = 1U, // 6 口 EID 平面
    kPlaneClos2 = 2U, // 2 口 EID 平面
    kPlaneFm    = 3U, // 框内 FM 平面
};

// 发射节拍模式
enum PacingMode : uint32_t {
    kPacingContinuous   = 0U, // 背靠背持续流，不插 SleepUntilTick
    kPacingAlignedBurst = 1U, // 每轮使用 TileXRClockSleepUntilTick 亚微秒齐射
};

// Kernel 执行返回状态码
enum BenchStatusCode : uint32_t {
    kBenchOk               = 0U,
    kBenchErrInvalidConfig = 1U,
    kBenchErrPeerMemNull   = 2U,
    kBenchErrUdmaNotReady  = 3U,
    kBenchErrPostFailed    = 4U,
    kBenchErrQuietFailed   = 5U,
    kBenchErrRecvTimeout   = 6U,
    kBenchErrClockFailed   = 7U,
    kBenchErrCqWrapGuard   = 8U,
    kBenchErrOutOfRange    = 9U,
};

// 单条发送流描述（128 字节固定布局，Host/Device 严格一致）
struct alignas(64) SendFlowEntry {
    int32_t  dstRank;        // 目标逻辑 rank
    uint32_t tier;           // TrafficTier
    uint32_t role;           // FlowRole
    uint32_t planeTag;       // PlaneTag
    uint32_t coreBegin;      // 负责该流的起始 AIV blockIdx
    uint32_t coreCount;      // 分配给该流的 AIV 核数（>=1）
    uint32_t qpBegin;        // URMA 模式起始 qpIdx
    uint32_t qpCount;        // URMA 模式使用 QP 个数（与流量字节比解耦）
    uint32_t inflightDepth;  // URMA 单 QP 在途 WQE 水位 W（MEM 忽略）
    uint32_t batchDoorbell;  // URMA 每批合并敲门铃的 WQE 数 K（1..kMaxBatchWqes）
    uint32_t localRegion;    // URMA Profile 本地 region 索引（普通注册为 0）
    uint32_t remoteRegion;   // URMA Profile 远端 region 索引（普通注册为 0）
    uint64_t srcOffset;      // 本地源数据字节偏移（512B 对齐）
    uint64_t dstOffset;      // 远端目的数据字节偏移（512B 对齐）
    uint64_t msgBytes;       // 单轮总有效载荷字节数（6口/2口各自独立设字节比）
    uint64_t wqeBytes;       // URMA 单条 WQE 切分字节数（0 表示整包 1 条 WQE）
    uint64_t flagOffset;     // 远端接收区 Tail Flag 字节偏移（64B 对齐）
    uint32_t recvSlotIndex;  // 对应目标卡上的接收槽序号
    uint32_t sendFlagEnable; // 1 = 该流在窗口/轮次末尾写 Tail Flag，0 = 仅数据搬运
    uint64_t reserved[4];    // 显式补齐至 128 字节（无隐式填充）
};
static_assert(sizeof(SendFlowEntry) == 128U, "SendFlowEntry ABI size mismatch");

// 单条接收校验描述（64 字节固定布局）
struct alignas(64) RecvExpectEntry {
    int32_t  srcRank;        // 源逻辑 rank
    uint32_t tier;           // TrafficTier
    uint32_t role;           // FlowRole
    uint32_t slotIndex;      // 本卡连续 Flag 槽序号（实际字节偏移 = flagBaseOffset + slotIndex * 64）
    uint64_t flagOffset;     // 绝对字节偏移（便于核对）
    uint64_t expectedBytes;  // 单轮期望接收载荷字节数
    uint64_t dstOffset;      // 本地接收数据偏移（数据校验用）
    uint64_t reserved[3];
};
static_assert(sizeof(RecvExpectEntry) == 64U, "RecvExpectEntry ABI size mismatch");

// 每轮/每窗口 Device 侧时间戳记录（32 字节固定布局）
struct alignas(32) RoundTimestampRecord {
    uint64_t roundId;        // 轮次编号（从 1 开始）
    uint64_t sendStartCycle; // 发端启动本轮搬运前读取的 GetSystemCycle()
    uint64_t sendIssueCycle; // 发端完成提交/门铃后的 cycle（区分发端阻塞与链路传输）
    uint64_t recvDoneCycle;  // 收端确认本轮所有 expected Tail Flag 到达后的 cycle
};
static_assert(sizeof(RoundTimestampRecord) == 32U, "RoundTimestampRecord ABI size mismatch");

// 运行总控配置（192 字节固定布局，由 Host 拷贝至 GM）
struct alignas(64) BenchRunConfig {
    uint64_t magic;                 // 必须为 kBenchMagic
    uint32_t abiVersion;            // 必须为 kBenchAbiVersion
    uint32_t backend;               // BenchBackend
    uint32_t pacingMode;            // PacingMode
    uint32_t rank;                  // 本进程逻辑 rank
    uint32_t rankSize;              // 全局 rank 数
    uint32_t totalBlocks;           // 启动的 AIV blockDim
    uint32_t warmupRounds;          // 预热轮次（不写统计数组）
    uint32_t measuredRounds;        // 测量轮次（持续流下须为 windowRounds 整数倍）
    uint32_t windowRounds;          // 持续流每多少轮发一次窗口 Tail Flag（突发模式固定为 1）
    uint32_t sendFlowCount;         // 本 rank 发送流条数
    uint32_t recvFlowCount;         // 本 rank 接收流条数
    uint32_t recvCoreIdx;           // 负责批量检测接收 Tail Flag 的专用 AIV blockIdx
    uint32_t useProfile;            // URMA 是否使用 TileXRUDMAProfileRegistry（1=是, 0=基础注册）
    uint32_t simtThresholdBytes;    // MEM 小包走 SIMT 合并直写的字节阈值（0 表示禁用 SIMT 路径）
    uint32_t flagPollBackoffCycles; // 收端轮询未命中退避周期（默认 2000 cycles，避免 HBM 风暴）
    uint32_t useClockSync;          // 1 = clockModel 有效（用于 ALIGNED_BURST 对齐发包）
    uint32_t reserved0;
    uint32_t reserved1;
    uint64_t periodNs;              // ALIGNED_BURST 周期刻度（ns）
    uint64_t guardNs;               // ALIGNED_BURST 保护窗口（ns）
    uint64_t magicBase;             // 本次运行轮次基数（源自 TileXRCommNextMagic）
    uint64_t flagBaseOffset;        // 连续接收 Flag 槽区域起始字节偏移（64B 对齐）
    uint64_t tokenTableOffset;      // URMA 预填轮次令牌表偏移（每轮 32B，8×float(round)，0 表示未用）
    uint64_t maxWaitIterations;     // 收端轮询最大迭代次数（防止异常挂死）
    TileXRClockDeviceModel clockModel; // 40 字节冻结时钟模型快照
    uint64_t reserved2[3];          // 显式补齐至 192 字节（无隐式填充）
};
static_assert(sizeof(BenchRunConfig) == 192U, "BenchRunConfig ABI size mismatch");

// Kernel 执行状态与摘要输出（128 字节固定布局）
struct alignas(64) BenchStatusBlock {
    uint64_t magic;
    uint32_t statusCode;
    uint32_t completedRounds;
    uint32_t failedCore;
    uint32_t failedFlow;
    uint64_t detailCode;
    uint64_t totalSentBytes;
    uint64_t totalRecvBytes;
    uint64_t firstSendCycle;
    uint64_t lastRecvCycle;
    int64_t  firstTickTarget;
    int64_t  lastTickTarget;
    uint64_t reserved[6];           // 显式补齐至 128 字节（无隐式填充）
};
static_assert(sizeof(BenchStatusBlock) == 128U, "BenchStatusBlock ABI size mismatch");

// 生成每轮/每窗口唯一单调递增的 64-bit Tail Flag 令牌
#if defined(__CCE__) && defined(__CCE_IS_AICORE__)
__attribute__((always_inline)) inline __aicore__
#else
inline
#endif
uint64_t MakeRoundToken(uint64_t magicBase, uint32_t roundOneBased)
{
    return (magicBase << 32U) | static_cast<uint64_t>(roundOneBased);
}

} // namespace UnionsBench
} // namespace TileXR

#endif // TILEXR_UNIONS_BENCH_ABI_H
