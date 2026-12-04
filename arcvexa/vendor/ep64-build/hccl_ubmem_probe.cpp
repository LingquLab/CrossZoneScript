// 公开 HCCL API 的双卡 UB_MEM 建连诊断，不启动 dispatch/combine 内核。
#include <acl/acl.h>
#include <hccl/hccl_comm.h>
#include <hccl/hccl_channel.h>
#include <hccl/hccl_res.h>
#include <hcomm/hcomm_res.h>
#include <chrono>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <stdexcept>
#include <string>
#include <thread>

namespace fs = std::filesystem;
using Clock = std::chrono::steady_clock;

static void check(const char* name, int code) {
    if (code != 0) throw std::runtime_error(std::string(name) + "_exit_" + std::to_string(code));
}

static void wait_file(const fs::path& file) {
    const auto deadline = Clock::now() + std::chrono::seconds(75);
    while (!fs::is_regular_file(file)) {
        if (Clock::now() >= deadline) throw std::runtime_error("peer_file_timeout");
        std::this_thread::sleep_for(std::chrono::milliseconds(25));
    }
}

int main(int argc, char** argv) {
    if (argc != 3 || (std::strcmp(argv[1], "0") && std::strcmp(argv[1], "1"))) return 2;
    const int rank = argv[1][0] - '0';
    const fs::path folder(argv[2]);
    constexpr size_t bytes = 2 * 1024 * 1024;
    const char* stage = "acl_init";
    HcclComm comm = nullptr;
    void* memory = nullptr;
    ChannelHandle channel{};
    bool acl_initialized = false, channel_created = false, mapped = false;
    int destroy_channel = 0, destroy_comm = 0, free_memory = 0, finalize = 0;
    std::string error;
    uint32_t matches = 0, remote_count = 0;
    try {
        check(stage, aclInit(nullptr));
        acl_initialized = true;
        stage = "set_device";
        check(stage, aclrtSetDevice(rank));
        HcclRootInfo root{};
        stage = "exchange_root_info";
        const auto root_path = folder / "root-info.bin";
        if (rank == 0) {
            check("get_root_info", HcclGetRootInfo(&root));
            std::ofstream file(folder / "root-info.incoming", std::ios::binary);
            file.write(reinterpret_cast<const char*>(&root), sizeof(root));
            file.close();
            if (!file) throw std::runtime_error("root_info_write_failed");
            fs::rename(folder / "root-info.incoming", root_path);
        } else {
            wait_file(root_path);
            std::ifstream file(root_path, std::ios::binary);
            file.read(reinterpret_cast<char*>(&root), sizeof(root));
            if (!file) throw std::runtime_error("root_info_read_failed");
        }
        stage = "init_communicator";
        std::fprintf(stderr, "probe rank=%d stage=%s\n", rank, stage);
        check(stage, HcclCommInitRootInfo(2, &root, rank, &comm));
        stage = "allocate_memory";
        check(stage, aclrtMalloc(&memory, bytes, ACL_MEM_MALLOC_HUGE_FIRST));
        check("zero_memory", aclrtMemset(memory, bytes, 0, bytes));
        CommMem mem{};
        mem.type = COMM_MEM_TYPE_DEVICE;
        mem.addr = memory;
        mem.size = bytes;
        HcclMemHandle handle = nullptr;
        stage = "register_memory";
        check(stage, HcclCommMemReg(comm, "arcvexa-ubmem-probe", &mem, &handle));
        HcclChannelDesc desc{};
        check("init_channel_descriptor", HcclChannelDescInit(&desc, 1));
        desc.remoteRank = 1 - rank;
        desc.channelProtocol = COMM_PROTOCOL_UB_MEM;
        desc.memHandles = &handle;
        desc.memHandleNum = 1;
        stage = "acquire_ubmem_channel";
        std::fprintf(stderr, "probe rank=%d stage=%s\n", rank, stage);
        check(stage, HcclChannelAcquire(comm, COMM_ENGINE_AIV, &desc, 1, &channel));
        channel_created = true;
        stage = "get_remote_memory";
        CommMem* remote = nullptr;
        char** tags = nullptr;
        check(stage, HcclChannelGetRemoteMems(comm, channel, &remote_count, &remote, &tags));
        if (remote_count > 4096 || (remote_count && (!remote || !tags)))
            throw std::runtime_error("invalid_remote_memory_array");
        for (uint32_t i = 0; i < remote_count; ++i) {
            if (tags[i] && std::strcmp(tags[i], "arcvexa-ubmem-probe") == 0 && remote[i].size == bytes && remote[i].addr)
                ++matches;
        }
        if (matches != 1) throw std::runtime_error("remote_registration_not_unique");
        mapped = true;
        stage = "peer_mapping_agreement";
        std::ofstream(folder / ("mapped-" + std::to_string(rank))).put('1');
        wait_file(folder / ("mapped-" + std::to_string(1 - rank)));
    } catch (const std::exception& exc) {
        error = exc.what();
        for (char& c : error) if (c == '"' || c == '\\' || static_cast<unsigned char>(c) < 32) c = '_';
    }
    // 注册句柄由通信域持有；先销毁通道和通信域，再释放其引用的设备内存。
    if (channel_created) destroy_channel = HcclChannelDestroy(comm, &channel, 1);
    if (comm) destroy_comm = HcclCommDestroy(comm);
    if (memory && destroy_channel == 0 && destroy_comm == 0) free_memory = aclrtFree(memory);
    else if (memory) free_memory = -1;
    if (acl_initialized) finalize = aclFinalize();
    const bool cleanup = destroy_channel == 0 && destroy_comm == 0 && free_memory == 0 && finalize == 0;
    const bool ok = error.empty() && mapped && cleanup;
    std::printf("{\"probe\":\"hccl-ubmem\",\"rank\":%d,\"status\":\"%s\",\"last_stage\":\"%s\","
                "\"error\":\"%s\",\"mapping_resolved\":%s,\"matching_registrations\":%u,\"remote_count\":%u,"
                "\"cleanup_completed\":%s,\"destroy_channel\":%d,\"destroy_comm\":%d,\"free_memory\":%d,\"finalize\":%d}\n",
                rank, ok ? "passed" : "failed", stage, error.c_str(), mapped ? "true" : "false", matches, remote_count,
                cleanup ? "true" : "false", destroy_channel, destroy_comm, free_memory, finalize);
    return ok ? 0 : 1;
}
