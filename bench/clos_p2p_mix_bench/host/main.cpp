/* Copyright (c) 2026 TileXR Project.
 * P2P CLOS-only URMA + MEM split-core mixed-ratio bandwidth benchmark.
 *
 * - URMA: 1 AIV core per QP (default 16 six-port + 8 two-port = 24 cores, 3:1 traffic split),
 *         single-SGE WRITE, 2-stage double-buffered WQE build + tail fenced CQE.
 * - MEM : N AIV cores (default 32), dynamic multi-slot pipelined MTE2->MTE3 remote HBM write.
 * - FullMesh: 0 bytes (strictly cross-node P2P CLOS only).
 * - Batches all cases in a single process, reusing communicator, Shared QPs, peer memory, and clock.
 */
#include "abi.h"
#include "tools/socket/tilexr_sock_exchange.h"
#include <acl/acl.h>
#include <runtime/kernel.h>
#include <tilexr/comm/api.h>
#include <tilexr/comm/udma/types.h>
#include <tilexr/diagnostics/timestamp.h>

#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <limits>
#include <sstream>
#include <stdexcept>
#include <string>
#include <thread>
#include <unordered_set>
#include <vector>

namespace ClosP2pBench {
namespace {

constexpr int kCommDomain = 11;
constexpr int kExchangeDomain = 12;
constexpr int kClockDomain = 13;
constexpr uint32_t kTimeoutMs = 30000;
constexpr uint64_t kL2BustBytes = 128ULL << 20;

void Require(bool cond, const std::string &msg)
{
    if (!cond) {
        throw std::runtime_error(msg);
    }
}

void Check(int code, const char *stage)
{
    if (code != 0) {
        throw std::runtime_error(std::string(stage) + " failed, code=" + std::to_string(code));
    }
}

class DeviceBuffer {
public:
    DeviceBuffer() = default;
    explicit DeviceBuffer(size_t bytes) { Resize(bytes); }
    ~DeviceBuffer()
    {
        if (ptr) {
            aclrtFree(ptr);
        }
    }
    DeviceBuffer(const DeviceBuffer &) = delete;
    DeviceBuffer &operator=(const DeviceBuffer &) = delete;

    void Resize(size_t bytes)
    {
        if (bytes == 0 || bytes <= cap_) {
            return;
        }
        if (ptr) {
            Check(aclrtFree(ptr), "aclrtFree");
            ptr = nullptr;
            cap_ = 0;
        }
        Check(aclrtMalloc(&ptr, bytes, ACL_MEM_MALLOC_NORMAL_ONLY), "aclrtMalloc");
        cap_ = bytes;
    }

    void Upload(const void *src, size_t bytes)
    {
        if (bytes == 0) {
            return;
        }
        Resize(bytes);
        Check(aclrtMemcpy(ptr, bytes, src, bytes, ACL_MEMCPY_HOST_TO_DEVICE), "aclrtMemcpy H2D");
    }

    void *ptr = nullptr;

private:
    size_t cap_ = 0;
};

void Download(void *dst, size_t bytes, uint64_t devAddr)
{
    Check(aclrtMemcpy(dst, bytes, reinterpret_cast<void *>(devAddr), bytes, ACL_MEMCPY_DEVICE_TO_HOST),
        "aclrtMemcpy D2H");
}

template <class T>
T ReadDevice(uint64_t devAddr)
{
    T val{};
    Download(&val, sizeof(T), devAddr);
    return val;
}

class AivKernel {
public:
    AivKernel(const std::string &elfPath, const std::string &entry)
    {
        std::ifstream ifs(elfPath, std::ios::binary);
        Require(bool(ifs), "failed to open AIV ELF: " + elfPath);
        image_.assign(std::istreambuf_iterator<char>(ifs), std::istreambuf_iterator<char>());
        rtDevBinary_t bin{};
        bin.magic = RT_DEV_BINARY_MAGIC_ELF_AIVEC;
        bin.data = image_.data();
        bin.length = image_.size();
        Check(rtDevBinaryRegister(&bin, &handle_), "rtDevBinaryRegister");
        Check(rtFunctionRegister(handle_, &sig_, entry.c_str(), entry.c_str(), 0), "rtFunctionRegister");
    }
    ~AivKernel()
    {
        if (handle_) {
            rtDevBinaryUnRegister(handle_);
        }
    }
    AivKernel(const AivKernel &) = delete;
    AivKernel &operator=(const AivKernel &) = delete;

    void Launch(aclrtStream stream, uint32_t blocks, const DeviceBuffer &cores,
        const DeviceBuffer &batches, const DeviceBuffer &columns, const DeviceBuffer &timings)
    {
        struct {
            uint64_t ptrs[4];
        } args{{
            reinterpret_cast<uint64_t>(cores.ptr),
            reinterpret_cast<uint64_t>(batches.ptr),
            reinterpret_cast<uint64_t>(columns.ptr),
            reinterpret_cast<uint64_t>(timings.ptr),
        }};
        rtArgsEx_t launch{};
        launch.args = &args;
        launch.argsSize = sizeof(args);
        rtTaskCfgInfo_t task{};
        task.schemMode = 1;
        task.localMemorySize = 192 * 1024;
        Check(rtKernelLaunchWithFlagV2(&sig_, blocks, &launch, nullptr, stream, 0, &task),
            "rtKernelLaunchWithFlagV2");
    }

private:
    std::vector<char> image_;
    void *handle_ = nullptr;
    uint8_t sig_ = 0;
};

void Barrier(TileXR::TileXRSockExchange &exchange, uint32_t world)
{
    const uint8_t ready = 1;
    std::vector<uint8_t> all(world);
    Check(exchange.AllGather(&ready, 1, all.data(), kTimeoutMs), "Barrier AllGather");
}

class StartClock {
public:
    StartClock(uint32_t rank, uint32_t world, aclrtStream stream,
        TileXR::TileXRSockExchange &exchange, uint32_t leadMs)
        : rank_(rank), leadMs_(leadMs), stream_(stream), exchange_(exchange),
          targets_(world), states_(world), timestamp_(sizeof(TileXRTimestampRecord))
    {
        Check(TileXRCommInitRankMemoryDomain(kClockDomain, world, rank, &comm_),
            "TileXRCommInitRankMemoryDomain(clock)");
        TileXRStragglerConfig cfg{};
        Check(TileXRStragglerConfigDefault(&cfg), "TileXRStragglerConfigDefault");
        Check(setenv("TILEXR_CLOCK_DRIFT_WINDOW_US", "100000", 0), "setenv TILEXR_CLOCK_DRIFT_WINDOW_US");
        Check(TileXRStragglerCreate(comm_, &cfg, &detector_), "TileXRStragglerCreate");
        Train();
    }

