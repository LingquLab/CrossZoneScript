#include "ubx/sender_plan.h"
#include "acl/acl.h"
#include "runtime/rt.h"
#include <array>
#include <cstddef>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
constexpr uint32_t kBs = 32, kRanks = 32, kCores = 16, kWarmup = 10, kMeasured = 50;
constexpr size_t kRouteBytes = kBs * ubx::kTopK * sizeof(uint32_t);
constexpr size_t kWeights = kBs * ubx::kHiddenScalesBytes;
constexpr size_t kFlags = kWeights + kBs * ubx::kWeightBytes;
constexpr size_t kStaging = 128 * 1024;
constexpr size_t kPayload = 2 * 1024 * 1024;
constexpr size_t kQueueStride = 8192 * 64;
using Sample = std::array<uint64_t, 8>;
using Output = std::array<Sample, kCores>;
struct Args {
    ubx::SenderLaunchArgs sender;
    uint64_t epoch, output, reserved;
};
static_assert(offsetof(Args, epoch) == 72 && sizeof(Args) == 96);

void Check(int code, const char* stage) {
    if (code) throw std::runtime_error(std::string(stage) + ": " + std::to_string(code));
}
std::vector<char> Read(const char* path) {
    std::ifstream file(path, std::ios::binary);
    if (!file) throw std::runtime_error("read " + std::string(path));
    return {std::istreambuf_iterator<char>(file), std::istreambuf_iterator<char>()};
}
class DeviceBuffer {
public:
    explicit DeviceBuffer(size_t bytes) : bytes_(bytes) {
        Check(aclrtMalloc(&ptr_, bytes, ACL_MEM_MALLOC_HUGE_FIRST), "allocate GM");
        Check(aclrtMemset(ptr_, bytes, 0, bytes), "clear GM");
    }
    ~DeviceBuffer() { aclrtFree(ptr_); }
    uint64_t Address() const { return reinterpret_cast<uint64_t>(ptr_); }
    void Upload(const void* data, size_t bytes) {
        Check(aclrtMemcpy(ptr_, bytes_, data, bytes, ACL_MEMCPY_HOST_TO_DEVICE), "upload GM");
    }
    void Download(void* data, size_t bytes) const {
        Check(aclrtMemcpy(data, bytes, ptr_, bytes, ACL_MEMCPY_DEVICE_TO_HOST), "download GM");
    }
private:
    void* ptr_ = nullptr;
    size_t bytes_;
};
class Module {
public:
    explicit Module(const char* path) : image_(Read(path)) {
        rtDevBinary_t binary{};
        binary.magic = 0x41415246U;
        binary.data = image_.data();
        binary.length = image_.size();
        Check(rtDevBinaryRegister(&binary, &handle_), "register ELF");
        const char* name = "ubx_sender_doorbell_bench";
        Check(rtFunctionRegister(handle_, &signature_, name, name, 0U), "register function");
    }
    ~Module() { rtDevBinaryUnRegister(handle_); }
    void Launch(uint64_t address, aclrtStream stream) const {
        rtArgsEx_t args{};
        args.args = &address;
        args.argsSize = sizeof(address);
        rtTaskCfgInfo_t task{};
        Check(rtKernelLaunchWithFlagV2(&signature_, kCores, &args, nullptr,
            static_cast<rtStream_t>(stream), 0U, &task), "send launch");
    }
private:
    std::vector<char> image_;
    void* handle_ = nullptr;
    uint64_t signature_ = 0;
};
void Run(const char* base, const char* copy, const char* fixture, aclrtStream stream) {
    const auto routes = Read(fixture);
    if (routes.size() != kRanks * kRouteBytes) throw std::runtime_error("fixture size");
    DeviceBuffer route(routes.size()), payload(kPayload), upperPayload(kPayload), state(kCores * 64),
        sq(kCores * kQueueStride), cq(kCores * kQueueStride),
        pending(kCores * 8192 * sizeof(uint64_t)), views(kCores * sizeof(TileXRRDMADeviceView)),
        epoch(32), output(sizeof(Output)), deviceArgs(sizeof(Args) * kRanks * 2);
    route.Upload(routes.data(), routes.size());
    const std::vector<uint8_t> input(kFlags, 0x39U);
    payload.Upload(input.data(), input.size());
    upperPayload.Upload(input.data(), input.size());
    std::array<TileXRRDMADeviceView, kCores> queueViews{};
    for (uint32_t core = 0; core < kCores; ++core) {
        auto& view = queueViews[core];
        view.version = TILEXR_RDMA_DEVICE_VERSION;
        view.structBytes = sizeof(view);
        view.localAddress = core < kCores / 2 ? payload.Address() : upperPayload.Address();
        view.localBytes = kPayload;
        view.remoteAddress = payload.Address();
        view.remoteBytes = kPayload;
        view.localKey = view.remoteKey = 1U;
        auto& queue = view.queue;
        queue.sq = sq.Address() + core * kQueueStride;
        queue.cq = cq.Address() + core * kQueueStride;
        queue.state = state.Address() + core * 64U;
        queue.doorbell = queue.sq;
        queue.doorbellBytes = 2048U;
        queue.sqDepth = queue.cqDepth = queue.pendingCapacity = 8192U;
        queue.sqEntryBytes = queue.cqEntryBytes = 64U;
        queue.qpn = queue.cqn = core + 1U;
        queue.dbMode = TILEXR_RDMA_DB_HARD;
        queue.queueAbi = TILEXR_RDMA_QUEUE_ABI_UBNIC_V2;
        queue.maxSendSge = 3U;
        queue.maxSendWr = 8191U;
        queue.pendingBatches = pending.Address() + uint64_t(core) * 8192U * sizeof(uint64_t);
    }
    views.Upload(queueViews.data(), sizeof(queueViews));
    std::array<Args, kRanks * 2> args{};
    for (uint32_t rank = 0; rank < kRanks; ++rank) {
        for (uint32_t variant = 0; variant < 2; ++variant) {
            auto& arg = args[rank * 2 + variant];
            const uint64_t inputBase = variant ? payload.Address() : 0U;
            arg.sender = {route.Address() + rank * kRouteBytes, views.Address(),
                {rank, kBs, {inputBase, 0U, inputBase + kWeights,
                    variant ? kStaging : kFlags, 0U, 0U}}};
            arg.epoch = epoch.Address();
            arg.output = output.Address();
        }
    }
    deviceArgs.Upload(args.data(), sizeof(args));
    const Module modules[] = {Module(base), Module(copy)};
    for (uint32_t round = 0; round < kWarmup + kMeasured; ++round) {
        for (uint32_t rank = 0; rank < kRanks; ++rank) {
            for (uint32_t order = 0; order < 2; ++order) {
                const uint32_t variant = order ^ ((rank + round) % 2U);
                modules[variant].Launch(deviceArgs.Address() + (rank * 2 + variant) * sizeof(Args), stream);
                Check(aclrtSynchronizeStream(stream), "send synchronize");
                Output samples{};
                output.Download(samples.data(), sizeof(samples));
                if (round < kWarmup) continue;
                for (uint32_t core = 0; core < kCores; ++core) {
                    std::printf("%u,%u,%u,%u", round, rank, variant, core);
                    for (auto tick : samples[core]) std::printf(",%llu", static_cast<unsigned long long>(tick));
                    std::putchar('\n');
                }
            }
        }
    }
}
}

int main(int argc, char** argv) {
    if (argc != 5) return 2;
    try {
        Check(aclInit(nullptr), "ACL init");
        const int device = std::stoi(argv[1]);
        Check(aclrtSetDevice(device), "set device");
        aclrtStream stream = nullptr;
        Check(aclrtCreateStream(&stream), "create stream");
        Run(argv[2], argv[3], argv[4], stream);
        Check(aclrtDestroyStream(stream), "destroy stream");
        Check(aclrtResetDevice(device), "release ACL device context");
        Check(aclFinalize(), "ACL finalize");
        return 0;
    } catch (const std::exception& error) {
        std::fprintf(stderr, "%s\n", error.what());
        return 1;
    }
}
