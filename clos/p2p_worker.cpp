/*
 * Copyright (c) 2026 TileXR Project.
 * 创建两 rank 的 TileXR memory domain，使用独立 AICore binary 测量单向 MTE 写入。
 * sender 计时包含 Host launch 和 stream 完成；双方通过有界 Host AllGather 交换阶段状态。
 * 本文件持有 communicator、stream、输入和 binary 注册，按依赖顺序检查并释放本轮资源。
 */
#include <tilexr/comm/api.h>
#include <acl/acl.h>
#include "runtime/kernel.h"
#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstring>
#include <fstream>
#include <iostream>
#include <iterator>
#include <stdexcept>
#include <string>
#include <vector>

// 与固定版本 comm_wrap.cpp 的 C++ 导出签名一致；此测试不修改生产公共 API。
int TileXRCommHostAllGatherTimeout(TileXRCommPtr comm, const void* sendBuf,
    size_t sendBytes, void* recvBuf, uint32_t timeoutMs);

namespace {
void Check(int result, const char* step)
{
    if (result != 0) {
        const char* recent = aclGetRecentErrMsg();
        std::cerr << "P2P_ERROR step=" << step << " ret=" << result
                  << " recent=" << (recent == nullptr ? "" : recent) << std::endl;
        throw std::runtime_error(step);
    }
}

struct Resources {
    bool acl = false;
    bool selected = false;
    int device = -1;
    TileXRCommPtr comm = nullptr;
    aclrtStream stream = nullptr;
    void* input = nullptr;
    void* binary = nullptr;
    std::vector<unsigned char> code;
    bool cleaned = false;
    bool Cleanup()
    {
        if (cleaned) return true;
        cleaned = true;
        bool ok = true;
        auto record = [&](const char* name, int result) {
            std::cout << "P2P_CLEANUP name=" << name << " ret=" << result << std::endl;
            ok = result == 0 && ok;
        };
        if (stream != nullptr) {
            const int sync = aclrtSynchronizeStreamWithTimeout(stream, 30000);
            record("stream_sync", sync);
            if (sync != 0) {
                std::cerr << "P2P_CLEANUP_UNCONFIRMED stream completion unknown; retaining dependent resources" << std::endl;
                return false;
            }
        }
        if (binary != nullptr) { record("binary_unregister", rtDevBinaryUnRegister(binary)); binary = nullptr; }
        if (input != nullptr) { record("input_free", aclrtFree(input)); input = nullptr; }
        if (comm != nullptr) { record("comm_destroy", TileXRCommDestroy(comm)); comm = nullptr; }
        if (stream != nullptr) { record("stream_destroy", aclrtDestroyStream(stream)); stream = nullptr; }
        if (selected) { record("device_context_release", aclrtResetDevice(device)); selected = false; }
        if (acl) { record("acl_finalize", aclFinalize()); acl = false; }
        return ok;
    }
    ~Resources() { Cleanup(); }
};

void Agree(TileXRCommPtr comm, int value)
{
    int values[2] = {-1, -1};
    Check(TileXRCommHostAllGatherTimeout(comm, &value, sizeof(value), values, 30000), "host_stage_exchange");
    if (values[0] != value || values[1] != value) throw std::runtime_error("peer_stage_or_data_error");
}

struct KernelArgs {
    void* source;
    void* destination;
    uint64_t bytes;
    uint32_t loops;
    uint32_t padding;
};
static_assert(sizeof(KernelArgs) == 32, "kernel_argument_abi");
}

