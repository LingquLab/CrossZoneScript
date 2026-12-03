// 功能：通过既有 CCU adapter 查询指定 mission 和握手寄存器，不安装指令、不清零或复位设备。
// 生命周期：临时 ACL、RA 和 TLV 引用均由本进程释放，不持有或清理原测试的 mission。
#include "ccu/host/tilexr_ccu_hccp_loader.h"
#include "ccu/host/tilexr_ccu_ra_custom_channel_provider.h"
#include <acl/acl.h>
#include <csignal>
#include <cstdlib>
#include <iostream>

using namespace TileXR;
volatile std::sig_atomic_t interrupted = 0;
void Stop(int value) { interrupted = value; }
int Step(const char* name, int ret) {
    std::cout << "query_api name=" << name << " ret=" << ret << std::endl;
    return ret;
}
struct DeviceReference {
    unsigned device;
    bool acl = false, selected = false;
    int& cleanup;
    ~DeviceReference() {
        if (selected) {
            int ret = aclrtResetDevice(device); // 只释放本进程的 ACL device 引用。
            std::cout << "query_cleanup name=device_reference ret=" << ret << std::endl;
            if (ret && !cleanup) cleanup = ret;
        }
        if (acl) {
            int ret = aclFinalize();
            std::cout << "query_cleanup name=acl ret=" << ret << std::endl;
            if (ret && !cleanup) cleanup = ret;
        }
    }
};
int main(int argc, char** argv) {
    if (argc != 5) {
        std::cerr << "usage: query_registers <logical-device> <physical-device> <mission-id> <source-cke-start>; query only, no default devices\n";
        return argc == 2 && std::string(argv[1]) == "--help" ? 0 : 2;
    }
    const unsigned device = std::stoul(argv[1]), physical = std::stoul(argv[2]);
    const unsigned mission = std::stoul(argv[3]), first = std::stoul(argv[4]);
    if (device > 7 || physical > 255 || mission > 255 || first > 65456) return 2;
    for (int sig : {SIGINT, SIGTERM, SIGHUP}) std::signal(sig, Stop);
    int original = 0, cleanup = 0;
    {
        DeviceReference reference{device, false, false, cleanup};
        original = [&]() -> int {
            int ret = Step("acl", aclInit(nullptr));
            reference.acl = !ret;
            if (ret || interrupted) return 1;
            ret = Step("device", aclrtSetDevice(device));
            reference.selected = !ret;
            if (ret || interrupted) return 1;
            TileXRCcuHccpLoader loader;
            TileXRCcuHccpLoaderReport lr;
            ret = Step("load", loader.Load(&lr));
            if (ret || interrupted) return 1;
            uint32_t resolved = 0;
            ret = Step("physical", loader.ResolveDevicePhyId(device, &resolved, &lr));
            if (ret || resolved != physical || interrupted) return 1;
            ret = Step("ra_reference", loader.InitRaHdc(physical, TILEXR_CCU_HDC_SERVICE_TYPE_RDMA_V2, true, &lr));
            if (ret || interrupted) return 1;
            ret = Step("tlv_reference", loader.InitCcuTlv(physical, &lr));
            if (ret || interrupted) return 1;
            TileXRCcuRaCustomChannelProvider provider;
            TileXRCcuRaCustomChannelProviderReport pr;
            ret = Step("provider", provider.Init(physical, loader.RaCustomChannel, &pr));
            if (ret || interrupted) return 1;
            TileXRCcuDriverAdapter adapter;
            TileXRCcuDriverAdapterReport ar;
            ret = Step("adapter", provider.CreateAdapter(&adapter, &ar));
            if (ret || interrupted) return 1;
            uint16_t raw[32]{};
            int mr = adapter.ReadMissionContext(0, mission, raw, sizeof(raw), &ar);
            uint64_t cke[80]{};
            int cr = interrupted ? -1 : adapter.ReadCkeRange(0, first, cke, 80, &ar);
            unsigned pc = ((raw[5] & 31U) << 11U) | ((raw[4] >> 5U) & 2047U);
            unsigned end = ((raw[6] & 31U) << 11U) | ((raw[5] >> 5U) & 2047U);
            uint64_t instruction[4]{};
            int ir = -1;
            if (!mr && !interrupted && pc >= 489 && pc <= end && end < 32768)
                ir = adapter.ReadInstructions(0, pc, instruction, 1, sizeof(instruction), &ar);
            unsigned opcode = instruction[0] & 65535U;
            bool ckeInstruction = !ir && (opcode == 0x802 || opcode == 0x804);
            std::cout << "CCU_REGISTER_QUERY {\"device\":" << physical
                << ",\"missionId\":" << mission << ",\"missionReadRet\":" << mr
                << ",\"valid\":" << ((raw[7] >> 6U) & 1U)
                << ",\"status\":" << (((raw[3] & 7U) << 13U) | ((raw[2] >> 3U) & 8191U))
                << ",\"taskKill\":" << (raw[2] & 1U)
                << ",\"currentInstruction\":" << pc << ",\"endInstruction\":" << end
                << ",\"ckeReadRet\":" << cr << ",\"ckeStart\":" << first
                << ",\"commit\":" << cke[0] << ",\"ack\":" << cke[1]
                << ",\"markerCompletion\":" << cke[8]
                << ",\"instructionReadRet\":" << ir << ",\"opcode\":" << opcode
                << ",\"isCkeInstruction\":" << ckeInstruction
                << ",\"waitCkeId\":" << (ckeInstruction ? instruction[1] & 65535U : 0)
                << ",\"waitMask\":" << (ckeInstruction ? (instruction[1] >> 16U) & 65535U : 0)
                << ",\"groupCkes\":[";
            unsigned ordinal = 0;
            for (unsigned offset : {16U, 24U, 32U, 40U, 48U, 56U, 64U, 72U}) {
                if (ordinal++) std::cout << ',';
                std::cout << "{\"offset\":" << offset << ",\"id\":" << first + offset
                          << ",\"value\":" << cke[offset] << '}';
            }
            std::cout << "]}" << std::endl;
            return mr || cr || interrupted ? 1 : 0;
        }();
    }
    std::cout << "query_exit original=" << original << " cleanup=" << cleanup << std::endl;
    return original ? original : (cleanup ? 1 : 0);
}