    void Enqueue(uint64_t marker)
    {
        int64_t target = 0;
        if (rank_ == 0) {
            auto *devRec = static_cast<TileXRTimestampRecord *>(timestamp_.ptr);
            Check(TileXRRecordTimestamp(stream_, marker, devRec), "TileXRRecordTimestamp");
            Check(aclrtSynchronizeStreamWithTimeout(stream_, kTimeoutMs), "sync clock sample");
            const auto rec = ReadDevice<TileXRTimestampRecord>(reinterpret_cast<uint64_t>(devRec));
            Require(rec.recordId == marker && rec.localCycle != 0, "invalid rank0 clock record");
            int64_t refCycle = 0;
            Check(TileXRClockCorrectCycle(&model_, rec.localCycle, &refCycle), "TileXRClockCorrectCycle");
            target = refCycle + int64_t(model_.cyclesPerSecond) * int64_t(leadMs_) / 1000;
        }
        Check(exchange_.AllGather(&target, 1, targets_.data(), kTimeoutMs), "AllGather clock target");
        Check(TileXRClockSleepAt(detector_, targets_.front(), stream_), "TileXRClockSleepAt");
    }

    uint64_t CyclesPerSecond() const { return model_.cyclesPerSecond; }

    void Close()
    {
        if (detector_) {
            Check(TileXRStragglerDestroy(detector_), "TileXRStragglerDestroy");
            detector_ = nullptr;
        }
        if (comm_) {
            Check(TileXRCommDestroy(comm_), "TileXRCommDestroy(clock)");
            comm_ = nullptr;
        }
    }

private:
    void Train()
    {
        const auto started = std::chrono::steady_clock::now();
        for (;;) {
            TileXRClockSyncResult res{};
            Check(TileXRClockSynchronize(detector_, stream_, &res), "TileXRClockSynchronize");
            Check(TileXRClockGetDriftModel(detector_, rank_, &model_), "TileXRClockGetDriftModel");
            Check(exchange_.AllGather(&model_.state, 1, states_.data(), kTimeoutMs), "AllGather clock state");
            if (std::all_of(states_.begin(), states_.end(), [](uint32_t s) {
                    return s == TILEXR_CLOCK_DRIFT_READY;
                })) {
                return;
            }
            Require(std::all_of(states_.begin(), states_.end(), [](uint32_t s) {
                return s == TILEXR_CLOCK_DRIFT_COLLECTING || s == TILEXR_CLOCK_DRIFT_READY;
            }), "clock model failed to reach READY");
            Require(std::chrono::steady_clock::now() - started <
                std::chrono::microseconds(model_.requestedWindowUs) + std::chrono::seconds(5),
                "clock drift training timeout");
            std::this_thread::sleep_for(std::chrono::milliseconds(1));
        }
    }

