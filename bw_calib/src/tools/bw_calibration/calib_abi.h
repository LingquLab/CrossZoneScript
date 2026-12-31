/*
 * Copyright (c) 2026 TileXR Project.
 *
 * 功能：定义离线带宽标定工具 Host 侧与 Device 侧共享的内核参数、核级采样统计与操作模式 ABI。
 * 调用关系：由 bw_calibration.cpp（C++14 Host）构造并传入，由 bw_calibration_kernel.cpp（Ascend C MIX）
 *           解析并回填每核耗时与搬运字节数；依赖 tilexr/comm/device/bw_limiter.h。
 * 资源与生命周期：纯 POD 结构，按 128B 缓存行对齐以避免多核写回伪共享，内存由 Host 侧分配与释放。
 */

#ifndef TILEXR_TOOLS_BW_CALIBRATION_ABI_H
#define TILEXR_TOOLS_BW_CALIBRATION_ABI_H

#include <cstdint>

#include <tilexr/comm/device/bw_limiter.h>

namespace TileXRBwCalib {

constexpr uint32_t CALIB_MAX_AIC = 32U;
constexpr uint32_t CALIB_MAX_AIV = 64U;
constexpr uint32_t CALIB_STAT_WORDS = 16U;
constexpr uint64_t CALIB_STAT_MAGIC = 0x5458425743414C31ULL;

constexpr uint32_t CALIB_AIC_RING_BYTES = 4U * 1024U * 1024U;
constexpr uint32_t CALIB_AIV_RING_BYTES = 4U * 1024U * 1024U;
constexpr uint32_t CALIB_SINGLE_CORE_RING_BYTES = 64U * 1024U * 1024U;
constexpr uint32_t CALIB_L2_WORK_BYTES = 64U * 1024U;
constexpr uint32_t CALIB_CALL_BYTES = 64U * 1024U;

// 单个核的独立缓存行同步标志（避免多核跨 AIC/AIV 伪共享）
struct alignas(128) CalibSyncSlot {
    uint32_t flag;
    uint32_t pad[31];
};

// 单核采样统计（128B 独立缓存行）
struct alignas(128) CalibCoreStat {
    uint64_t tBegin;
    uint64_t tEnd;
    uint64_t bytes;
    uint64_t magic;
    uint32_t valid;
    uint32_t pad[23];
};

// 全片同步与采样共享区（Host 分配于 GM，每次 launch 前清零）
struct alignas(128) CalibProfBlock {
    CalibSyncSlot goSlot;
    CalibSyncSlot stopSlot;
    CalibSyncSlot aicReady[CALIB_MAX_AIC];
    CalibSyncSlot aivReady[CALIB_MAX_AIV];
    CalibCoreStat aic[CALIB_MAX_AIC];
    CalibCoreStat aiv[CALIB_MAX_AIV];
};

// Host 传入 MIX 内核的参数包（全 POD，支持 aclrtLaunchKernelWithHostArgs 按值传递）
struct alignas(8) CalibKernelArgs {
    uint64_t aicBufAddr;       // AIC 读写缓冲基址（按 aicId * CALIB_AIC_RING_BYTES 切片）
    uint64_t aivBufAddr;       // AIV 读/本地写缓冲基址（按 aivId * CALIB_AIV_RING_BYTES 切片）
    uint64_t peerBufAddr;      // P2P 远端写缓冲基址（medium == P2P 时使用）
    uint64_t profAddr;         // CalibProfBlock GM 地址
    uint64_t targetNs;         // >0：按固定时间窗采带宽；0：按固定字节数采端到端算子耗时
    uint64_t fixedBytes;       // targetNs == 0 时目标受测核需搬运的总字节数
    uint32_t aicMask;          // 活跃 AIC 位图（bit i 对应 AIC i）
    uint32_t aicCount;         // 本次启动的物理 AIC 数量（<= CALIB_MAX_AIC）
    uint64_t aivMask;          // 活跃 AIV 位图（bit j 对应 AIV j）
    uint32_t leaderIsAic;      // 1：由 leaderId 对应 AIC 协调起跑屏障；0：由 leaderId 对应 AIV 协调
    uint32_t leaderId;         // 屏障协调者核编号
    uint32_t aicRingBytes;     // 单 AIC 环形缓冲大小（单核 HBM 取 64 MiB 避免回绕命中 L2，全片取 4 MiB）
    uint32_t aivRingBytes;     // 单 AIV 环形缓冲大小（单核 HBM 取 64 MiB 避免回绕命中 L2，全片取 4 MiB）
    uint8_t subject;           // 受测主体（TileXR::BwSubject）
    uint8_t channel;           // 搬运方向（TileXR::BwChannel）
    uint8_t medium;            // 存储介质（TileXR::BwMedium）
    uint8_t pattern;           // 搬运模式（TileXR::BwAccessPattern）
    uint8_t aicActive;         // 1：AIC 参与并发搬运；0：AIC 空闲
    uint8_t aivActive;         // 1：AIV 参与并发搬运；0：AIV 空闲
    uint8_t reserved[2];
    TileXR::BwLimiterConfig aicCfg;
    TileXR::BwLimiterConfig aivCfg;
};

} // namespace TileXRBwCalib

#endif // TILEXR_TOOLS_BW_CALIBRATION_ABI_H
