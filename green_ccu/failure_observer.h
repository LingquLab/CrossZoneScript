// 功能：为原 routed 用例的独立诊断副本记录异常回调，并在 Wait 失败后、Close 前只读本轮操作数。
// 生命周期：借用原 context 的 session；临时 loader 只加载符号，不初始化或释放 session 的 RA 引用。
#include "ccu/host/tilexr_ccu_send_context.h"
#include "ccu/host/tilexr_ccu_hccp_loader.h"
#include "ccu/host/tilexr_ccu_microcode.h"
#include "ccu/host/tilexr_ccu_memory_program.h"
#include <runtime/base.h>
#include <algorithm>
#include <cstdio>
#include <cstring>
#include <vector>

namespace CcuFailureObserver {
inline void Exception(rtExceptionInfo_t* info) {
    if (!info || info->expandInfo.type != RT_EXCEPTION_CCU) return;
    const auto& detail = info->expandInfo.u.ccuInfo;
    for (unsigned i = 0; i < detail.ccuMissionNum && i < FUSION_SUB_TASK_MAX_CCU_NUM; ++i) {
        const auto& mission = detail.missionInfo[i];
        std::printf("ccu_task_exception {\"device\":%u,\"stream\":%u,\"task\":%u,\"retCode\":%u,\"die\":%u,\"mission\":%u,\"submittedInstruction\":%u,\"status\":%u,\"subStatus\":%u}\n",
            info->deviceid, info->streamid, info->taskid, info->retcode,
            mission.dieId, mission.missionId, mission.instrId, mission.status, mission.subStatus);
    }
    std::fflush(stdout);
}
inline int Install() { return rtRegTaskFailCallbackByModule("tilexr_ccu_failure_observer", Exception); }

inline bool Fits(uint64_t address, uint64_t bytes, uint64_t base, uint64_t capacity) {
    return address >= base && address - base <= capacity && bytes <= capacity - (address - base);
}
inline void Capture(TileXR::TileXRCcuSendContext* context, unsigned rank, int original) {
    if (!original || !context || !context->session || !context->hbmRouted) return;
#ifdef TILEXR_CCU_DIAGNOSTIC_MAIN_SOURCE
    // 此变体不运行源 Loop，不读取前一轮遗留的 Loop 上下文。
    std::printf("ccu_failure_operands {\"rank\":%u,\"original\":%d,\"beforeClose\":true,\"mainSource\":true}\n", rank, original);
    std::fflush(stdout);
    return;
#endif
    using namespace TileXR;
    auto& a = context->attempt;
    TileXRCcuDriverAdapter adapter;
    TileXRCcuDriverAdapterReport ar;
    int adapterRet = context->session->CreateDriverAdapter(&adapter, &ar);
    TileXRCcuHccpLoader loader;
    TileXRCcuHccpLoaderReport lr;
    int loaderRet = loader.Load(&lr);
    uint32_t physical = 0;
    if (!loaderRet) loaderRet = loader.ResolveDevicePhyId(context->session->DevId(), &physical, &lr);
    auto read = [&](unsigned opcode, unsigned first, unsigned bytes, unsigned count, void* destination) {
        if (loaderRet || (opcode != 202 && opcode != 209)) return -1;
        TileXRCcuCustomChannelIn in{};
        TileXRCcuCustomChannelOut out{};
        in.op = opcode; in.offsetStartIdx = first;
        in.data.dataInfo.udieIdx = 0;
        in.data.dataInfo.dataArraySize = count;
        in.data.dataInfo.dataLen = bytes * count;
        TileXRCcuRaInfo info{};
        info.mode = TILEXR_CCU_NETWORK_OFFLINE; info.phyId = physical;
        int ret = loader.RaCustomChannel(info, &in, &out);
        if (ret || out.opRet) return ret ? ret : out.opRet;
        for (unsigned i = 0; i < count; ++i)
            std::memcpy(static_cast<char*>(destination) + bytes * i, &out.data.dataInfo.dataArray[i], bytes);
        return 0;
    };
    const unsigned xnStart = a.plan.kernelLocalXn.startId, gsaStart = a.plan.kernelLocalGsa.startId;
    uint64_t xn[120]{}, gsa[9]{}, cke[80]{};
    uint16_t loop[32]{}, mission[32]{};
    int xr = adapterRet ? adapterRet : adapter.ReadXnRange(0, xnStart, xn, std::min<unsigned>(120, context->routed.requirements.xnCount), &ar);
    int cr = adapterRet ? adapterRet : adapter.ReadCkeRange(0, a.allocation.sourceCke.startId, cke, 80, &ar);
    int mr = adapterRet ? adapterRet : adapter.ReadMissionContext(0, 6, mission, sizeof(mission), &ar);
    int gr = read(202, gsaStart, 8, 8, gsa);
    if (!gr) gr = read(202, gsaStart + 8, 8, 1, gsa + 8);
    int loopRet = read(209, 0, 64, 1, loop);
    const unsigned begin = ((loop[16] & 16383U) << 2U) | (loop[15] >> 14U);
    const unsigned end = ((loop[15] & 16383U) << 2U) | (loop[14] >> 14U);
    const unsigned pc = ((loop[10] & 1023U) << 6U) | (loop[9] >> 10U);
    const unsigned missionPc = ((mission[5] & 31U) << 11U) | (mission[4] >> 5U);
    std::vector<TileXRCcuInstr> code;
    int ir = -1;
    if (!adapterRet && !loopRet && begin >= 489 && end >= begin && end - begin < 24 && end < 32768) {
        code.resize(end - begin + 1);
        ir = 0;
        for (unsigned at = 0; !ir && at < code.size(); at += 8) {
            const unsigned count = std::min<unsigned>(8, code.size() - at);
            ir = adapter.ReadInstructions(0, begin + at, code.data() + at, count, count * sizeof(TileXRCcuInstr), &ar);
        }
    }
    char heading[2048];
    std::snprintf(heading, sizeof(heading), "ccu_failure_operands {\"rank\":%u,\"original\":%d,\"beforeClose\":true,\"adapterRet\":%d,\"loaderRet\":%d,\"xnRet\":%d,\"gsaRet\":%d,\"ckeRet\":%d,\"missionRet\":%d,\"loopRet\":%d,\"instructionsRet\":%d,\"missionPc\":%u,\"loopStart\":%u,\"loopEnd\":%u,\"loopPc\":%u,\"groupsRemaining\":%llu,\"packetBytes\":%llu,\"sourceCompleted\":%llu,\"sourceJoined\":%llu,\"metadataCompleted\":%llu,\"transfers\":[",
        rank, original, adapterRet, loaderRet, xr, gr, cr, mr, loopRet, ir, missionPc, begin, end, pc,
        (unsigned long long)xn[27], (unsigned long long)xn[3], (unsigned long long)cke[16],
        (unsigned long long)cke[24], (unsigned long long)cke[32]);
    std::string line(heading);
    unsigned emitted = 0;
    for (unsigned i = 0; !ir && !xr && !gr && i < code.size(); ++i) {
        const auto& w = code[i].words;
        if ((w[0] & 65535U) != 0x1009U) continue; // v1 TransLocMemToRmtMem
        const unsigned sourceGsa = (w[0] >> 48U) & 65535U, destGsa = (w[0] >> 16U) & 65535U;
        const unsigned sourceToken = w[1] & 65535U, destToken = (w[0] >> 32U) & 65535U;
        const unsigned length = (w[1] >> 16U) & 65535U;
        if (sourceGsa < gsaStart || sourceGsa >= gsaStart + 9 || destGsa < gsaStart || destGsa >= gsaStart + 9 ||
            sourceToken < xnStart || sourceToken >= xnStart + 120 || destToken < xnStart || destToken >= xnStart + 120 ||
            length < xnStart || length >= xnStart + 120) continue;
        const uint64_t source = gsa[sourceGsa - gsaStart], destination = gsa[destGsa - gsaStart], bytes = xn[length - xnStart];
        rtMemUbTokenInfo token{};
        token.va = source; token.size = bytes;
        const bool sourceFits = Fits(source, bytes, context->routedDevice.sourcePool, context->routed.requirements.poolBytes);
        int tokenRet = sourceFits ? rtUbDevQueryInfo(QUERY_PROCESS_TOKEN, &token) : -1;
        const uint64_t queried = tokenRet ? 0 : TileXRCcuPackMemoryToken(token.tokenId >> 8, token.tokenValue, true);
        const unsigned peer = rank ? 0 : 1;
        bool publishedMatch = false;
        for (unsigned address = 64; address < 70; ++address) publishedMatch |= source == xn[address];
        char transfer[1024];
        std::snprintf(transfer, sizeof(transfer), "%s{\"instruction\":%u,\"sourceNonzero\":%s,\"sourceInOwnedPool\":%s,\"sourceOffset\":%llu,\"sourceMatchesPublished\":%s,\"length\":%llu,\"tokenQueryRet\":%d,\"sourceTokenMatchesQuery\":%s,\"sourceTokenMatchesPlan\":%s,\"destinationInPeerPool\":%s,\"destinationTokenMatchesPlan\":%s}",
            emitted++ ? "," : "", begin + i, source ? "true" : "false", sourceFits ? "true" : "false",
            (unsigned long long)(source - context->routedDevice.sourcePool), publishedMatch ? "true" : "false",
            (unsigned long long)bytes, tokenRet, !tokenRet && queried == xn[sourceToken - xnStart] ? "true" : "false",
            xn[sourceToken - xnStart] == a.gatherSendSpec.localSourceToken ? "true" : "false",
            Fits(destination, bytes, a.gatherSendSpec.meshPeerStaging[peer], context->routed.requirements.poolBytes) ? "true" : "false",
            xn[destToken - xnStart] == a.gatherSendSpec.meshPeerToken[peer] ? "true" : "false");
        line += transfer;
    }
    std::printf("%s]}\n", line.c_str());
    std::fflush(stdout);
}
} // namespace CcuFailureObserver
