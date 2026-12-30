/* Copyright (c) 2026 TileXR Project.
 * 8-node 64-rank CLOS-only URMA + MEM mixed-ratio bandwidth benchmark.
 * Supports:
 *   - mode=alltoall : FullMesh=0, every rank sends equally to all (world - localRankSize) remote ranks
 *                     in staggered bijection order (cstep=0..L-1, nstep=1..N-1).
 *   - mode=pairwise : FullMesh=0, all 64 ranks active in full-duplex 1-to-1 cross-node pairs
 *                     (node n <-> node n^1, same local card slot).
 * Both solo baselines are maxed out:
 *   - URMA: 1 core per QP (default 16+8=24 cores), 4 KiB UB per-peer WQE template table,
 *           4B packed (peer<<24 | chunk) tasks, 64-WQE 128-thread SIMT build.
 *   - MEM : 32 cores, 1 KiB UB per-peer base table, 16 KiB UB task cache, 128 KiB deep pipeline.
 */
#include "abi.h"

#include <acl/acl.h>
#include <runtime/rt.h>
#include <tilexr/comm/comm_args.h>
#include <tilexr/comm/comm_constants.h>
#include <tilexr/comm/tilexr_comm.h>
#include <tilexr/comm/tilexr_sock_exchange.h>
#include <tilexr/comm/udma/tilexr_udma_info.h>
#include <tilexr/comm/udma/tilexr_udma_registry.h>
#include <tilexr/comm/udma/tilexr_udma_types.h>
#include <tilexr/diagnostics/straggler_detector.h>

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
#include <unordered_map>
#include <unordered_set>
#include <vector>

namespace {

using namespace ClosScaleBench;

constexpr int kTimeoutMs = 120000;
constexpr const char *kCommDomain = "clos_scale_mix_comm";
constexpr const char *kClockDomain = "clos_scale_mix_clock";

void Check(int code, const std::string &what)
{
    if (code != 0) {
        throw std::runtime_error(what + " failed, code=" + std::to_string(code));
    }
}

void Require(bool cond, const std::string &what)
{
    if (!cond) {
        throw std::runtime_error(what);
    }
}

struct DeviceBuffer {
    void *ptr = nullptr;
    size_t bytes = 0;

    DeviceBuffer() = default;
    explicit DeviceBuffer(size_t n) { Resize(n); }
    ~DeviceBuffer() { Reset(); }
    DeviceBuffer(const DeviceBuffer &) = delete;
    DeviceBuffer &operator=(const DeviceBuffer &) = delete;

    void Reset()
    {
        if (ptr) {
            aclrtFree(ptr);
            ptr = nullptr;
            bytes = 0;
        }
    }

    void Resize(size_t n)
    {
        const size_t need = std::max<size_t>(n, 64U);
        if (need <= bytes && ptr != nullptr) {
            return;
        }
        Reset();
        Check(aclrtMalloc(&ptr, need, ACL_MEM_MALLOC_HUGE_FIRST), "aclrtMalloc");
        bytes = need;
    }

    void Upload(const void *src, size_t n)
    {
        Resize(n);
        if (n > 0) {
            Check(aclrtMemcpy(ptr, bytes, src, n, ACL_MEMCPY_HOST_TO_DEVICE), "aclrtMemcpy H2D");
        }
    }

