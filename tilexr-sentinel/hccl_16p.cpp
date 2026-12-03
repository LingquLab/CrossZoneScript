#include <acl/acl.h>
#include <hccl/hccl.h>
#include <hccl/hccl_comm.h>
#include <algorithm>
#include <array>
#include <cstdio>
#include <chrono>
#include <cerrno>
#include <string>
#include <fstream>
#include <thread>
#include <cstdlib>
#include <csignal>
#include <pthread.h>
#include <sys/mman.h>
#include <sys/wait.h>
#include <unistd.h>
#include <vector>

constexpr int kRanks = 16;
constexpr int kLocalRanks = 8;
constexpr int kWords = 512;
constexpr int kWarmup = 30;
constexpr int kIterations = 300;
constexpr int kSamples = 5;
struct Shared {
    float sample[kRanks][kSamples];
};

void Check(int status, const char *name, int rank)
{
    if (status != 0) {
        std::fprintf(stderr, "rank %d %s => %d\n", rank, name, status);
        std::_Exit(1);
    }
}

void Ready(const std::string &directory, int phase, int rank)
{
    const std::string gate = directory + "/ready-" + std::to_string(phase) + "-";
    std::ofstream marker(gate + std::to_string(rank));
    Check(marker ? 0 : 1, "publish ready", rank);
    marker.close();
    const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(12);
    for (;;) {
        int peer = 0;
        while (peer < kRanks && access((gate + std::to_string(peer)).c_str(), F_OK) == 0) ++peer;
        if (peer == kRanks) return;
        Check(std::chrono::steady_clock::now() < deadline ? 0 : 1, "ready deadline", rank);
        std::this_thread::sleep_for(std::chrono::milliseconds(1));
    }
}

void Run(Shared &state, int rank, const std::string &directory)
{
    Check(aclInit(nullptr), "aclInit", rank);
    Check(aclrtSetDevice(rank % kLocalRanks), "aclrtSetDevice", rank);
    Check(aclrtSetOpWaitTimeout(8), "op timeout", rank);
    HcclComm comm = nullptr;
    HcclRootInfo root;
    const std::string rootPath = directory + "/root-info";
    if (rank == 0) {
        Check(HcclGetRootInfo(&root), "HcclGetRootInfo", rank);
        std::ofstream stream(rootPath, std::ios::binary);
        stream.write(reinterpret_cast<const char *>(&root), sizeof(root));
        stream.close();
        Check(stream ? 0 : 1, "publish HCCL root", rank);
    }
    Ready(directory, 0, rank);
    if (rank != 0) {
        std::ifstream stream(rootPath, std::ios::binary);
        stream.read(reinterpret_cast<char *>(&root), sizeof(root));
        Check(stream ? 0 : 1, "read HCCL root", rank);
    }
    Check(HcclCommInitRootInfo(kRanks, &root, rank, &comm), "HCCL init", rank);
    aclrtStream stream;
    Check(aclrtCreateStream(&stream), "stream", rank);
    std::array<uint32_t, kRanks * kWords> input;
    for (int peer = 0; peer < kRanks; ++peer) {
        for (int word = 0; word < kWords; ++word) {
            input[peer * kWords + word] = 2026U + rank * 1000003U + peer * 10007U + word * 97U;
        }
    }
    void *send, *recv;
    Check(aclrtMalloc(&send, sizeof(input), ACL_MEM_MALLOC_HUGE_FIRST), "send allocation", rank);
    Check(aclrtMalloc(&recv, sizeof(input), ACL_MEM_MALLOC_HUGE_FIRST), "recv allocation", rank);
    Check(aclrtMemcpy(send, sizeof(input), input.data(), sizeof(input), ACL_MEMCPY_HOST_TO_DEVICE), "copy input", rank);
    auto submit = [&] {
        Check(HcclAlltoAll(send, kWords, HCCL_DATA_TYPE_INT32, recv, kWords, HCCL_DATA_TYPE_INT32, comm, stream), "launch", rank);
    };
    auto validate = [&] {
        decltype(input) output;
        Check(aclrtMemcpy(output.data(), sizeof(output), recv, sizeof(output), ACL_MEMCPY_DEVICE_TO_HOST), "read", rank);
        for (int src = 0; src < kRanks; ++src) {
            for (int word = 0; word < kWords; ++word) {
                if (output[src*kWords + word] != uint32_t(2026U + src * 1000003U + rank * 10007U + word * 97U)) {
                    std::fprintf(stderr, "rank %d mismatch src %d word %d\n", rank, src, word);
                    std::_Exit(1);
                }
            }
        }
    };
    Ready(directory, 1, rank);
    submit();
    Check(aclrtSynchronizeStream(stream), "precheck", rank);
    validate();
    for (int i = 0; i < kWarmup; ++i) submit();
    Check(aclrtSynchronizeStream(stream), "warmup", rank);
    for (int i = 0; i < kSamples; ++i) {
        Check(aclrtMemset(recv, sizeof(input), 0xa5, sizeof(input)), "reset", rank);
        Ready(directory, i + 2, rank);
        const auto begin = std::chrono::steady_clock::now();
        for (int iteration = 0; iteration < kIterations; ++iteration) submit();
        Check(aclrtSynchronizeStream(stream), "batch sync", rank);
        state.sample[rank][i] = std::chrono::duration<double, std::micro>(
            std::chrono::steady_clock::now() - begin).count() / kIterations;
        validate();
    }
    Ready(directory, kSamples + 2, rank);
    Check(aclrtFree(recv), "free recv", rank);
    Check(aclrtFree(send), "free send", rank);
    Check(aclrtDestroyStream(stream), "free stream", rank);
    Check(HcclCommDestroy(comm), "free comm", rank);
    Check(aclFinalize(), "aclFinalize", rank);
}

int main(int argc, char **argv)
{
    if (argc != 3) return 2;
    const int base = std::atoi(argv[1]);
    if (base != 0 && base != kLocalRanks) return 2;
    const std::string directory(argv[2]);
    auto *state = static_cast<Shared *>(mmap(nullptr, sizeof(Shared), PROT_READ | PROT_WRITE,
        MAP_SHARED | MAP_ANONYMOUS, -1, 0));
    if (state == MAP_FAILED) return 1;
    std::array<pid_t, kLocalRanks> children{};
    auto stop_children = [&] {
        for (pid_t pid : children) if (pid > 0) kill(pid, SIGTERM);
        for (pid_t pid : children) if (pid > 0) waitpid(pid, nullptr, 0);
    };
    for (int rank = 0; rank < kLocalRanks; ++rank) {
        const pid_t pid = fork();
        if (pid == 0) {
            Run(*state, base + rank, directory);
            std::_Exit(0);
        }
        if (pid < 0) { stop_children(); return 1; }
        children[rank] = pid;
    }
    for (int rank = 0; rank < kLocalRanks; ++rank) {
        int status = 0;
        const pid_t pid = wait(&status);
        for (auto &child : children) if (child == pid) child = 0;
        if (pid < 0 || status != 0) { stop_children(); return 1; }
    }
    for (int rank = base; rank < base + kLocalRanks; ++rank) {
        std::printf("RANK %d", rank);
        for (int batch = 0; batch < kSamples; ++batch) std::printf(" %.3f", state->sample[rank][batch]);
        std::printf("\n");
    }
}
