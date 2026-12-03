// 功能：查询指定 EID 的 self RTP/CTP 可用性，不创建 CQ/QP、不安装指令或发送数据。
// 生命周期：本进程持有临时 ACL、RA 和 context 引用，退出时按依赖逆序释放并记录返回码。
#include "ccu/host/tilexr_ccu_hccp_loader.h"
#include <acl/acl.h>
#include <chrono>
#include <csignal>
#include <iostream>
#include <stdexcept>
#include <thread>
#include <vector>

using namespace TileXR;
// 与固定候选 direct_runtime.cpp 的异步查询约定一致；该常量未从头文件导出。
constexpr int kAsyncPending = 128301;
volatile std::sig_atomic_t interrupted = 0;
void Stop(int value) { interrupted = value; }
void Check(int ret) { if (ret || interrupted) throw std::runtime_error("query setup failed"); }
void Cleanup(const char* name, int ret, int& cleanup) {
    std::cout << "query_cleanup name=" << name << " ret=" << ret << std::endl;
    if (ret && !cleanup) cleanup = ret;
}
struct DeviceReference {
    unsigned device;
    int& cleanup;
    bool initialized = false, selected = false;
    ~DeviceReference() {
        if (selected) Cleanup("device_reference", aclrtResetDevice(device), cleanup);
        if (initialized) Cleanup("acl", aclFinalize(), cleanup);
    }
};
struct ContextReference {
    TileXRCcuHccpLoader& loader;
    int& cleanup;
    void* handle = nullptr;
    ~ContextReference() {
        if (handle) Cleanup("context", loader.RaCtxDeinit(handle), cleanup);
    }
};
struct QueryResult {
    unsigned type;
    int queryRet = -1, pollRet = -1, requestResult = -1;
    uint32_t count = 0;
    bool completed = false, available = false;
};
QueryResult Query(TileXRCcuHccpLoader& loader, void* context,
                  const TileXRCcuHccpEid& eid, unsigned type) {
    QueryResult result{type};
    TileXRCcuHccpGetTpCfg config{};
    config.flag.bs.rtp = type == TILEXR_CCU_HCCP_TP_TYPE_RTP;
    config.flag.bs.ctp = type == TILEXR_CCU_HCCP_TP_TYPE_CTP;
    config.transMode = TILEXR_CCU_HCCP_TRANSPORT_MODE_RM;
    config.localEid = config.peerEid = eid;
    TileXRCcuHccpTpInfo entries[8]{};
    uint32_t count = 8;
    void* request = nullptr;
    result.queryRet = loader.RaGetTpInfoListAsync(context, &config, entries, &count, &request);
    if (result.queryRet || !request) return result;
    const auto end = std::chrono::steady_clock::now() + std::chrono::seconds(5);
    do {
        result.pollRet = loader.RaGetAsyncReqResult(request, &result.requestResult);
        if (result.pollRet != kAsyncPending) {
            result.completed = result.pollRet == 0;
            break;
        }
        std::this_thread::sleep_for(std::chrono::milliseconds(2));
    } while (std::chrono::steady_clock::now() < end);
    result.count = count;
    result.available = result.completed && !result.requestResult && count && count <= 8 && entries[0].tpHandle;
    return result;
}
int main(int argc, char** argv) {
    if (argc != 5) {
        std::cerr << "usage: query_self_tp <logical-device> <physical-device> <eid-index> <pfe-id>; query only, no default devices\n";
        return argc == 2 && std::string(argv[1]) == "--help" ? 0 : 2;
    }
    int original = 0, cleanup = 0;
    try {
        unsigned device = std::stoul(argv[1]), physical = std::stoul(argv[2]);
        unsigned index = std::stoul(argv[3]), pfe = std::stoul(argv[4]);
        if (device > 7 || physical > 255 || pfe > 7) return 2;
        for (int sig : {SIGINT, SIGTERM, SIGHUP}) std::signal(sig, Stop);
        DeviceReference reference{device, cleanup};
        int ret = aclInit(nullptr); reference.initialized = !ret; Check(ret);
        ret = aclrtSetDevice(device); reference.selected = !ret; Check(ret);
        TileXRCcuHccpLoader loader;
        TileXRCcuHccpLoaderReport report;
        Check(loader.Load(&report));
        uint32_t resolved = 0;
        Check(loader.ResolveDevicePhyId(device, &resolved, &report));
        if (resolved != physical) throw std::runtime_error("physical device mismatch");
        Check(loader.InitRaHdc(physical, TILEXR_CCU_HDC_SERVICE_TYPE_RDMA_V2, true, &report));
        if (!loader.RaGetDevEidInfoNum || !loader.RaGetDevEidInfoList || !loader.RaCtxInit ||
            !loader.RaCtxDeinit || !loader.RaGetTpInfoListAsync || !loader.RaGetAsyncReqResult)
            throw std::runtime_error("query symbols unavailable");
        TileXRCcuRaInfo info{TILEXR_CCU_NETWORK_OFFLINE, physical};
        uint32_t count = 0; Check(loader.RaGetDevEidInfoNum(info, &count));
        if (!count || count > 256) throw std::runtime_error("unexpected EID count");
        std::vector<TileXRCcuHccpDevEidInfo> entries(count);
        Check(loader.RaGetDevEidInfoList(info, entries.data(), &count));
        if (count > entries.size()) throw std::runtime_error("EID count changed");
        const TileXRCcuHccpDevEidInfo* selected = nullptr;
        for (unsigned i = 0; i < count; ++i)
            if (entries[i].eidIndex == index && entries[i].funcId == pfe && !entries[i].dieId) {
                if (selected) throw std::runtime_error("ambiguous EID selection");
                selected = &entries[i];
            }
        if (!selected) throw std::runtime_error("recorded EID/PFE missing");
        ContextReference context{loader, cleanup};
        TileXRCcuHccpCtxInitCfg config{}; config.mode = TILEXR_CCU_NETWORK_OFFLINE;
        TileXRCcuHccpCtxInitAttr attr{}; attr.phyId = physical;
        attr.ub.eidIndex = selected->eidIndex; attr.ub.eid = selected->eid;
        Check(loader.RaCtxInit(&config, &attr, &context.handle));
        if (!context.handle) throw std::runtime_error("missing query context");
        std::vector<QueryResult> results;
        for (unsigned type : {TILEXR_CCU_HCCP_TP_TYPE_RTP, TILEXR_CCU_HCCP_TP_TYPE_CTP}) {
            results.push_back(Query(loader, context.handle, selected->eid, type));
            if (!results.back().completed || interrupted) { original = 1; break; }
        }
        std::cout << std::boolalpha << "CCU_SELF_TP_QUERY {\"device\":" << physical
                  << ",\"eidIndex\":" << index << ",\"pfeId\":" << pfe << ",\"dieId\":0,\"queries\":[";
        unsigned ordinal = 0;
        for (const auto& result : results) {
            if (ordinal++) std::cout << ',';
            std::cout << "{\"tpType\":" << result.type << ",\"queryRet\":" << result.queryRet
                      << ",\"pollRet\":" << result.pollRet << ",\"requestResult\":" << result.requestResult
                      << ",\"count\":" << result.count << ",\"completed\":" << result.completed
                      << ",\"available\":" << result.available << '}';
        }
        std::cout << "]}" << std::endl;
    } catch (const std::exception& error) {
        std::cout << "query_setup_error " << error.what() << std::endl;
        original = 1;
    }
    std::cout << "query_exit original=" << original << " cleanup=" << cleanup << std::endl;
    return original ? original : (cleanup ? 1 : 0);
}