int main(int argc, char** argv)
{
    if (argc != 11) {
        std::cerr << "usage: worker rank device sender bytes aiv loops warmup samples domain kernel" << std::endl;
        return 2;
    }
    const int rank = std::stoi(argv[1]);
    const int device = std::stoi(argv[2]);
    const int sender = std::stoi(argv[3]);
    const uint64_t bytes = std::stoull(argv[4]);
    const uint32_t aiv = static_cast<uint32_t>(std::stoul(argv[5]));
    const uint32_t loops = static_cast<uint32_t>(std::stoul(argv[6]));
    const int warmup = std::stoi(argv[7]);
    const int samples = std::stoi(argv[8]);
    const int domain = std::stoi(argv[9]);
    Resources resource;
    resource.device = device;
    int status = 1;
    try {
        if (rank < 0 || rank > 1 || sender < 0 || sender > 1 || aiv == 0 || loops == 0 ||
            bytes == 0 || bytes % (32 * aiv) != 0 || bytes > 64ULL * 1024 * 1024) {
            throw std::runtime_error("invalid_arguments");
        }
        Check(aclInit(nullptr), "acl_init"); resource.acl = true;
        Check(aclrtSetDevice(device), "set_device"); resource.selected = true;
        int64_t available = 0;
        Check(aclrtGetDeviceInfo(device, ACL_DEV_ATTR_VECTOR_CORE_NUM, &available), "query_aiv_count");
        if (available < aiv) throw std::runtime_error("requested_aiv_exceeds_hardware");
        Check(aclrtCreateStream(&resource.stream), "create_stream");
        Check(TileXRCommInitRankMemoryDomainWithSize(domain, 66, 2, rank, &resource.comm), "memory_domain_init");
        TileXR::CommArgs* args = nullptr;
        Check(TileXRGetCommArgsHost(resource.comm, args), "get_comm_args");
        if (args == nullptr || args->peerMems[0] == nullptr || args->peerMems[1] == nullptr) {
            throw std::runtime_error("peer_mapping_missing");
        }
        auto own = args->peerMems[rank] + TileXR::IPC_DATA_OFFSET;
        auto remote = args->peerMems[1-rank] + TileXR::IPC_DATA_OFFSET + 64;
        const size_t words = static_cast<size_t>(bytes / 4);
        std::vector<uint32_t> expected(words);
        for (size_t index = 0; index < words; ++index) expected[index] =
            static_cast<uint32_t>(index * 2654435761ULL) ^ 0x51C105A5U;
        Check(aclrtMalloc(&resource.input, bytes, ACL_MEM_MALLOC_HUGE_FIRST), "input_alloc");
        Check(aclrtMemcpy(resource.input, bytes, expected.data(), bytes, ACL_MEMCPY_HOST_TO_DEVICE), "input_upload");
        const void* signature = reinterpret_cast<const void*>(0x7C105000ULL);
        if (rank == sender) {
            std::ifstream file(argv[10], std::ios::binary);
            resource.code.assign(std::istreambuf_iterator<char>(file), {});
            if (resource.code.empty()) throw std::runtime_error("kernel_binary_missing");
            rtDevBinary_t binary {};
            binary.data = resource.code.data(); binary.length = static_cast<uint32_t>(resource.code.size());
            binary.magic = 0x41415246; binary.version = 0;
            Check(rtDevBinaryRegister(&binary, &resource.binary), "binary_register");
            Check(rtFunctionRegister(resource.binary, signature, "clos_p2p_kernel", "clos_p2p_kernel", 0), "function_register");
        }
        std::vector<uint32_t> received(words + 32);
        for (int iteration = 0; iteration < warmup + samples; ++iteration) {
            if (rank != sender) Check(aclrtMemset(own, bytes + 128, 0xA5, bytes + 128), "receiver_reset");
            Agree(resource.comm, iteration * 3 + 1);
            double seconds = 0;
            if (rank == sender) {
                KernelArgs kernel {resource.input, remote, bytes, loops, 0};
                rtArgsEx_t packed {}; packed.args = &kernel; packed.argsSize = sizeof(kernel);
                rtTaskCfgInfo_t config {}; config.schemMode = 1;
                const auto start = std::chrono::steady_clock::now();
                Check(rtKernelLaunchWithFlagV2(signature, aiv, &packed, nullptr,
                    static_cast<rtStream_t>(resource.stream), 0, &config), "kernel_launch");
                Check(aclrtSynchronizeStreamWithTimeout(resource.stream, 30000), "kernel_stream_sync");
                seconds = std::chrono::duration<double>(std::chrono::steady_clock::now() - start).count();
            }
            Agree(resource.comm, iteration * 3 + 2);
            bool correct = true;
            if (rank != sender) {
                Check(aclrtMemcpy(received.data(), bytes + 128, own, bytes + 128, ACL_MEMCPY_DEVICE_TO_HOST), "receiver_download");
                correct = std::all_of(received.begin(), received.begin() + 16, [](uint32_t x) { return x == 0xA5A5A5A5U; }) &&
                    std::all_of(received.end() - 16, received.end(), [](uint32_t x) { return x == 0xA5A5A5A5U; }) &&
                    std::equal(expected.begin(), expected.end(), received.begin() + 16);
                std::cout << "P2P_CHECK {\"rank\":" << rank << ",\"iteration\":" << iteration
                          << ",\"payload_and_guards_ok\":" << (correct ? "true" : "false") << "}" << std::endl;
            }
            Agree(resource.comm, correct ? iteration * 3 + 3 : -1);
            if (rank == sender) std::cout << "P2P_SAMPLE {\"rank\":" << rank << ",\"iteration\":" << iteration
                << ",\"warmup\":" << (iteration < warmup ? "true" : "false")
                << ",\"bytes\":" << bytes << ",\"loops\":" << loops
                << ",\"seconds\":" << seconds << ",\"gbps\":" << bytes * static_cast<double>(loops) / seconds / 1e9 << "}" << std::endl;
        }
        status = 0;
    } catch (const std::exception& error) {
        std::cerr << "P2P_EXCEPTION rank=" << rank << " reason=" << error.what() << std::endl;
    }
    const bool cleanup = resource.Cleanup();
    std::cout << "P2P_EXIT {\"rank\":" << rank << ",\"device\":" << device
              << ",\"cleanup_ok\":" << (cleanup ? "true" : "false")
              << ",\"status\":" << (status == 0 && cleanup ? 0 : 1) << "}" << std::endl;
    return status == 0 && cleanup ? 0 : 1;
}
