/*
 * Copyright (c) 2026 TileXR Project.
 *
 * 功能：解析由 gen_traffic_plans.py 生成的零依赖行式 .plan 流表文件，按本 rank 过滤收发条目并校验参数边界。
 * 调用关系：由 unions_bench_main.cpp 在初始化通信域前调用；不依赖第三方 JSON 库，兼容未拉取子模块的蓝/绿区构建。
 * 资源与生命周期：纯值容器（std::vector / std::string），随 LoadedTrafficPlan 对象析构自动释放。
 */
#ifndef TILEXR_UNIONS_BENCH_PLAN_H
#define TILEXR_UNIONS_BENCH_PLAN_H

#include <cstdint>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <sstream>
#include <string>
#include <vector>

#include "../common/unions_bench_abi.h"

namespace TileXR {
namespace UnionsBench {

struct PlanMeta {
    std::string stage = "stage0";
    std::string pattern = "unknown";
    std::string cardClass = "MIX";
    std::string intraInterRatio = "1:1";
    std::string clos6Clos2BytesRatio = "3:1";
    uint32_t backend = kBackendUrmaUdmaPut;
    uint32_t pacingMode = kPacingContinuous;
    uint32_t rankSize = 2U;
    uint32_t warmupRounds = 10U;
    uint32_t measuredRounds = 100U;
    uint32_t windowRounds = 10U;
    uint32_t useSharedQp = 0U;
    uint32_t qpCountClos6 = 16U;
    uint32_t qpCountClos2 = 8U;
    uint32_t simtThresholdBytes = 0U;
    uint32_t flagPollBackoffCycles = 2000U;
    uint32_t verifyData = 0U;
    uint64_t periodNs = 200000ULL;
    uint64_t guardNs = 20000ULL;
    uint64_t bufferBytes = 256ULL * 1024ULL * 1024ULL;
    uint64_t flagBaseOffset = 64ULL * 1024ULL;
    uint64_t tokenTableOffset = 128ULL * 1024ULL;
    uint64_t maxWaitIterations = 20000000ULL;
};

struct LoadedTrafficPlan {
    PlanMeta meta;
    std::vector<SendFlowEntry> sendFlows;
    std::vector<RecvExpectEntry> recvFlows;
    uint32_t totalBlocks = 1U;
    uint32_t recvCoreIdx = 0U;
    uint64_t totalSendBytesPerRound = 0U;
    uint64_t totalRecvBytesPerRound = 0U;
};

inline bool ParseBackendName(const std::string& v, uint32_t& out)
{
    if (v == "MEM_WRITE" || v == "MEM" || v == "0") {
        out = kBackendMemMteWrite;
        return true;
    }
    if (v == "MEM_READ" || v == "1") {
        out = kBackendMemMteRead;
        return true;
    }
    if (v == "URMA_PUT" || v == "URMA" || v == "2") {
        out = kBackendUrmaUdmaPut;
        return true;
    }
    if (v == "URMA_GET" || v == "3") {
        out = kBackendUrmaUdmaGet;
        return true;
    }
    return false;
}

inline bool LoadTrafficPlanFile(
    const std::string& path, int myRank, LoadedTrafficPlan& plan, std::string& errMsg)
{
    std::ifstream in(path);
    if (!in.is_open()) {
        errMsg = "failed to open traffic plan file: " + path;
        return false;
    }

    plan = LoadedTrafficPlan{};
    std::string line;
    uint32_t lineNo = 0U;
    uint32_t maxSendBlockExclusive = 0U;

    while (std::getline(in, line)) {
        ++lineNo;
        if (line.empty() || line[0] == '#') {
            continue;
        }
        std::istringstream iss(line);
        std::string kind;
        iss >> kind;
        if (kind.empty() || kind[0] == '#') {
            continue;
        }

        if (kind == "META") {
            std::string kv;
            while (iss >> kv) {
                const size_t eq = kv.find('=');
                if (eq == std::string::npos) {
                    continue;
                }
                const std::string key = kv.substr(0, eq);
                const std::string val = kv.substr(eq + 1);
                if (key == "stage") plan.meta.stage = val;
                else if (key == "pattern") plan.meta.pattern = val;
                else if (key == "card_class") plan.meta.cardClass = val;
                else if (key == "intra_inter_ratio") plan.meta.intraInterRatio = val;
                else if (key == "clos6_clos2_bytes_ratio") plan.meta.clos6Clos2BytesRatio = val;
                else if (key == "backend") {
                    if (!ParseBackendName(val, plan.meta.backend)) {
                        errMsg = "invalid backend at line " + std::to_string(lineNo) + ": " + val;
                        return false;
                    }
                } else if (key == "pacing") {
                    plan.meta.pacingMode = (val == "ALIGNED_BURST" || val == "1")
                        ? kPacingAlignedBurst : kPacingContinuous;
                } else if (key == "rank_size") plan.meta.rankSize = static_cast<uint32_t>(std::stoul(val));
                else if (key == "warmup_rounds") plan.meta.warmupRounds = static_cast<uint32_t>(std::stoul(val));
                else if (key == "measured_rounds") plan.meta.measuredRounds = static_cast<uint32_t>(std::stoul(val));
                else if (key == "window_rounds") plan.meta.windowRounds = static_cast<uint32_t>(std::stoul(val));
                else if (key == "use_shared_qp") plan.meta.useSharedQp = static_cast<uint32_t>(std::stoul(val));
                else if (key == "qp_6p") plan.meta.qpCountClos6 = static_cast<uint32_t>(std::stoul(val));
                else if (key == "qp_2p") plan.meta.qpCountClos2 = static_cast<uint32_t>(std::stoul(val));
                else if (key == "simt_threshold_bytes") plan.meta.simtThresholdBytes = static_cast<uint32_t>(std::stoul(val));
                else if (key == "flag_backoff_cycles") plan.meta.flagPollBackoffCycles = static_cast<uint32_t>(std::stoul(val));
                else if (key == "verify_data") plan.meta.verifyData = static_cast<uint32_t>(std::stoul(val));
                else if (key == "period_ns") plan.meta.periodNs = std::stoull(val);
                else if (key == "guard_ns") plan.meta.guardNs = std::stoull(val);
                else if (key == "buffer_bytes") plan.meta.bufferBytes = std::stoull(val);
                else if (key == "flag_base_offset") plan.meta.flagBaseOffset = std::stoull(val);
                else if (key == "token_table_offset") plan.meta.tokenTableOffset = std::stoull(val);
                else if (key == "max_wait_iters") plan.meta.maxWaitIterations = std::stoull(val);
            }
        } else if (kind == "SEND") {
            int32_t srcRank = -1;
            SendFlowEntry e{};
            if (!(iss >> srcRank >> e.dstRank >> e.tier >> e.role >> e.planeTag
                      >> e.coreBegin >> e.coreCount >> e.qpBegin >> e.qpCount
                      >> e.inflightDepth >> e.batchDoorbell >> e.localRegion >> e.remoteRegion
                      >> e.srcOffset >> e.dstOffset >> e.msgBytes >> e.wqeBytes
                      >> e.flagOffset >> e.recvSlotIndex >> e.sendFlagEnable)) {
                errMsg = "malformed SEND entry at line " + std::to_string(lineNo);
                return false;
            }
            if (srcRank == myRank) {
                if (plan.sendFlows.size() >= kMaxSendFlowsPerRank) {
                    errMsg = "send flow count exceeds kMaxSendFlowsPerRank";
                    return false;
                }
                plan.sendFlows.push_back(e);
                plan.totalSendBytesPerRound += e.msgBytes;
                const uint32_t blockEnd = e.coreBegin + e.coreCount;
                if (blockEnd > maxSendBlockExclusive) {
                    maxSendBlockExclusive = blockEnd;
                }
            }
        } else if (kind == "RECV") {
            int32_t dstRank = -1;
            RecvExpectEntry r{};
            if (!(iss >> dstRank >> r.srcRank >> r.tier >> r.role
                      >> r.slotIndex >> r.flagOffset >> r.expectedBytes >> r.dstOffset)) {
                errMsg = "malformed RECV entry at line " + std::to_string(lineNo);
                return false;
            }
            uint64_t relSrcOff = 0U;
            if (iss >> relSrcOff) {
                r.reserved[0] = relSrcOff;
            }
            if (dstRank == myRank) {
                if (plan.recvFlows.size() >= kMaxRecvFlowsPerRank) {
                    errMsg = "recv flow count exceeds kMaxRecvFlowsPerRank";
                    return false;
                }
                plan.recvFlows.push_back(r);
                plan.totalRecvBytesPerRound += r.expectedBytes;
            }
        }
    }

    if (plan.meta.windowRounds == 0U || (plan.meta.measuredRounds % plan.meta.windowRounds) != 0U) {
        errMsg = "measured_rounds must be a positive multiple of window_rounds";
        return false;
    }

    // 接收核分配在所有发送核之后的独立 blockIdx，保证零核间共享与零 SyncAll
    if (!plan.recvFlows.empty()) {
        plan.recvCoreIdx = maxSendBlockExclusive;
        plan.totalBlocks = maxSendBlockExclusive + 1U;
    } else {
        plan.recvCoreIdx = 0U;
        plan.totalBlocks = maxSendBlockExclusive > 0U ? maxSendBlockExclusive : 1U;
    }
    return true;
}

} // namespace UnionsBench
} // namespace TileXR

#endif // TILEXR_UNIONS_BENCH_PLAN_H
