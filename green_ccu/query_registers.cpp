// 功能：通过既有 CCU adapter 查询指定 mission 和握手寄存器，不安装指令、不清零或复位设备。
// 生命周期：临时 ACL、RA 和 TLV 引用均由本进程释放，不持有或清理原测试的 mission。
#include "ccu/host/tilexr_ccu_hccp_loader.h"
#include "ccu/host/tilexr_ccu_ra_custom_channel_provider.h"
#include <acl/acl.h>
#include <csignal>
#include <cstdlib>
#include <iostream>
#include <cstring>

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
// 仅调用已核对的 GET_GSA/GET_LOOP_CTX；原始操作数只写入绿区日志。
int ReadPayload(TileXRCcuHccpLoader& loader, TileXRCcuDriverAdapter& adapter,
                unsigned physical, unsigned xnStart, unsigned gsaStart, unsigned loopId,
                bool mainProgram, unsigned missionPc, unsigned missionEnd) {
    auto read = [&](unsigned opcode, unsigned first, unsigned bytes, unsigned count, void* destination) {
        if (interrupted || (opcode != 202 && opcode != 209)) return -1;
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
            std::memcpy(static_cast<char*>(destination) + i * bytes, &out.data.dataInfo.dataArray[i], bytes);
        return 0;
    };
    TileXRCcuDriverAdapterReport ar;
    uint64_t xn[120]{}, gsa[9]{};
    uint16_t loop[32]{};
    int xr = adapter.ReadXnRange(0, xnStart, xn, 119, &ar);
    int gr = read(202, gsaStart, 8, 8, gsa);
    if (!gr) gr = read(202, gsaStart + 8, 8, 1, gsa + 8);
    int lr = mainProgram ? 0 : read(209, loopId, 64, 1, loop);
    unsigned pc = ((loop[10] & 1023U) << 6U) | (loop[9] >> 10U);
    uint64_t word[4]{};
    int ir = -1;
    if (!lr && pc >= 489 && pc <= 1904)
        ir = adapter.ReadInstructions(0, pc, word, 1, sizeof(word), &ar);
    uint64_t nearby[8][4]{};
    unsigned nearbyStart = missionPc >= 496 ? missionPc - 7 : 489;
    int nearbyRet = -1;
    if (mainProgram && missionPc >= 489 && missionPc <= missionEnd && nearbyStart + 7 <= missionEnd && missionEnd < 32768)
        nearbyRet = adapter.ReadInstructions(0, nearbyStart, nearby, 8, sizeof(nearby), &ar);
    std::cout << "CCU_PAYLOAD_QUERY {\"xnReadRet\":" << xr << ",\"gsaReadRet\":" << gr
              << ",\"loopReadRet\":" << lr << ",\"loopInstructionReadRet\":" << ir
              << ",\"xnStart\":" << xnStart << ",\"gsaStart\":" << gsaStart
              << ",\"loopId\":" << loopId << ",\"xn\":[";
    for (unsigned i = 0; i < 120; ++i) std::cout << (i ? "," : "") << xn[i];
    std::cout << "],\"gsa\":[";
    for (unsigned i = 0; i < 9; ++i) std::cout << (i ? "," : "") << gsa[i];
    std::cout << "],\"loop\":[";
    for (unsigned i = 0; i < 32; ++i) std::cout << (i ? "," : "") << loop[i];
    std::cout << "],\"instruction\":[";
    for (unsigned i = 0; i < 4; ++i) std::cout << (i ? "," : "") << word[i];
    std::cout << "],\"mainProgram\":" << (mainProgram ? "true" : "false")
              << ",\"missionPc\":" << missionPc << ",\"missionEnd\":" << missionEnd
              << ",\"nearbyStart\":" << nearbyStart << ",\"nearbyReadRet\":" << nearbyRet
              << ",\"nearbyInstructions\":[";
    for (unsigned i = 0; i < 8; ++i) {
        if (i) std::cout << ',';
        std::cout << '[';
        for (unsigned j = 0; j < 4; ++j) std::cout << (j ? "," : "") << nearby[i][j];
        std::cout << ']';
    }
    std::cout << "]}" << std::endl;
    return xr || gr || lr || (mainProgram && nearbyRet) || interrupted ? 1 : 0;
}
int main(int argc, char** argv) {
    if (argc != 5 && !((argc == 9 || (argc == 10 && std::string(argv[9]) == "--main-program")) && std::string(argv[5]) == "--payload-readback")) {
        std::cerr << "usage: query_registers <logical-device> <physical-device> <mission-id> <source-cke-start> [--payload-readback <xn-start> <gsa-start> <loop-id> [--main-program]]; payload and main-program readback disabled by default; query only, no default devices\n";
        return argc == 2 && std::string(argv[1]) == "--help" ? 0 : 2;
    }
    const unsigned device = std::stoul(argv[1]), physical = std::stoul(argv[2]);
    const unsigned mission = std::stoul(argv[3]), first = std::stoul(argv[4]);
    if (device > 7 || physical > 255 || mission > 255 || first > 65456) return 2;
    unsigned xnStart = 0, gsaStart = 0, loopId = 0;
    if (argc >= 9) {
        xnStart = std::stoul(argv[6]); gsaStart = std::stoul(argv[7]); loopId = std::stoul(argv[8]);
        if (xnStart != 128 || gsaStart != 128 || loopId != 0) return 2;
    }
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
            int payload = argc >= 9 ? ReadPayload(loader, adapter, physical, xnStart, gsaStart, loopId, argc == 10, pc, end) : 0;
            return mr || cr || payload || interrupted ? 1 : 0;
        }();
    }
    std::cout << "query_exit original=" << original << " cleanup=" << cleanup << std::endl;
    return original ? original : (cleanup ? 1 : 0);
}