    void Zero(size_t n)
    {
        Resize(n);
        if (n > 0) {
            Check(aclrtMemset(ptr, bytes, 0, n), "aclrtMemset");
        }
    }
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
        const DeviceBuffer &batches, const DeviceBuffer &indices,
        const DeviceBuffer &peerTables, const DeviceBuffer &timings)
    {
        struct {
            uint64_t ptrs[5];
        } args{{
            reinterpret_cast<uint64_t>(cores.ptr),
            reinterpret_cast<uint64_t>(batches.ptr),
            reinterpret_cast<uint64_t>(indices.ptr),
            reinterpret_cast<uint64_t>(peerTables.ptr),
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
                std::chrono::microseconds(model_.requestedWindowUs) + std::chrono::seconds(10),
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

struct PeerQpInfo {
    TileXR::UDMAMemInfo peerMem{};
    std::array<uint32_t, 4> peerEid{};
    uint64_t peerUrmaBase = 0;
};

struct HardwareQp {
    uint32_t qpIdx = 0;
    uint32_t role = kRoleIdle;
    TileXR::UDMAWQCtx sq{};
    TileXR::UDMACQCtx cq{};
    uint32_t sqDepth = 0;
    uint32_t head = 0;
    uint32_t tail = 0;
    std::vector<PeerQpInfo> byRank; // indexed by global rank [0..world-1]
};

enum class TrafficMode { Pairwise, AllToAll };

struct CaseSpec {
    std::string key;
    TrafficMode mode = TrafficMode::AllToAll;
    uint64_t totalBytes = 0;
    uint32_t chunkBytes = 0;
    uint32_t memPct = 0;
};

struct Options {
    uint32_t rank = 0;
    uint32_t world = 0;
    uint32_t device = 0;
    uint32_t six = 16;
    uint32_t two = 8;
    uint32_t memCores = 32;
    uint32_t batch = 64;
    uint32_t sqDepth = 0;
    uint32_t warmup = 5;
    uint32_t samples = 10;
    uint32_t clockLeadMs = 40;
    bool verify = true;
    std::string elfPath;
    std::string casesPath;
    std::vector<CaseSpec> cases;
};

uint64_t PayloadWord(uint32_t senderRank, uint32_t dstRank, uint32_t slot, uint64_t wordInPeer)
{
    uint64_t v = (uint64_t(senderRank + 1U) << 52) ^
                 (uint64_t(dstRank + 1U) << 40) ^
                 (uint64_t(slot + 1U) << 32) ^
                 wordInPeer;
    v = (v ^ (v >> 30)) * 0xBF58476D1CE4E5B9ULL;
    v = (v ^ (v >> 27)) * 0x94D049BB133111EBULL;
    return v ^ (v >> 31);
}

struct PeerSchedule {
    std::vector<uint32_t> dstPeers;        // slice k -> remote dst rank
    std::vector<uint32_t> expectedSenders; // recv slice k -> expected remote src rank
};

PeerSchedule BuildPeerSchedule(TrafficMode mode, uint32_t rank, uint32_t world, uint32_t localRankSize)
{
    const uint32_t numNodes = world / localRankSize;
    const uint32_t myNode = rank / localRankSize;
    const uint32_t myCard = rank % localRankSize;
    PeerSchedule ps;
    if (mode == TrafficMode::Pairwise) {
        Require((numNodes % 2U) == 0U, "pairwise mode requires even numNodes");
        const uint32_t peer = ((myNode ^ 1U) * localRankSize) + myCard;
        ps.dstPeers.push_back(peer);
        ps.expectedSenders.push_back(peer);
    } else {
        // Staggered Z_N x Z_L bijection: outer cstep=0..L-1, inner nstep=1..N-1.
        // Visits all (N-1) remote nodes within every group of (N-1) peers!
        const uint32_t numPeers = world - localRankSize;
        ps.dstPeers.reserve(numPeers);
        ps.expectedSenders.reserve(numPeers);
        for (uint32_t cstep = 0; cstep < localRankSize; ++cstep) {
            for (uint32_t nstep = 1; nstep < numNodes; ++nstep) {
                const uint32_t dstNode = (myNode + nstep) % numNodes;
                const uint32_t dstCard = (myCard + cstep) % localRankSize;
                ps.dstPeers.push_back(dstNode * localRankSize + dstCard);

                const uint32_t srcNode = (myNode + numNodes - nstep) % numNodes;
                const uint32_t srcCard = (myCard + localRankSize - cstep) % localRankSize;
                ps.expectedSenders.push_back(srcNode * localRankSize + srcCard);
            }
        }
    }
    Require(ps.dstPeers.size() <= kMaxPeers, "remote peer count exceeds kMaxPeers");
    return ps;
}

void FillSourceSlots(uint64_t sendArenaBase, uint32_t rank, const PeerSchedule &ps,
    uint32_t slots, uint64_t totalBytes)
{
    const uint32_t numPeers = uint32_t(ps.dstPeers.size());
    const uint64_t perPeerBytes = totalBytes / numPeers;
    const uint64_t perPeerWords = perPeerBytes / sizeof(uint64_t);
    std::vector<uint64_t> hostBuf(totalBytes / sizeof(uint64_t));
    for (uint32_t s = 0; s < slots; ++s) {
        for (uint32_t k = 0; k < numPeers; ++k) {
            const uint32_t dst = ps.dstPeers[k];
            uint64_t *slice = hostBuf.data() + uint64_t(k) * perPeerWords;
            for (uint64_t w = 0; w < perPeerWords; ++w) {
                slice[w] = PayloadWord(rank, dst, s, w);
            }
        }
        Check(aclrtMemcpy(reinterpret_cast<void *>(sendArenaBase + uint64_t(s) * totalBytes),
            totalBytes, hostBuf.data(), totalBytes, ACL_MEMCPY_HOST_TO_DEVICE),
            "FillSourceSlots H2D");
    }
}

bool VerifyRecvSlot(uint64_t recvSlotAddr, uint32_t myRank, const PeerSchedule &ps,
    uint32_t slot, uint64_t totalBytes,
    uint32_t &badPeerIdx, uint32_t &badSrcRank, uint64_t &badWord, uint64_t &gotVal, uint64_t &expVal)
{
    const uint32_t numPeers = uint32_t(ps.expectedSenders.size());
    const uint64_t perPeerBytes = totalBytes / numPeers;
    const uint64_t perPeerWords = perPeerBytes / sizeof(uint64_t);
    std::vector<uint64_t> hostBuf(totalBytes / sizeof(uint64_t));
    Download(hostBuf.data(), totalBytes, recvSlotAddr);
    for (uint32_t k = 0; k < numPeers; ++k) {
        const uint32_t src = ps.expectedSenders[k];
        const uint64_t *slice = hostBuf.data() + uint64_t(k) * perPeerWords;
        for (uint64_t w = 0; w < perPeerWords; ++w) {
            const uint64_t exp = PayloadWord(src, myRank, slot, w);
            if (slice[w] != exp) {
                badPeerIdx = k;
                badSrcRank = src;
                badWord = w;
                gotVal = slice[w];
                expVal = exp;
                return false;
            }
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

void AlignVec32B(std::vector<uint32_t> &vec)
{
    const size_t aligned = (vec.size() + 7U) & ~size_t(7U);
    vec.resize(aligned, 0U);
}

void FillPeerWqeTemplate(uint64_t tpl[8], const HardwareQp &hw, uint32_t peerRank,
    uint64_t localSliceBase, uint64_t remoteSliceBase, uint32_t chunkBytes)
{
    const auto &pi = hw.byRank[peerRank];
    const auto &mem = pi.peerMem;
    const uint32_t ctrl = (uint32_t(mem.tokenValueValid) << 28) | (mem.rmtJettyType << 29);
    const uint32_t opWord = mem.targetHint | (uint32_t(TileXR::UDMAOpcode::WRITE) << 8);
    tpl[0] = uint64_t(ctrl) | (uint64_t(opWord) << 32);
    tpl[1] = uint64_t((mem.tpn & 0xFFFFFFU) | (1U << 24)) | (uint64_t(mem.tid & 0xFFFFFU) << 32);
    tpl[2] = uint64_t(pi.peerEid[0]) | (uint64_t(pi.peerEid[1]) << 32);
    tpl[3] = uint64_t(pi.peerEid[2]) | (uint64_t(pi.peerEid[3]) << 32);
    tpl[4] = uint64_t(mem.rmtTokenValue);
    tpl[5] = remoteSliceBase;
    tpl[6] = uint64_t(chunkBytes) | (uint64_t(hw.sq.localTokenId) << 32);
    tpl[7] = localSliceBase;
}

struct CasePeerTables {
    std::vector<uint8_t> bytes;
    std::vector<uint32_t> qpTableOffsets;
    uint32_t memTableOffset = 0;
};

CasePeerTables BuildCasePeerTables(const std::vector<HardwareQp> &qps,
    const PeerSchedule &ps, uint64_t localSendArenaBase,
    const std::vector<uint64_t> &peerMemRecvArenas, uint64_t recvArenaOffset,
    uint64_t totalBytes, uint32_t chunkBytes)
{
    CasePeerTables out;
    const uint32_t numPeers = uint32_t(ps.dstPeers.size());
    const uint64_t perPeerBytes = totalBytes / numPeers;
    const uint32_t numQps = uint32_t(qps.size());
    const uint32_t qpBytes = kMaxPeers * kBbBytes; // 4096 B per QP
    const uint32_t memBytes = 2U * kMaxPeers * sizeof(uint64_t); // 1024 B

    out.bytes.assign(size_t(numQps) * qpBytes + memBytes, 0U);
    out.qpTableOffsets.resize(numQps);
    for (uint32_t qi = 0; qi < numQps; ++qi) {
        const uint32_t off = qi * qpBytes;
        out.qpTableOffsets[qi] = off;
        auto *dstTpl = reinterpret_cast<uint64_t *>(out.bytes.data() + off);
        for (uint32_t k = 0; k < numPeers; ++k) {
            const uint32_t peerRank = ps.dstPeers[k];
            const uint64_t localSlice = localSendArenaBase + uint64_t(k) * perPeerBytes;
            const uint64_t remoteSlice = qps[qi].byRank[peerRank].peerUrmaBase + recvArenaOffset +
                uint64_t(k) * perPeerBytes;
            FillPeerWqeTemplate(dstTpl + uint64_t(k) * 8ULL, qps[qi], peerRank,
                localSlice, remoteSlice, chunkBytes);
        }
    }

    out.memTableOffset = numQps * qpBytes;
    auto *memBases = reinterpret_cast<uint64_t *>(out.bytes.data() + out.memTableOffset);
    for (uint32_t k = 0; k < numPeers; ++k) {
        const uint32_t peerRank = ps.dstPeers[k];
        memBases[k] = localSendArenaBase + uint64_t(k) * perPeerBytes;
        memBases[kMaxPeers + k] = peerMemRecvArenas[peerRank] + uint64_t(k) * perPeerBytes;
    }
    return out;
}

struct RoundPayload {
    std::vector<CoreDesc> cores;
    std::vector<Batch> batches;
    std::vector<uint32_t> indices;
    uint32_t activeUrmaCores = 0;
    uint32_t activeMemCores = 0;
    uint64_t urmaSixBytes = 0;
    uint64_t urmaTwoBytes = 0;
    uint64_t memBytes = 0;
    uint64_t totalWqes = 0;
    uint32_t maxWqesPerQp = 0;
};

RoundPayload BuildRound(const Options &opt, const CaseSpec &cs,
    const PeerSchedule &ps, const CasePeerTables &tables,
    std::vector<HardwareQp> &qps, uint64_t slotByteOffset)
{
    RoundPayload rp;
    const uint32_t numPeers = uint32_t(ps.dstPeers.size());
    const uint64_t totalChunks = cs.totalBytes / cs.chunkBytes;
    Require((totalChunks % numPeers) == 0ULL,
        "totalChunks must be divisible by numPeers (" + std::to_string(numPeers) + ") in case " + cs.key);
    const uint64_t perPeerChunks = totalChunks / numPeers;
    Require(perPeerChunks <= 0x00FFFFFFULL, "perPeerChunks exceeds 24-bit packed index");

    uint64_t memChunks = 0;
    if (cs.memPct == 0) {
        memChunks = 0;
    } else if (cs.memPct == 100) {
        memChunks = totalChunks;
    } else {
        memChunks = (totalChunks * cs.memPct + 50ULL) / 100ULL;
    }
    const uint64_t urmaChunks = totalChunks - memChunks;

    // Split within every peer using exact Bresenham budget so BOTH MEM and URMA fan out
    // evenly across all remote peers while keeping each engine contiguous per peer.
    std::vector<uint32_t> memTasks;
    std::vector<uint32_t> urmaTasks;
    memTasks.reserve(memChunks);
    urmaTasks.reserve(urmaChunks);
    for (uint32_t k = 0; k < numPeers; ++k) {
        const uint64_t memK = ((uint64_t(k) + 1ULL) * memChunks) / numPeers -
                              (uint64_t(k) * memChunks) / numPeers;
        Require(memK <= perPeerChunks, "per-peer memK overflow");
        const uint32_t peerTag = k << 24;
        for (uint64_t c = 0; c < memK; ++c) {
            memTasks.push_back(peerTag | uint32_t(c));
        }
        for (uint64_t c = memK; c < perPeerChunks; ++c) {
            urmaTasks.push_back(peerTag | uint32_t(c));
        }
    }
    Require(memTasks.size() == memChunks && urmaTasks.size() == urmaChunks, "task split mismatch");

    // Assign URMA tasks across six-port and two-port QPs with exact 3:1 ratio (contiguous per QP)
    const uint32_t numQps = opt.six + opt.two;
    std::vector<std::vector<uint32_t>> qpTasks(numQps);
    const uint64_t sixTarget = (opt.two == 0) ? urmaChunks : ((urmaChunks * 3ULL + 2ULL) / 4ULL);
    const uint64_t twoTarget = urmaChunks - sixTarget;
    {
        uint64_t pos = 0;
        for (uint32_t q = 0; q < opt.six; ++q) {
            const uint64_t cnt = sixTarget / opt.six + (q < (sixTarget % opt.six) ? 1ULL : 0ULL);
            qpTasks[q].assign(urmaTasks.begin() + pos, urmaTasks.begin() + pos + cnt);
            pos += cnt;
        }
        for (uint32_t q = 0; q < opt.two; ++q) {
            const uint64_t cnt = twoTarget / opt.two + (q < (twoTarget % opt.two) ? 1ULL : 0ULL);
            qpTasks[opt.six + q].assign(urmaTasks.begin() + pos, urmaTasks.begin() + pos + cnt);
            pos += cnt;
        }
        Require(pos == urmaChunks, "URMA QP slicing mismatch");
    }

    for (uint32_t qi = 0; qi < numQps; ++qi) {
        const auto &tasks = qpTasks[qi];
        if (tasks.empty()) {
            continue;
        }
        auto &hw = qps[qi];
        const uint32_t countAll = uint32_t(tasks.size());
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
            const uint32_t isLast = (pos + cnt == countAll) ? 1U : 0U;

            AlignVec32B(rp.indices);
            const uint32_t idxByteOffset = uint32_t(rp.indices.size() * sizeof(uint32_t));
            rp.indices.insert(rp.indices.end(), tasks.begin() + pos, tasks.begin() + pos + cnt);
            AlignVec32B(rp.indices);

            hw.head += cnt;
            const uint32_t sqIdx = batchHead & (hw.sqDepth - 1U);
            const uint32_t firstBb = std::min(cnt, hw.sqDepth - sqIdx);
            rp.batches.push_back({
                idxByteOffset,
                cnt,
                batchHead,
                sqIdx * kBbBytes,
                firstBb * kBbBytes,
                (cnt - firstBb) * kBbBytes,
                hw.head,
                isLast
            });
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
        desc.slotByteOffset = slotByteOffset;
        desc.peerTableByteOffset = tables.qpTableOffsets[qi];
        desc.numPeers = numPeers;
        desc.cqMask = hw.cq.depth - 1U;
        desc.cqShift = hw.cq.baseBkShift;
        desc.cqBegin = hw.tail;
        desc.cqeCount = 1U;
        desc.sqDepth = hw.sqDepth;
        desc.finalHead = hw.head;
        desc.firstBatch = firstBatch;
        desc.batches = uint32_t(rp.batches.size()) - firstBatch;
        desc.idxByteOffset = 0U;
        desc.totalTasks = countAll;
        desc.chunkBytes = cs.chunkBytes;
        desc.role = hw.role;
        rp.cores.push_back(desc);
        hw.tail += 1U;
        ++rp.activeUrmaCores;
    }

    if (!memTasks.empty()) {
        uint64_t pos = 0;
        const uint64_t nMem = memTasks.size();
        for (uint32_t w = 0; w < opt.memCores; ++w) {
            const uint64_t cnt = nMem / opt.memCores + (w < (nMem % opt.memCores) ? 1ULL : 0ULL);
            if (cnt == 0ULL) {
                continue;
            }
            AlignVec32B(rp.indices);
            const uint32_t idxByteOffset = uint32_t(rp.indices.size() * sizeof(uint32_t));
            rp.indices.insert(rp.indices.end(), memTasks.begin() + pos, memTasks.begin() + pos + cnt);
            AlignVec32B(rp.indices);
            pos += cnt;

            CoreDesc desc{};
            desc.slotByteOffset = slotByteOffset;
            desc.peerTableByteOffset = tables.memTableOffset;
            desc.numPeers = numPeers;
            desc.idxByteOffset = idxByteOffset;
            desc.totalTasks = uint32_t(cnt);
            desc.chunkBytes = cs.chunkBytes;
            desc.role = kRoleMem;
            rp.cores.push_back(desc);
            rp.memBytes += cnt * cs.chunkBytes;
            ++rp.activeMemCores;
        }
        Require(pos == nMem, "MEM slicing mismatch");
    }

    Require(rp.cores.size() <= kMaxCores, "launched AIV cores exceeds kMaxCores");
    return rp;
}

std::vector<HardwareQp> LoadAllPeerQps(TileXRCommPtr comm, uint32_t rank, uint32_t world,
    uint32_t localRankSize, uint32_t six, uint32_t two, uint32_t requestedDepth)
{
    TileXR::CommArgs *args = nullptr;
    Check(TileXRGetCommArgsHost(comm, args), "TileXRGetCommArgsHost");
    Require(args && args->udmaInfoPtr != nullptr, "Shared QP UDMAInfo not ready");
    const TileXR::TileXRUDMARegistry *registry = nullptr;
    Check(TileXRGetUDMARegistryHost(comm, &registry), "TileXRGetUDMARegistryHost");
    Require(registry != nullptr, "UDMA registry null");

    const auto info = ReadDevice<TileXR::UDMAInfo>(reinterpret_cast<uint64_t>(args->udmaInfoPtr));
    const uint32_t numQps = six + two;
    Require(info.qpNum >= numQps, "device qpNum < requested six+two");

    const size_t totalEntries = size_t(world) * info.qpNum;
    std::vector<TileXR::UDMAWQCtx> allSq(totalEntries);
    std::vector<TileXR::UDMACQCtx> allCq(totalEntries);
    std::vector<TileXR::UDMAMemInfo> allMem(totalEntries);
    Download(allSq.data(), allSq.size() * sizeof(TileXR::UDMAWQCtx), info.sqPtr);
    Download(allCq.data(), allCq.size() * sizeof(TileXR::UDMACQCtx), info.scqPtr);
    Download(allMem.data(), allMem.size() * sizeof(TileXR::UDMAMemInfo), info.memPtr);

    // Cache unique eidAddr -> 16B EID to avoid duplicate D2H calls
    std::unordered_map<uint64_t, std::array<uint32_t, 4>> eidCache;
    auto getEid = [&](uint64_t addr) -> std::array<uint32_t, 4> {
        auto it = eidCache.find(addr);
        if (it != eidCache.end()) {
            return it->second;
        }
        auto val = ReadDevice<std::array<uint32_t, 4>>(addr);
        eidCache.emplace(addr, val);
        return val;
    };

    const uint32_t myNode = rank / localRankSize;
    std::vector<HardwareQp> result(numQps);
    std::unordered_set<uint64_t> sqSet, cqSet;
    for (uint32_t qp = 0; qp < numQps; ++qp) {
        auto &hw = result[qp];
        hw.qpIdx = qp;
        hw.role = (qp < six) ? kRoleUrmaSix : kRoleUrmaTwo;
        hw.byRank.resize(world);
        bool initialized = false;

        for (uint32_t peer = 0; peer < world; ++peer) {
            if (peer / localRankSize == myNode) {
                continue; // CLOS-only: skip intra-node ranks
            }
            Require(registry->regions[peer].base != nullptr,
                "remote UDMA MR null for peer=" + std::to_string(peer));
            const size_t entry = size_t(peer) * info.qpNum + qp;
            const auto &sq = allSq[entry];
            const auto &cq = allCq[entry];
            const auto &pm = allMem[entry];
            if (!initialized) {
                hw.sq = sq;
                hw.cq = cq;
                hw.sqDepth = (requestedDepth == 0) ? hw.sq.depth : requestedDepth;
                Require(hw.sq.baseBkShift == 6 && hw.cq.baseBkShift >= 6 &&
                    hw.sq.bufAddr && hw.sq.dbAddr && hw.cq.bufAddr && hw.cq.dbAddr &&
                    hw.sqDepth > 0 && hw.sqDepth <= hw.sq.depth && (hw.sqDepth & (hw.sqDepth - 1U)) == 0 &&
                    hw.cq.depth > 0 && (hw.cq.depth & (hw.cq.depth - 1U)) == 0,
                    "invalid SQ/CQ layout");
                Require(sqSet.insert(hw.sq.bufAddr).second && cqSet.insert(hw.cq.bufAddr).second,
                    "duplicate physical SQ/CQ across QPs");
                initialized = true;
            } else {
                Require(sq.bufAddr == hw.sq.bufAddr && cq.bufAddr == hw.cq.bufAddr,
                    "Shared QP SQ/CQ mismatch across remote peers");
            }
            auto &pi = hw.byRank[peer];
            pi.peerMem = pm;
            pi.peerEid = getEid(pm.eidAddr);
            pi.peerUrmaBase = reinterpret_cast<uint64_t>(registry->regions[peer].base) +
                TileXR::TILEXR_FLAG_BUFF_BYTES;
        }
        Require(initialized, "no remote peers found for QP");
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
        else if (a == "--verify") { opt.verify = (nextU32() != 0); }
        else { Require(false, "unknown argument: " + a); }
    }
    Require(hasRank && hasWorld && hasDevice && !opt.elfPath.empty() && !opt.casesPath.empty(),
        "usage: clos_scale_mix_bench --rank R --world W --device D --elf K.o --cases C.tsv [options]");
    Require(opt.world >= 16 && opt.rank < opt.world, "world must be >= 16");
    Require(opt.six + opt.two > 0 && opt.six + opt.two + opt.memCores <= kMaxCores,
        "six + two + memCores must be <= 64");
    Require(opt.batch >= 1 && opt.batch <= kMaxBatch, "batch must be in [1, 64]");

    std::ifstream ifs(opt.casesPath);
    Require(bool(ifs), "failed to open cases file: " + opt.casesPath);
    std::string line;
    std::unordered_set<std::string> keys;
    while (std::getline(ifs, line)) {
        if (line.empty() || line[0] == '#') {
            continue;
        }
        std::istringstream ss(line);
        CaseSpec cs;
        std::string modeStr;
        Require(bool(ss >> cs.key >> modeStr >> cs.totalBytes >> cs.chunkBytes >> cs.memPct),
            "invalid case line: " + line);
        Require(modeStr == "alltoall" || modeStr == "pairwise", "mode must be alltoall or pairwise");
        cs.mode = (modeStr == "alltoall") ? TrafficMode::AllToAll : TrafficMode::Pairwise;
        Require(cs.totalBytes > 0 && cs.chunkBytes >= 64 && (cs.chunkBytes % 32U) == 0U &&
            (cs.totalBytes % cs.chunkBytes) == 0U, "totalBytes/chunkBytes alignment invalid: " + cs.key);
        Require(cs.memPct <= 100U, "memPct must be in [0, 100]: " + cs.key);
        Require(keys.insert(cs.key).second, "duplicate case key: " + cs.key);
        opt.cases.push_back(cs);
    }
    Require(!opt.cases.empty(), "no cases loaded");
    return opt;
}

void Run(const Options &opt)
{
    Check(aclInit(nullptr), "aclInit");
    Check(aclrtSetDevice(opt.device), "aclrtSetDevice");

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
    Require(actualSix == opt.six && actualTwo == opt.two, "Shared QP port counts mismatch");

    TileXR::CommArgs *commArgs = nullptr;
    Check(TileXRGetCommArgsHost(comm, commArgs), "TileXRGetCommArgsHost");
    Require(commArgs && commArgs->localRankSize > 0 && (opt.world % uint32_t(commArgs->localRankSize)) == 0U,
        "invalid localRankSize");
    const uint32_t localRankSize = uint32_t(commArgs->localRankSize);
    const uint32_t numNodes = opt.world / localRankSize;
    Require(numNodes >= 2U, "need >= 2 nodes");
    const uint64_t usableBytes = commArgs->peerMemBytes - uint64_t(TileXR::TILEXR_FLAG_BUFF_BYTES);
    const uint64_t halfArena = (usableBytes / 2ULL) & ~4095ULL;
    const uint64_t recvArenaOffset = halfArena;

    Require(commArgs->peerMems[opt.rank] != nullptr, "local peerMem missing");
    const uint64_t localSendArenaBase =
        reinterpret_cast<uint64_t>(commArgs->peerMems[opt.rank]) + TileXR::TILEXR_FLAG_BUFF_BYTES;
    const uint64_t localRecvArenaBase = localSendArenaBase + recvArenaOffset;

    const uint32_t myNode = opt.rank / localRankSize;
    std::vector<uint64_t> peerMemRecvArenas(opt.world, 0ULL);
    for (uint32_t p = 0; p < opt.world; ++p) {
        if (p / localRankSize == myNode) {
            continue;
        }
        Require(commArgs->peerMems[p] != nullptr, "remote peerMem missing for peer=" + std::to_string(p));
        peerMemRecvArenas[p] = reinterpret_cast<uint64_t>(commArgs->peerMems[p]) +
            TileXR::TILEXR_FLAG_BUFF_BYTES + recvArenaOffset;
    }

    auto qps = LoadAllPeerQps(comm, opt.rank, opt.world, localRankSize, opt.six, opt.two, opt.sqDepth);

    aclrtStream stream = nullptr;
    Check(aclrtCreateStream(&stream), "aclrtCreateStream");
    aclrtEvent startEvt = nullptr, stopEvt = nullptr;
    Check(aclrtCreateEvent(&startEvt), "aclrtCreateEvent(start)");
    Check(aclrtCreateEvent(&stopEvt), "aclrtCreateEvent(stop)");

    AivKernel kernel(opt.elfPath, "clos_scale_mix_write");
    TileXR::TileXRSockExchange exchange(int(opt.world), int(opt.rank));
    Check(exchange.Init(kTimeoutMs), "TileXRSockExchange::Init");
    StartClock clock(opt.rank, opt.world, stream, exchange, opt.clockLeadMs);

    const PeerSchedule psPair = BuildPeerSchedule(TrafficMode::Pairwise, opt.rank, opt.world, localRankSize);
    const PeerSchedule psA2a = BuildPeerSchedule(TrafficMode::AllToAll, opt.rank, opt.world, localRankSize);

    DeviceBuffer coresBuf, batchesBuf, indicesBuf, peerTablesBuf, timingsBuf;
    uint64_t clockMarker = 1;
    uint32_t totalFailed = 0;

    bool haveFilled = false;
    TrafficMode lastFilledMode = TrafficMode::Pairwise;
    uint64_t lastFilledBytes = 0;
    uint32_t lastFilledSlots = 0;

    for (const auto &cs : opt.cases) {
        const auto &ps = (cs.mode == TrafficMode::AllToAll) ? psA2a : psPair;
        const uint32_t numPeers = uint32_t(ps.dstPeers.size());
        const uint32_t totalRounds = opt.warmup + opt.samples;

        const uint64_t maxSlotsByMem = halfArena / cs.totalBytes;
        Require(maxSlotsByMem >= 1ULL, "totalBytes exceeds half peerMem arena");
        const uint64_t desiredSlots = std::max<uint64_t>(
            2ULL, (128ULL * 1024ULL * 1024ULL + cs.totalBytes - 1ULL) / cs.totalBytes);
        const uint32_t slots = uint32_t(std::min<uint64_t>(
            {maxSlotsByMem, desiredSlots, uint64_t(totalRounds), 64ULL}));

        if (!haveFilled || lastFilledMode != cs.mode || lastFilledBytes != cs.totalBytes || lastFilledSlots != slots) {
            FillSourceSlots(localSendArenaBase, opt.rank, ps, slots, cs.totalBytes);
            haveFilled = true;
            lastFilledMode = cs.mode;
            lastFilledBytes = cs.totalBytes;
            lastFilledSlots = slots;
        }
        // Clear receive arena for this case's slots
        Check(aclrtMemset(reinterpret_cast<void *>(localRecvArenaBase),
            size_t(slots) * cs.totalBytes, 0, size_t(slots) * cs.totalBytes), "zero recv arena");

        const auto tables = BuildCasePeerTables(qps, ps, localSendArenaBase,
            peerMemRecvArenas, recvArenaOffset, cs.totalBytes, cs.chunkBytes);
        peerTablesBuf.Upload(tables.bytes.data(), tables.bytes.size());

        std::vector<double> sAclUs, sKernelUs, sUrmaUs, sSixUs, sTwoUs, sUrmaSubUs, sMemUs, sMemSubUs;
        RoundPayload metaSample{};
        bool caseVerified = true;

        for (uint32_t r = 0; r < totalRounds; ++r) {
            const uint32_t slot = r % slots;
            const uint64_t slotByteOff = uint64_t(slot) * cs.totalBytes;

            auto rp = BuildRound(opt, cs, ps, tables, qps, slotByteOff);
            if (r == 0) {
                metaSample = rp;
            }
            const uint32_t launchBlocks = uint32_t(rp.cores.size());
            coresBuf.Upload(rp.cores.data(), rp.cores.size() * sizeof(CoreDesc));
            if (!rp.batches.empty()) {
                batchesBuf.Upload(rp.batches.data(), rp.batches.size() * sizeof(Batch));
            } else {
                batchesBuf.Resize(sizeof(Batch));
            }
            if (!rp.indices.empty()) {
                indicesBuf.Upload(rp.indices.data(), rp.indices.size() * sizeof(uint32_t));
            } else {
                indicesBuf.Resize(64);
            }
            timingsBuf.Zero(size_t(launchBlocks) * sizeof(CoreTiming));

            const bool measured = (r >= opt.warmup);
            Barrier(exchange, opt.world);
            if (measured) {
                clock.Enqueue(clockMarker++);
                Check(aclrtRecordEvent(startEvt, stream), "aclrtRecordEvent(start)");
            }
            kernel.Launch(stream, launchBlocks, coresBuf, batchesBuf, indicesBuf, peerTablesBuf, timingsBuf);
            if (measured) {
                Check(aclrtRecordEvent(stopEvt, stream), "aclrtRecordEvent(stop)");
            }
            Check(aclrtSynchronizeStreamWithTimeout(stream, kTimeoutMs), "sync round stream");

            if (measured) {
                float ms = 0.0f;
                Check(aclrtEventElapsedTime(&ms, startEvt, stopEvt), "aclrtEventElapsedTime");
                const double aclUs = double(ms) * 1000.0;
                std::vector<CoreTiming> timings(launchBlocks);
                Download(timings.data(), timings.size() * sizeof(CoreTiming),
                    reinterpret_cast<uint64_t>(timingsBuf.ptr));
                const auto rm = SummarizeTimings(timings, clock.CyclesPerSecond(), aclUs);
                std::array<double, 8> mine = {rm.aclUs, rm.kernelUs, rm.urmaUs, rm.sixUs,
                    rm.twoUs, rm.urmaSubUs, rm.memUs, rm.memSubUs};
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
                uint32_t badK = 0, badSrc = 0;
                uint64_t badW = 0, gotV = 0, expV = 0;
                if (!VerifyRecvSlot(localRecvArenaBase + slotByteOff, opt.rank, ps,
                        slot, cs.totalBytes, badK, badSrc, badW, gotV, expV)) {
                    localFail = 1;
                    std::cerr << "VERIFY_FAIL key=" << cs.key << " rank=" << opt.rank
                              << " round=" << r << " slot=" << slot << " peerIdx=" << badK
                              << " src=" << badSrc << " word=" << badW
                              << " got=0x" << std::hex << gotV << " exp=0x" << expV << std::dec << std::endl;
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
                      << "\"mode\":\"" << (cs.mode == TrafficMode::AllToAll ? "alltoall" : "pairwise") << "\","
                      << "\"num_peers\":" << numPeers << ","
                      << "\"qps_six\":" << opt.six << ","
                      << "\"qps_two\":" << opt.two << ","
                      << "\"mem_cores\":" << opt.memCores << ","
                      << "\"batch\":" << opt.batch << ","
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
    aclrtDestroyEvent(stopEvt);
    aclrtDestroyEvent(startEvt);
    aclrtDestroyStream(stream);
    Check(TileXRCommDestroy(comm), "TileXRCommDestroy");
    aclFinalize();

    if (totalFailed > 0) {
        throw std::runtime_error("verification failed on " + std::to_string(totalFailed) + " cases");
    }
    if (opt.rank == 0) {
        std::cout << "BENCH_ALL_PASS cases=" << opt.cases.size() << std::endl;
    }
}

} // namespace

int main(int argc, char **argv)
{
    try {
        Run(ParseArgs(argc, argv));
        return 0;
    } catch (const std::exception &ex) {
        std::cerr << "BENCH_FATAL " << ex.what() << std::endl;
        return 1;
    }
}