    uint32_t rank_;
    uint32_t leadMs_;
    aclrtStream stream_;
    TileXR::TileXRSockExchange &exchange_;
    std::vector<int64_t> targets_;
    std::vector<uint32_t> states_;
    DeviceBuffer timestamp_;
    TileXRCommPtr comm_ = nullptr;
    TileXRStraggler detector_ = nullptr;
    TileXRClockDriftModel model_{};
};

struct HardwareQp {
    uint32_t qpIdx = 0;
    uint32_t role = kRoleIdle;
    TileXR::UDMAWQCtx sq{};
    TileXR::UDMACQCtx cq{};
    uint32_t sqDepth = 0;
    uint32_t head = 0;
    uint32_t tail = 0;
    TileXR::UDMAMemInfo peerMem{};
    std::array<uint32_t, 4> peerEid{};
    uint64_t peerUrmaBase = 0;
};

struct CaseSpec {
    std::string key;
    uint64_t totalBytes = 0;
    uint32_t chunkBytes = 0;
    uint32_t memPct = 0;
    uint32_t activeCards = 0; // 0 => world/2
    bool bidirectional = false;
};

struct Options {
    uint32_t rank = 0;
    uint32_t world = 0;
    uint32_t device = 0;
    uint32_t six = 16;
    uint32_t two = 8;
    uint32_t memCores = 32;
    uint32_t batch = 8;
    uint32_t sqDepth = 0;
    uint32_t warmup = 5;
    uint32_t samples = 10;
    uint32_t clockLeadMs = 30;
    bool contiguousSplit = false;
    bool verify = true;
    std::string elfPath;
    std::string casesPath;
    std::vector<CaseSpec> cases;
};

uint64_t PayloadWord(uint32_t senderRank, uint32_t slot, uint64_t wordIdx)
{
    uint64_t v = (uint64_t(senderRank + 1U) << 48) ^ (uint64_t(slot + 1U) << 32) ^ wordIdx;
    v = (v ^ (v >> 30)) * 0xBF58476D1CE4E5B9ULL;
    v = (v ^ (v >> 27)) * 0x94D049BB133111EBULL;
    return v ^ (v >> 31);
}

void FillSourceSlots(uint64_t baseAddr, uint32_t rank, uint32_t slots, uint64_t totalBytes)
{
    const uint64_t wordsPerSlot = totalBytes / sizeof(uint64_t);
    std::vector<uint64_t> hostBuf(wordsPerSlot);
    for (uint32_t slot = 0; slot < slots; ++slot) {
        for (uint64_t w = 0; w < wordsPerSlot; ++w) {
            hostBuf[w] = PayloadWord(rank, slot, w);
        }
        Check(aclrtMemcpy(reinterpret_cast<void *>(baseAddr + uint64_t(slot) * totalBytes),
            totalBytes, hostBuf.data(), totalBytes, ACL_MEMCPY_HOST_TO_DEVICE),
            "FillSourceSlots H2D");
    }
}

bool VerifyRecvSlot(uint64_t recvAddr, uint32_t expectedSender, uint32_t slot,
    uint64_t totalBytes, uint64_t &firstBadWord, uint64_t &gotVal, uint64_t &expVal)
{
    const uint64_t words = totalBytes / sizeof(uint64_t);
    std::vector<uint64_t> hostBuf(words);
    Download(hostBuf.data(), totalBytes, recvAddr);
    for (uint64_t w = 0; w < words; ++w) {
        const uint64_t exp = PayloadWord(expectedSender, slot, w);
        if (hostBuf[w] != exp) {
            firstBadWord = w;
            gotVal = hostBuf[w];
            expVal = exp;
            return false;
        }
    }
    return true;
}

double PercentileNearestRank(std::vector<double> vals, double p)
{
    if (vals.empty()) {
        return 0.0;
    }
    std::sort(vals.begin(), vals.end());
    const size_t idx = std::min(vals.size() - 1,
        size_t(std::ceil(p * double(vals.size()))) > 0 ? size_t(std::ceil(p * double(vals.size()))) - 1 : 0);
    return vals[idx];
}

double Mean(const std::vector<double> &vals)
{
    if (vals.empty()) {
        return 0.0;
    }
    double sum = 0.0;
    for (double v : vals) {
        sum += v;
    }
    return sum / double(vals.size());
}

struct RoundPayload {
    std::vector<CoreDesc> cores;
    std::vector<Batch> batches;
    std::vector<uint32_t> columns;
    uint32_t activeUrmaCores = 0;
    uint32_t activeMemCores = 0;
    uint64_t urmaSixBytes = 0;
    uint64_t urmaTwoBytes = 0;
    uint64_t memBytes = 0;
    uint64_t totalWqes = 0;
    uint64_t totalDoorbells = 0;
    uint32_t maxWqesPerQp = 0;
};

RoundPayload BuildRound(const Options &opt, const CaseSpec &cs,
    std::vector<HardwareQp> &qps, uint64_t localSlotBase,
    uint64_t peerUrmaSlotBase, uint64_t peerMemSlotBase)
{
    RoundPayload rp;
    const uint64_t totalChunks = cs.totalBytes / cs.chunkBytes;
    uint64_t memChunks = 0;
    if (cs.memPct == 0) {
        memChunks = 0;
    } else if (cs.memPct == 100) {
        memChunks = totalChunks;
    } else {
        memChunks = (totalChunks * cs.memPct + 50ULL) / 100ULL;
    }
    const uint64_t urmaChunks = totalChunks - memChunks;

    // Partition chunk indices into MEM and URMA
    std::vector<uint64_t> memChunkIds;
    std::vector<uint64_t> urmaChunkIds;
    memChunkIds.reserve(memChunks);
    urmaChunkIds.reserve(urmaChunks);
    if (opt.contiguousSplit) {
        for (uint64_t i = 0; i < memChunks; ++i) {
            memChunkIds.push_back(i);
        }
        for (uint64_t i = memChunks; i < totalChunks; ++i) {
            urmaChunkIds.push_back(i);
        }
    } else {
        // Bresenham proportional interleaving
        for (uint64_t i = 0; i < totalChunks; ++i) {
            const bool isMem = (memChunks > 0) &&
                (((i + 1ULL) * memChunks) / totalChunks != (i * memChunks) / totalChunks);
            if (isMem) {
                memChunkIds.push_back(i);
            } else {
                urmaChunkIds.push_back(i);
            }
        }
    }
    Require(memChunkIds.size() == memChunks && urmaChunkIds.size() == urmaChunks, "chunk split count mismatch");

    // Assign URMA chunks across six-port and two-port QPs with exact 3:1 ratio (when two > 0)
    const uint32_t numQps = opt.six + opt.two;
    std::vector<std::vector<uint64_t>> qpChunks(numQps);
    const uint64_t sixTarget = (opt.two == 0) ? urmaChunks : ((urmaChunks * 3ULL + 2ULL) / 4ULL);
    uint32_t nextSix = 0;
    uint32_t nextTwo = 0;
    uint64_t sixAssigned = 0;
    uint64_t twoAssigned = 0;
    const uint64_t twoTarget = urmaChunks - sixTarget;
    for (uint64_t idx = 0; idx < urmaChunks; ++idx) {
        const uint64_t chunkId = urmaChunkIds[idx];
        bool useSix = false;
        if (opt.two == 0) {
            useSix = true;
        } else if (opt.six == 0) {
            useSix = false;
        } else if (sixAssigned >= sixTarget) {
            useSix = false;
        } else if (twoAssigned >= twoTarget) {
            useSix = true;
        } else {
            // Interleave 3 six-port chunks per 1 two-port chunk
            useSix = ((idx & 3ULL) != 3ULL);
        }
        if (useSix) {
            qpChunks[nextSix++ % opt.six].push_back(chunkId);
            ++sixAssigned;
        } else {
            qpChunks[opt.six + (nextTwo++ % opt.two)].push_back(chunkId);
            ++twoAssigned;
        }
    }

    // Build CoreDesc for active URMA QPs (1 core = 1 QP)
    for (uint32_t qi = 0; qi < numQps; ++qi) {
        const auto &chunks = qpChunks[qi];
        if (chunks.empty()) {
            continue;
        }
        auto &hw = qps[qi];
        const uint32_t countAll = uint32_t(chunks.size());
        Require(countAll < hw.sqDepth,
            "WQEs per QP (" + std::to_string(countAll) + ") >= sqDepth (" + std::to_string(hw.sqDepth) + ")");
        rp.maxWqesPerQp = std::max(rp.maxWqesPerQp, countAll);
        rp.totalWqes += countAll;
        if (hw.role == kRoleUrmaSix) {
            rp.urmaSixBytes += uint64_t(countAll) * cs.chunkBytes;
        } else {
            rp.urmaTwoBytes += uint64_t(countAll) * cs.chunkBytes;
        }

        const uint32_t firstBatch = uint32_t(rp.batches.size());
        for (uint32_t pos = 0; pos < countAll;) {
            const uint32_t batchHead = hw.head;
            const uint32_t cnt = std::min(opt.batch, countAll - pos);
            const uint32_t pitch = (cnt + 7U) & ~7U;
            const uint32_t colBegin = uint32_t(rp.columns.size());
            rp.columns.resize(colBegin + pitch * ColumnCount, 0U);

            const auto &mem = hw.peerMem;
            for (uint32_t j = 0; j < cnt; ++j) {
                const uint64_t byteOff = chunks[pos + j] * uint64_t(cs.chunkBytes);
                const uint64_t localAddr = localSlotBase + byteOff;
                const uint64_t remoteAddr = peerUrmaSlotBase + byteOff;
                const bool isLast = (pos + j + 1U == countAll);
                const uint32_t flag = isLast ? kSqeFlagFencedCompletion : 0U;
                const std::array<uint32_t, ColumnCount> vals{
                    (hw.head - batchHead) * (kBbBytes / uint32_t(sizeof(uint32_t))),
                    (hw.head & (hw.sqDepth - 1U)) | (flag << 16) | ((hw.head & hw.sqDepth) ? 0U : (1U << 31)),
                    (uint32_t(mem.tokenValueValid) << 28) | (mem.rmtJettyType << 29),
                    mem.targetHint,
                    mem.tpn & 0xFFFFFFU,
                    mem.tid & 0xFFFFFU,
                    hw.peerEid[0], hw.peerEid[1], hw.peerEid[2], hw.peerEid[3],
                    mem.rmtTokenValue,
                    uint32_t(remoteAddr), uint32_t(remoteAddr >> 32),
                    hw.sq.localTokenId,
                    uint32_t(localAddr), uint32_t(localAddr >> 32),
                    1U,
                    cs.chunkBytes,
                };
                for (uint32_t f = 0; f < ColumnCount; ++f) {
                    rp.columns[colBegin + f * pitch + j] = vals[f];
                }
                hw.head += 1U;
            }
            const uint32_t sqIdx = batchHead & (hw.sqDepth - 1U);
            const uint32_t bbCount = hw.head - batchHead;
            const uint32_t firstBb = std::min(bbCount, hw.sqDepth - sqIdx);
            rp.batches.push_back({
                colBegin * uint32_t(sizeof(uint32_t)),
                cnt,
                pitch,
                firstBb * kBbBytes,
                (bbCount - firstBb) * kBbBytes,
                hw.head,
                sqIdx * kBbBytes,
                0U
            });
            ++rp.totalDoorbells;
            pos += cnt;
        }

        CoreDesc desc{};
        desc.sqBase = hw.sq.bufAddr;
        desc.sqDoorbell = hw.sq.dbAddr;
        desc.sqHead = hw.sq.headAddr;
        desc.sqTail = hw.sq.tailAddr;
        desc.cqBase = hw.cq.bufAddr;
        desc.cqDoorbell = hw.cq.dbAddr;
        desc.cqTail = hw.cq.tailAddr;
        desc.cqMask = hw.cq.depth - 1U;
        desc.cqShift = hw.cq.baseBkShift;
        desc.cqBegin = hw.tail;
        desc.cqeCount = 1U;
        desc.firstBatch = firstBatch;
        desc.batches = uint32_t(rp.batches.size()) - firstBatch;
        desc.finalHead = hw.head;
        desc.role = hw.role;
        rp.cores.push_back(desc);
        hw.tail += 1U;
        ++rp.activeUrmaCores;
    }

    // Assign MEM chunks round-robin across memCores (default 32)
    if (!memChunkIds.empty()) {
        std::vector<std::vector<uint64_t>> memWorkers(opt.memCores);
        for (size_t i = 0; i < memChunkIds.size(); ++i) {
            memWorkers[i % opt.memCores].push_back(memChunkIds[i]);
        }
        // Align rp.columns to 8 bytes (2 uint32_t) before appending MemTask (24 bytes, align 8)
        if ((rp.columns.size() & 1U) != 0U) {
            rp.columns.push_back(0U);
        }
        for (uint32_t w = 0; w < opt.memCores; ++w) {
            const auto &chunks = memWorkers[w];
            if (chunks.empty()) {
                continue;
            }
            CoreDesc desc{};
            desc.role = kRoleMem;
            desc.memOffset = uint32_t(rp.columns.size() * sizeof(uint32_t));
            desc.memCount = uint32_t(chunks.size());
            const size_t baseWords = rp.columns.size();
            rp.columns.resize(baseWords + chunks.size() * (sizeof(MemTask) / sizeof(uint32_t)));
            for (size_t j = 0; j < chunks.size(); ++j) {
                const uint64_t byteOff = chunks[j] * uint64_t(cs.chunkBytes);
                const MemTask mt{localSlotBase + byteOff, peerMemSlotBase + byteOff, cs.chunkBytes, 0U};
                std::memcpy(rp.columns.data() + baseWords + j * (sizeof(MemTask) / sizeof(uint32_t)),
                    &mt, sizeof(mt));
            }
            rp.cores.push_back(desc);
            rp.memBytes += uint64_t(chunks.size()) * cs.chunkBytes;
            ++rp.activeMemCores;
        }
    }

    Require(rp.cores.size() <= kMaxCores,
        "launched AIV cores (" + std::to_string(rp.cores.size()) + ") exceeds " + std::to_string(kMaxCores));
    return rp;
}

std::vector<HardwareQp> LoadPeerQps(TileXRCommPtr comm, uint32_t rank, uint32_t peer,
    uint32_t six, uint32_t two, uint32_t requestedDepth)
{
    TileXR::CommArgs *args = nullptr;
    Check(TileXRGetCommArgsHost(comm, args), "TileXRGetCommArgsHost");
    Require(args && args->udmaInfoPtr != nullptr, "Shared QP UDMAInfo not ready");
    const TileXR::TileXRUDMARegistry *registry = nullptr;
    Check(TileXRGetUDMARegistryHost(comm, &registry), "TileXRGetUDMARegistryHost");
    Require(registry != nullptr && registry->regions[peer].base != nullptr, "remote UDMA MR not ready");

    const auto info = ReadDevice<TileXR::UDMAInfo>(reinterpret_cast<uint64_t>(args->udmaInfoPtr));
    const uint32_t numQps = six + two;
    Require(info.qpNum >= numQps, "device qpNum < requested six+two");

    std::vector<HardwareQp> result(numQps);
    std::unordered_set<uint64_t> sqSet, cqSet;
    for (uint32_t qp = 0; qp < numQps; ++qp) {
        const uint64_t entry = uint64_t(peer) * info.qpNum + qp;
        auto &hw = result[qp];
        hw.qpIdx = qp;
        hw.role = (qp < six) ? kRoleUrmaSix : kRoleUrmaTwo;
        hw.sq = ReadDevice<TileXR::UDMAWQCtx>(info.sqPtr + entry * sizeof(hw.sq));
        hw.cq = ReadDevice<TileXR::UDMACQCtx>(info.scqPtr + entry * sizeof(hw.cq));
        hw.sqDepth = (requestedDepth == 0) ? hw.sq.depth : requestedDepth;
        Require(hw.sq.baseBkShift == 6 && hw.cq.baseBkShift >= 6 &&
            hw.sq.bufAddr && hw.sq.dbAddr && hw.cq.bufAddr && hw.cq.dbAddr &&
            hw.sqDepth > 0 && hw.sqDepth <= hw.sq.depth && (hw.sqDepth & (hw.sqDepth - 1U)) == 0 &&
            hw.cq.depth > 0 && (hw.cq.depth & (hw.cq.depth - 1U)) == 0,
            "invalid SQ/CQ layout");
        Require(sqSet.insert(hw.sq.bufAddr).second && cqSet.insert(hw.cq.bufAddr).second,
            "duplicate physical SQ/CQ across QPs");
        hw.peerMem = ReadDevice<TileXR::UDMAMemInfo>(info.memPtr + entry * sizeof(hw.peerMem));
        hw.peerEid = ReadDevice<decltype(hw.peerEid)>(hw.peerMem.eidAddr);
        hw.peerUrmaBase = reinterpret_cast<uint64_t>(registry->regions[peer].base) + TileXR::TILEXR_FLAG_BUFF_BYTES;
    }
    return result;
}

struct RoundMetrics {
    double aclUs = 0.0;
    double kernelUs = 0.0;
    double urmaUs = 0.0;
    double sixUs = 0.0;
    double twoUs = 0.0;
    double urmaSubUs = 0.0;
    double memUs = 0.0;
    double memSubUs = 0.0;
};

RoundMetrics SummarizeTimings(const std::vector<CoreTiming> &timings, uint64_t cyclesPerSec, double aclUs)
{
    RoundMetrics m{};
    m.aclUs = aclUs;
    if (cyclesPerSec == 0) {
        return m;
    }
    const double usPerCycle = 1e6 / double(cyclesPerSec);
    auto spanUs = [&](auto pred, bool submitOnly) -> double {
        uint64_t lo = std::numeric_limits<uint64_t>::max();
        uint64_t hi = 0;
        for (const auto &t : timings) {
            if (!pred(t) || t.startCycle == 0) {
                continue;
            }
            const uint64_t endC = submitOnly ? t.submitDoneCycle : t.endCycle;
            if (endC < t.startCycle) {
                continue;
            }
            lo = std::min(lo, t.startCycle);
            hi = std::max(hi, endC);
        }
        return (lo != std::numeric_limits<uint64_t>::max() && hi >= lo) ? double(hi - lo) * usPerCycle : 0.0;
    };
    m.kernelUs = spanUs([](const CoreTiming &t) { return t.role != kRoleIdle; }, false);
    m.urmaUs = spanUs([](const CoreTiming &t) { return t.role == kRoleUrmaSix || t.role == kRoleUrmaTwo; }, false);
    m.sixUs = spanUs([](const CoreTiming &t) { return t.role == kRoleUrmaSix; }, false);
    m.twoUs = spanUs([](const CoreTiming &t) { return t.role == kRoleUrmaTwo; }, false);
    m.urmaSubUs = spanUs([](const CoreTiming &t) { return t.role == kRoleUrmaSix || t.role == kRoleUrmaTwo; }, true);
    m.memUs = spanUs([](const CoreTiming &t) { return t.role == kRoleMem; }, false);
    m.memSubUs = spanUs([](const CoreTiming &t) { return t.role == kRoleMem; }, true);
    return m;
}

Options ParseArgs(int argc, char **argv)
{
    Options opt;
    bool hasRank = false, hasWorld = false, hasDevice = false;
    for (int i = 1; i < argc; ++i) {
        const std::string a = argv[i];
        auto nextStr = [&]() -> std::string {
            Require(i + 1 < argc, "missing argument after " + a);
            return argv[++i];
        };
        auto nextU32 = [&]() -> uint32_t { return uint32_t(std::stoul(nextStr())); };
        if (a == "--rank") { opt.rank = nextU32(); hasRank = true; }
        else if (a == "--world") { opt.world = nextU32(); hasWorld = true; }
        else if (a == "--device") { opt.device = nextU32(); hasDevice = true; }
        else if (a == "--elf") { opt.elfPath = nextStr(); }
        else if (a == "--cases") { opt.casesPath = nextStr(); }
        else if (a == "--six") { opt.six = nextU32(); }
        else if (a == "--two") { opt.two = nextU32(); }
        else if (a == "--mem-cores") { opt.memCores = nextU32(); }
        else if (a == "--batch") { opt.batch = nextU32(); }
        else if (a == "--sq-depth") { opt.sqDepth = nextU32(); }
        else if (a == "--warmup") { opt.warmup = nextU32(); }
        else if (a == "--samples") { opt.samples = nextU32(); }
        else if (a == "--clock-lead-ms") { opt.clockLeadMs = nextU32(); }
        else if (a == "--split") {
            const auto s = nextStr();
            Require(s == "interleaved" || s == "contiguous", "--split must be interleaved or contiguous");
            opt.contiguousSplit = (s == "contiguous");
        }
        else if (a == "--verify") { opt.verify = (nextU32() != 0); }
        else { Require(false, "unknown argument: " + a); }
    }
    Require(hasRank && hasWorld && hasDevice && !opt.elfPath.empty() && !opt.casesPath.empty(),
        "usage: clos_p2p_mix_bench --rank R --world W --device D --elf K.o --cases C.tsv [options]");
    Require(opt.world >= 2 && (opt.world % 2U) == 0U && opt.rank < opt.world, "world must be even >= 2");
    Require(opt.six + opt.two > 0 && opt.six + opt.two + opt.memCores <= kMaxCores,
        "six + two + memCores must be <= 64");
    Require(opt.batch >= 1 && opt.batch <= kMaxBatch, "batch must be in [1, 32]");

    std::ifstream ifs(opt.casesPath);
    Require(bool(ifs), "failed to open cases file: " + opt.casesPath);
    std::string line;
    std::unordered_set<std::string> keys;
    const uint32_t halfWorld = opt.world / 2U;
    while (std::getline(ifs, line)) {
        if (line.empty() || line[0] == '#') {
            continue;
        }
        std::istringstream ss(line);
        CaseSpec cs;
        Require(bool(ss >> cs.key >> cs.totalBytes >> cs.chunkBytes >> cs.memPct),
            "invalid case line: " + line);
        std::string dirStr = "uni";
        if (ss >> cs.activeCards) {
            if (!(ss >> dirStr)) {
                dirStr = "uni";
            }
        } else {
            cs.activeCards = halfWorld;
        }
        Require(cs.activeCards >= 1 && cs.activeCards <= halfWorld,
            "activeCards out of range in case: " + cs.key);
        Require(dirStr == "uni" || dirStr == "bi", "direction must be uni or bi in case: " + cs.key);
        cs.bidirectional = (dirStr == "bi");
        Require(cs.totalBytes > 0 && cs.chunkBytes >= 64 && (cs.chunkBytes % 32U) == 0U &&
            (cs.totalBytes % cs.chunkBytes) == 0U,
            "totalBytes/chunkBytes alignment invalid in case: " + cs.key);
        Require(cs.memPct <= 100U, "memPct must be in [0, 100] in case: " + cs.key);
        Require(keys.insert(cs.key).second, "duplicate case key: " + cs.key);
        opt.cases.push_back(cs);
    }
    Require(!opt.cases.empty(), "no cases loaded from " + opt.casesPath);
    return opt;
}

void Run(const Options &opt)
{
    Check(aclInit(nullptr), "aclInit");
    Check(aclrtSetDevice(opt.device), "aclrtSetDevice");

    // Configure TileXR Shared QP + cross-node peer memory
    Check(setenv("TILEXR_ENABLE_UDMA", "1", 1), "setenv TILEXR_ENABLE_UDMA");
    Check(setenv("TILEXR_ENABLE_IPC", "1", 1), "setenv TILEXR_ENABLE_IPC");
    Check(setenv("TILEXR_UDMA_USE_PEER_MEM", "1", 1), "setenv TILEXR_UDMA_USE_PEER_MEM");
    const std::string totalQpStr = std::to_string(opt.six + opt.two);
    const std::string sixQpStr = std::to_string(opt.six);
    Check(setenv("TILEXR_UDMA_SHARED_QP_COUNT", totalQpStr.c_str(), 1), "setenv TILEXR_UDMA_SHARED_QP_COUNT");
    Check(setenv("TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT", sixQpStr.c_str(), 1),
        "setenv TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT");

    TileXRCommPtr comm = nullptr;
    Check(TileXRCommInitRankWithSharedQpDomain(kCommDomain, int(opt.world), int(opt.rank), &comm),
        "TileXRCommInitRankWithSharedQpDomain");

    uint32_t actualSix = 0, actualTwo = 0;
    Check(TileXRUDMAGetSharedQpPortCounts(comm, &actualSix, &actualTwo), "TileXRUDMAGetSharedQpPortCounts");
    Require(actualSix == opt.six && actualTwo == opt.two,
        "Shared QP port counts mismatch: got " + std::to_string(actualSix) + "+" + std::to_string(actualTwo));

    TileXR::CommArgs *commArgs = nullptr;
    Check(TileXRGetCommArgsHost(comm, commArgs), "TileXRGetCommArgsHost");
    const uint32_t halfWorld = opt.world / 2U;
    Require(commArgs && commArgs->localRankSize == int(halfWorld),
        "expected 2 symmetric nodes (localRankSize == world/2), got localRankSize=" +
            std::to_string(commArgs ? commArgs->localRankSize : -1));
    const uint64_t usableBytes = commArgs->peerMemBytes - uint64_t(TileXR::TILEXR_FLAG_BUFF_BYTES);

    const uint32_t nodeIdx = opt.rank / halfWorld;
    const uint32_t localIdx = opt.rank % halfWorld;
    const uint32_t peerRank = (nodeIdx ^ 1U) * halfWorld + localIdx;

    Require(commArgs->peerMems[opt.rank] != nullptr && commArgs->peerMems[peerRank] != nullptr,
        "peer memory mapping missing for rank=" + std::to_string(opt.rank) + " peer=" + std::to_string(peerRank));
    const uint64_t localArenaBase =
        reinterpret_cast<uint64_t>(commArgs->peerMems[opt.rank]) + TileXR::TILEXR_FLAG_BUFF_BYTES;
    const uint64_t peerMemBase =
        reinterpret_cast<uint64_t>(commArgs->peerMems[peerRank]) + TileXR::TILEXR_FLAG_BUFF_BYTES;

    auto qps = LoadPeerQps(comm, opt.rank, peerRank, opt.six, opt.two, opt.sqDepth);
    const uint64_t peerUrmaBase = qps.front().peerUrmaBase;

    AivKernel kernel(opt.elfPath, "clos_p2p_mix_write");
    aclrtStream stream = nullptr;
    aclrtEvent startEvt = nullptr, stopEvt = nullptr;
    Check(aclrtCreateStream(&stream), "aclrtCreateStream");
    Check(aclrtCreateEvent(&startEvt), "aclrtCreateEvent(start)");
    Check(aclrtCreateEvent(&stopEvt), "aclrtCreateEvent(stop)");

    TileXR::TileXRSockExchange exchange(int(opt.rank), int(opt.world), kExchangeDomain);
    StartClock clock(opt.rank, opt.world, stream, exchange, opt.clockLeadMs);

    DeviceBuffer coresBuf(64), batchesBuf(64), columnsBuf(64);
    DeviceBuffer timingsBuf(kMaxCores * sizeof(CoreTiming));

    uint64_t filledTotalBytes = 0;
    uint32_t filledSlots = 0;
    uint64_t clockMarker = 1;
    uint32_t totalFailed = 0;
    const uint32_t totalRounds = opt.warmup + opt.samples;

    for (const auto &cs : opt.cases) {
        const bool isSender = (localIdx < cs.activeCards) && (nodeIdx == 0U || cs.bidirectional);
        const bool isReceiver = (localIdx < cs.activeCards) && (nodeIdx == 1U || cs.bidirectional);

        uint32_t slots = uint32_t(kL2BustBytes / cs.totalBytes) + 1U;
        slots = std::max<uint32_t>(2U, std::min<uint32_t>(32U, slots));
        const uint32_t maxSlotsByMem = uint32_t(usableBytes / (2ULL * cs.totalBytes));
        Require(maxSlotsByMem >= 1U, "totalBytes exceeds half of peerMem usableBytes");
        slots = std::min(slots, maxSlotsByMem);

        const uint64_t recvBaseOffset = uint64_t(slots) * cs.totalBytes;
        if (cs.totalBytes != filledTotalBytes || slots != filledSlots) {
            FillSourceSlots(localArenaBase, opt.rank, slots, cs.totalBytes);
            filledTotalBytes = cs.totalBytes;
            filledSlots = slots;
        }
        // Always wipe destination slots so stale data from previous cases can never pass verify
        Check(aclrtMemset(reinterpret_cast<void *>(localArenaBase + recvBaseOffset),
            recvBaseOffset, 0xA5, recvBaseOffset), "wipe recv slots");
        Barrier(exchange, opt.world);

        std::vector<double> sAclUs, sKernelUs, sUrmaUs, sSixUs, sTwoUs, sUrmaSubUs, sMemUs, sMemSubUs;
        RoundPayload metaSample{};
        bool metaRecorded = false;
        bool caseVerified = true;

        for (uint32_t r = 0; r < totalRounds; ++r) {
            const uint32_t slot = r % slots;
            const uint64_t slotByteOff = uint64_t(slot) * cs.totalBytes;
            uint32_t launchBlocks = 0;
            if (isSender) {
                auto rp = BuildRound(opt, cs, qps,
                    localArenaBase + slotByteOff,
                    peerUrmaBase + recvBaseOffset + slotByteOff,
                    peerMemBase + recvBaseOffset + slotByteOff);
                if (!metaRecorded) {
                    metaSample = rp;
                    metaRecorded = true;
                }
                launchBlocks = uint32_t(rp.cores.size());
                coresBuf.Upload(rp.cores.data(), rp.cores.size() * sizeof(CoreDesc));
                if (!rp.batches.empty()) {
                    batchesBuf.Upload(rp.batches.data(), rp.batches.size() * sizeof(Batch));
                }
                if (!rp.columns.empty()) {
                    columnsBuf.Upload(rp.columns.data(), rp.columns.size() * sizeof(uint32_t));
                }
            }

            const bool measured = (r >= opt.warmup);
            Barrier(exchange, opt.world);
            if (measured) {
                clock.Enqueue(clockMarker++);
            }
            if (isSender && launchBlocks > 0) {
                if (measured) {
                    Check(aclrtRecordEvent(startEvt, stream), "aclrtRecordEvent(start)");
                }
                kernel.Launch(stream, launchBlocks, coresBuf, batchesBuf, columnsBuf, timingsBuf);
                if (measured) {
                    Check(aclrtRecordEvent(stopEvt, stream), "aclrtRecordEvent(stop)");
                }
            }
            Check(aclrtSynchronizeStreamWithTimeout(stream, kTimeoutMs), "sync round stream");

            if (measured) {
                std::array<double, 8> mine{};
                if (isSender && launchBlocks > 0) {
                    float ms = 0.0f;
                    Check(aclrtEventElapsedTime(&ms, startEvt, stopEvt), "aclrtEventElapsedTime");
                    const double aclUs = double(ms) * 1000.0;
                    std::vector<CoreTiming> timings(launchBlocks);
                    Download(timings.data(), timings.size() * sizeof(CoreTiming),
                        reinterpret_cast<uint64_t>(timingsBuf.ptr));
                    const auto rm = SummarizeTimings(timings, clock.CyclesPerSecond(), aclUs);
                    mine = {rm.aclUs, rm.kernelUs, rm.urmaUs, rm.sixUs, rm.twoUs,
                        rm.urmaSubUs, rm.memUs, rm.memSubUs};
                }
                std::vector<double> allMetrics(opt.world * mine.size());
                Check(exchange.AllGather(mine.data(), mine.size(), allMetrics.data(), kTimeoutMs),
                    "AllGather round metrics");
                if (opt.rank == 0) {
                    std::array<double, 8> worst{};
                    for (uint32_t rk = 0; rk < opt.world; ++rk) {
                        for (size_t k = 0; k < mine.size(); ++k) {
                            worst[k] = std::max(worst[k], allMetrics[rk * mine.size() + k]);
                        }
                    }
                    sAclUs.push_back(worst[0]);
                    sKernelUs.push_back(worst[1]);
                    sUrmaUs.push_back(worst[2]);
                    sSixUs.push_back(worst[3]);
                    sTwoUs.push_back(worst[4]);
                    sUrmaSubUs.push_back(worst[5]);
                    sMemUs.push_back(worst[6]);
                    sMemSubUs.push_back(worst[7]);
                }
            }

            if (opt.verify && (r + 1U == opt.warmup || r + 1U == totalRounds)) {
                Barrier(exchange, opt.world);
                uint32_t localFail = 0;
                if (isReceiver) {
                    uint64_t badW = 0, gotV = 0, expV = 0;
                    if (!VerifyRecvSlot(localArenaBase + recvBaseOffset + slotByteOff,
                            peerRank, slot, cs.totalBytes, badW, gotV, expV)) {
                        localFail = 1;
                        std::cerr << "VERIFY_FAIL key=" << cs.key << " rank=" << opt.rank
                                  << " round=" << r << " slot=" << slot
                                  << " word=" << badW << " got=0x" << std::hex << gotV
                                  << " exp=0x" << expV << std::dec << std::endl;
                    }
                }
                std::vector<uint32_t> allFail(opt.world);
                Check(exchange.AllGather(&localFail, 1, allFail.data(), kTimeoutMs), "AllGather verify");
                if (std::any_of(allFail.begin(), allFail.end(), [](uint32_t v) { return v != 0; })) {
                    caseVerified = false;
                    break;
                }
            }
        }

        if (!caseVerified) {
            ++totalFailed;
        }
        if (opt.rank == 0) {
            const double aclP50 = PercentileNearestRank(sAclUs, 0.5);
            const double aclMean = Mean(sAclUs);
            const double kernP50 = PercentileNearestRank(sKernelUs, 0.5);
            const double urmaP50 = PercentileNearestRank(sUrmaUs, 0.5);
            const double sixP50 = PercentileNearestRank(sSixUs, 0.5);
            const double twoP50 = PercentileNearestRank(sTwoUs, 0.5);
            const double urmaSubP50 = PercentileNearestRank(sUrmaSubUs, 0.5);
            const double memP50 = PercentileNearestRank(sMemUs, 0.5);
            const double memSubP50 = PercentileNearestRank(sMemSubUs, 0.5);

            const uint64_t urmaBytes = metaSample.urmaSixBytes + metaSample.urmaTwoBytes;
            const uint64_t memBytes = metaSample.memBytes;
            const double aclBw = (aclP50 > 0.0) ? (double(cs.totalBytes) / (aclP50 * 1e3)) : 0.0;
            const double kernBw = (kernP50 > 0.0) ? (double(cs.totalBytes) / (kernP50 * 1e3)) : 0.0;
            const double urmaEffBw = (urmaP50 > 0.0 && urmaBytes > 0) ? (double(urmaBytes) / (urmaP50 * 1e3)) : 0.0;
            const double memEffBw = (memP50 > 0.0 && memBytes > 0) ? (double(memBytes) / (memP50 * 1e3)) : 0.0;
            const double actualMemPct = (cs.totalBytes > 0) ? (100.0 * double(memBytes) / double(cs.totalBytes)) : 0.0;

            std::cout << std::fixed << std::setprecision(4)
                      << "BENCH_RESULT {"
                      << "\"key\":\"" << cs.key << "\","
                      << "\"pass\":" << (caseVerified ? "true" : "false") << ","
                      << "\"world\":" << opt.world << ","
                      << "\"active_cards\":" << cs.activeCards << ","
                      << "\"direction\":\"" << (cs.bidirectional ? "bi" : "uni") << "\","
                      << "\"qps_six\":" << opt.six << ","
                      << "\"qps_two\":" << opt.two << ","
                      << "\"mem_cores\":" << opt.memCores << ","
                      << "\"active_urma_cores\":" << metaSample.activeUrmaCores << ","
                      << "\"active_mem_cores\":" << metaSample.activeMemCores << ","
                      << "\"total_bytes\":" << cs.totalBytes << ","
                      << "\"chunk_bytes\":" << cs.chunkBytes << ","
                      << "\"target_mem_pct\":" << cs.memPct << ","
                      << "\"actual_mem_pct\":" << actualMemPct << ","
                      << "\"urma_six_bytes\":" << metaSample.urmaSixBytes << ","
                      << "\"urma_two_bytes\":" << metaSample.urmaTwoBytes << ","
                      << "\"mem_bytes\":" << memBytes << ","
                      << "\"slots\":" << slots << ","
                      << "\"total_wqes\":" << metaSample.totalWqes << ","
                      << "\"max_wqes_per_qp\":" << metaSample.maxWqesPerQp << ","
                      << "\"acl_p50_us\":" << aclP50 << ","
                      << "\"acl_mean_us\":" << aclMean << ","
                      << "\"kernel_p50_us\":" << kernP50 << ","
                      << "\"urma_p50_us\":" << urmaP50 << ","
                      << "\"six_p50_us\":" << sixP50 << ","
                      << "\"two_p50_us\":" << twoP50 << ","
                      << "\"urma_sub_p50_us\":" << urmaSubP50 << ","
                      << "\"mem_p50_us\":" << memP50 << ","
                      << "\"mem_sub_p50_us\":" << memSubP50 << ","
                      << "\"acl_bw_gbps\":" << aclBw << ","
                      << "\"kernel_bw_gbps\":" << kernBw << ","
                      << "\"urma_eff_bw_gbps\":" << urmaEffBw << ","
                      << "\"mem_eff_bw_gbps\":" << memEffBw
                      << "}" << std::endl;
        }
    }

    Barrier(exchange, opt.world);
    clock.Close();
    Check(aclrtDestroyEvent(stopEvt), "aclrtDestroyEvent(stop)");
    Check(aclrtDestroyEvent(startEvt), "aclrtDestroyEvent(start)");
    Check(aclrtDestroyStream(stream), "aclrtDestroyStream");
    Check(TileXRCommDestroy(comm), "TileXRCommDestroy");
    Require(totalFailed == 0, "total failed cases: " + std::to_string(totalFailed));
    if (opt.rank == 0) {
        std::cout << "BENCH_ALL_PASS cases=" << opt.cases.size() << std::endl;
    }
}

} // namespace
} // namespace ClosP2pBench

int main(int argc, char **argv)
{
    try {
        const auto opt = ClosP2pBench::ParseArgs(argc, argv);
        ClosP2pBench::Run(opt);
    } catch (const std::exception &e) {
        std::cerr << "BENCH_FATAL " << e.what() << std::endl;
        return EXIT_FAILURE;
    }
    return EXIT_SUCCESS;
}
