/*
 * Host harness for Ascend950DT 6-step SDMA benchmark suite.
 * Links unmodified TileXRA5SDMABackend and validates every measured round.
 */

#include <algorithm>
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
#include <vector>

#include "acl/acl.h"
#include "comm_args.h"
#include "runtime/kernel.h"
#include "sdma/tilexr_sdma_a5_backend.h"
#include "tilexr_sdma_a5_types.h"
#include "tilexr_sdma_types.h"

#ifndef RT_DEV_BINARY_MAGIC_ELF_AIVEC
#define RT_DEV_BINARY_MAGIC_ELF_AIVEC 0x41415246U
#endif

namespace {

constexpr uint64_t kScratchStride = 4096ULL;
constexpr uint64_t kTailGuardBytes = 4096ULL;
constexpr uint8_t kDstGuardByte = 0x5AU;
constexpr uint8_t kSrcGuardByte = 0xA5U;
constexpr uint64_t kStatsWords = 16ULL;

struct SDMABatchCopy {
    uint64_t dst;
    uint64_t src;
    uint32_t bytes;
    uint32_t reserved;
};
static_assert(sizeof(SDMABatchCopy) == 24U, "batch descriptor ABI");

struct PrewarmArgs {
    GM_ADDR commArgsGM;
    GM_ADDR statsGM;
    uint64_t channelCount;
};
static_assert(sizeof(PrewarmArgs) == 24U, "PrewarmArgs ABI");

struct ClockCalArgs {
    GM_ADDR statsGM;
    uint64_t spinCycles;
};
static_assert(sizeof(ClockCalArgs) == 16U, "ClockCalArgs ABI");

struct BenchArgs {
    GM_ADDR workspaceGM;
    GM_ADDR scratchGM;
    GM_ADDR reqsGM;
    GM_ADDR statsGM;
    GM_ADDR traceGM;
    uint64_t channels;
    uint64_t aivCount;
    uint64_t perChannel;
    uint64_t mode;
    uint64_t batchSqes;
    uint64_t window;
    uint64_t flags;
};
static_assert(sizeof(BenchArgs) == 96U, "BenchArgs ABI");

struct Config {
    bool calibrateClock = false;
    int32_t device = 0;
    std::string warmBin;
    std::string benchBin;
    std::string caseId = "case";
    uint64_t mode = 1;
    uint64_t channels = 32;
    uint64_t aivs = 32;
    uint64_t perChannel = 1600;
    uint64_t payload = 512;
    uint64_t stride = 4096;
    uint64_t batchSqes = 128;
    uint64_t window = 2;
    uint64_t prewarm = 1;
    uint64_t warmups = 10;
    uint64_t rounds = 10;
    uint64_t trace = 0;
    double nsPerTick = 1.0;
    std::string jsonOut;
};

struct StatsSummary {
    double mean = 0.0;
    double median = 0.0;
    double minVal = 0.0;
    double maxVal = 0.0;
    double stdev = 0.0;
};

struct DistSummary {
    size_t count = 0;
    double p50Us = 0.0;
    double p99Us = 0.0;
    double maxUs = 0.0;
};

uint8_t g_prewarmStub = 0U;
uint8_t g_clockStub = 0U;
uint8_t g_benchStub = 0U;

void CheckAcl(aclError rc, const char* what)
{
    if (rc != ACL_SUCCESS) {
        const char* recent = aclGetRecentErrMsg();
        throw std::runtime_error(
            std::string(what) + " failed: aclError=" + std::to_string(rc) +
            (recent ? (std::string(" recent=") + recent) : ""));
    }
}

void CheckRt(rtError_t rc, const char* what)
{
    if (rc != RT_ERROR_NONE) {
        throw std::runtime_error(
            std::string(what) + " failed: rtError=" + std::to_string(rc));
    }
}

std::vector<uint8_t> ReadFileBytes(const std::string& path)
{
    std::ifstream ifs(path, std::ios::binary | std::ios::ate);
    if (!ifs) {
        throw std::runtime_error("Cannot open binary: " + path);
    }
    const std::streamsize sz = ifs.tellg();
    if (sz <= 0) {
        throw std::runtime_error("Empty binary: " + path);
    }
    std::vector<uint8_t> buf(static_cast<size_t>(sz));
    ifs.seekg(0, std::ios::beg);
    if (!ifs.read(reinterpret_cast<char*>(buf.data()), sz)) {
        throw std::runtime_error("Failed to read binary: " + path);
    }
    return buf;
}

void* RegisterBinary(const std::vector<uint8_t>& blob, const char* label)
{
    rtDevBinary_t bin {};
    bin.data = blob.data();
    bin.length = static_cast<uint32_t>(blob.size());
    bin.magic = RT_DEV_BINARY_MAGIC_ELF_AIVEC;
    bin.version = 0U;
    void* handle = nullptr;
    CheckRt(rtDevBinaryRegister(&bin, &handle), label);
    return handle;
}

double PercentileSorted(const std::vector<double>& sorted, double p)
{
    if (sorted.empty()) {
        return 0.0;
    }
    if (sorted.size() == 1U) {
        return sorted[0];
    }
    const double idx = p * static_cast<double>(sorted.size() - 1U);
    const size_t lo = static_cast<size_t>(std::floor(idx));
    const size_t hi = std::min(lo + 1U, sorted.size() - 1U);
    const double frac = idx - static_cast<double>(lo);
    return sorted[lo] * (1.0 - frac) + sorted[hi] * frac;
}

StatsSummary ComputeStats(std::vector<double> vals)
{
    StatsSummary st;
    if (vals.empty()) {
        return st;
    }
    std::sort(vals.begin(), vals.end());
    st.minVal = vals.front();
    st.maxVal = vals.back();
    st.median = PercentileSorted(vals, 0.5);
    double sum = 0.0;
    for (double v : vals) {
        sum += v;
    }
    st.mean = sum / static_cast<double>(vals.size());
    if (vals.size() > 1U) {
        double acc = 0.0;
        for (double v : vals) {
            const double d = v - st.mean;
            acc += d * d;
        }
        st.stdev = std::sqrt(acc / static_cast<double>(vals.size() - 1U));
    }
    return st;
}

DistSummary ComputeDistUs(std::vector<double> vals)
{
    DistSummary d;
    if (vals.empty()) {
        return d;
    }
    std::sort(vals.begin(), vals.end());
    d.count = vals.size();
    d.p50Us = PercentileSorted(vals, 0.50);
    d.p99Us = PercentileSorted(vals, 0.99);
    d.maxUs = vals.back();
    return d;
}

void WriteJsonStats(std::ostream& os, const StatsSummary& st, int prec = 6)
{
    os << std::fixed << std::setprecision(prec)
       << "{\"mean\":" << st.mean
       << ",\"median\":" << st.median
       << ",\"min\":" << st.minVal
       << ",\"max\":" << st.maxVal
       << ",\"stdev\":" << st.stdev << "}";
}

bool AllBytesEqual(const uint8_t* ptr, size_t len, uint8_t expected)
{
    uint64_t word = expected;
    word |= word << 8;
    word |= word << 16;
    word |= word << 32;
    size_t i = 0;
    while (i < len && (reinterpret_cast<uintptr_t>(ptr + i) & 7U) != 0U) {
        if (ptr[i] != expected) {
            return false;
        }
        ++i;
    }
    while (i + 8U <= len) {
        uint64_t got = 0;
        std::memcpy(&got, ptr + i, sizeof(got));
        if (got != word) {
            return false;
        }
        i += 8U;
    }
    while (i < len) {
        if (ptr[i] != expected) {
            return false;
        }
        ++i;
    }
    return true;
}

void FillPatterns(
    std::vector<uint8_t>& srcA,
    std::vector<uint8_t>& srcB,
    uint64_t totalPkts,
    uint64_t payload,
    uint64_t stride)
{
    const size_t arenaBytes = srcA.size();
    std::memset(srcA.data(), kSrcGuardByte, arenaBytes);
    std::memset(srcB.data(), kSrcGuardByte, arenaBytes);
    for (uint64_t i = 0; i < totalPkts; ++i) {
        uint8_t* pA = srcA.data() + i * stride;
        uint8_t* pB = srcB.data() + i * stride;
        const uint64_t seedBase = (i + 1ULL) * 0x9E3779B97F4A7C15ULL;
        uint64_t off = 0;
        while (off + 8ULL <= payload) {
            const uint64_t v = seedBase ^ (off * 0xBF58476D1CE4E5B9ULL + 0x94D049BB133111EBULL);
            const uint64_t inv = ~v;
            std::memcpy(pA + off, &v, sizeof(v));
            std::memcpy(pB + off, &inv, sizeof(inv));
            off += 8ULL;
        }
        while (off < payload) {
            const uint8_t b = static_cast<uint8_t>(((seedBase >> ((off & 7ULL) * 8ULL)) ^ off) & 0xFFU);
            pA[off] = b;
            pB[off] = static_cast<uint8_t>(~b);
            ++off;
        }
    }
}

std::vector<uint64_t> VerifyWorkspaceIdle(void* wsDev, uint64_t channels, const char* stage)
{
    TileXR::detail::A5SdmaWorkspace ws {};
    CheckAcl(
        aclrtMemcpy(&ws, sizeof(ws), wsDev, sizeof(ws), ACL_MEMCPY_DEVICE_TO_HOST),
        "D2H workspace");
    std::vector<uint64_t> sqMods(channels, 0ULL);
    for (uint64_t ch = 0; ch < channels; ++ch) {
        const auto& c = ws.channels[ch];
        if (c.head != c.tail || c.outstanding != 0U) {
            std::ostringstream oss;
            oss << stage << ": channel " << ch << " not idle (head=" << c.head
                << " tail=" << c.tail << " outstanding=" << c.outstanding << ")";
            throw std::runtime_error(oss.str());
        }
        sqMods[ch] = c.sqBase & 4095ULL;
    }
    return sqMods;
}

float LaunchAndTimeMs(
    const void* stub,
    uint32_t blockDim,
    void* args,
    uint32_t argsSize,
    aclrtStream stream,
    aclrtEvent evStart,
    aclrtEvent evEnd)
{
    CheckAcl(aclrtRecordEvent(evStart, stream), "aclrtRecordEvent start");
    CheckRt(rtKernelLaunch(stub, blockDim, args, argsSize, nullptr, stream), "rtKernelLaunch");
    CheckAcl(aclrtRecordEvent(evEnd, stream), "aclrtRecordEvent end");
    CheckAcl(aclrtSynchronizeStream(stream), "aclrtSynchronizeStream");
    float ms = 0.0f;
    CheckAcl(aclrtEventElapsedTime(&ms, evStart, evEnd), "aclrtEventElapsedTime");
    return ms;
}

std::string EscapeJson(const std::string& s)
{
    std::ostringstream oss;
    for (char c : s) {
        if (c == '\\' || c == '"') {
            oss << '\\' << c;
        } else if (c == '\n') {
            oss << "\\n";
        } else if (c == '\r') {
            oss << "\\r";
        } else if (c == '\t') {
            oss << "\\t";
        } else {
            oss << c;
        }
    }
    return oss.str();
}

int RunClockCalibration(const Config& cfg)
{
    CheckAcl(aclInit(nullptr), "aclInit");
    CheckAcl(aclrtSetDevice(cfg.device), "aclrtSetDevice");
    aclrtContext ctx = nullptr;
    CheckAcl(aclrtCreateContext(&ctx, cfg.device), "aclrtCreateContext");
    CheckAcl(aclrtSetCurrentContext(ctx), "aclrtSetCurrentContext");
    aclrtStream stream = nullptr;
    CheckAcl(aclrtCreateStream(&stream), "aclrtCreateStream");
    aclrtEvent evStart = nullptr, evEnd = nullptr;
    CheckAcl(aclrtCreateEvent(&evStart), "aclrtCreateEvent start");
    CheckAcl(aclrtCreateEvent(&evEnd), "aclrtCreateEvent end");

    auto warmBlob = ReadFileBytes(cfg.warmBin);
    void* warmHandle = RegisterBinary(warmBlob, "register warm");
    CheckRt(
        rtFunctionRegister(
            warmHandle, &g_clockStub, "sdma_clock_cal_kernel", "sdma_clock_cal_kernel", 0U),
        "register sdma_clock_cal_kernel");

    void* statsDev = nullptr;
    CheckAcl(aclrtMalloc(&statsDev, 64U, ACL_MEM_MALLOC_HUGE_FIRST), "malloc stats");
    CheckAcl(aclrtMemset(statsDev, 64U, 0, 64U), "memset stats");

    const std::vector<uint64_t> spins = {
        10000000ULL, 20000000ULL, 40000000ULL, 80000000ULL, 120000000ULL, 160000000ULL
    };
    // Untimed warmup launch to eliminate first-launch jitter.
    {
        ClockCalArgs warmArgs {static_cast<GM_ADDR>(statsDev), 2000000ULL};
        (void)LaunchAndTimeMs(&g_clockStub, 1U, &warmArgs, sizeof(warmArgs), stream, evStart, evEnd);
    }

    std::vector<double> xs, ys;
    std::vector<uint64_t> tickPts;
    std::vector<double> usPts;
    for (uint64_t sp : spins) {
        ClockCalArgs args {static_cast<GM_ADDR>(statsDev), sp};
        const float ms = LaunchAndTimeMs(
            &g_clockStub, 1U, &args, sizeof(args), stream, evStart, evEnd);
        uint64_t hostStats[8] = {};
        CheckAcl(
            aclrtMemcpy(hostStats, sizeof(hostStats), statsDev, sizeof(hostStats), ACL_MEMCPY_DEVICE_TO_HOST),
            "D2H clock stats");
        if (hostStats[0] != 0ULL || hostStats[3] == 0ULL) {
            throw std::runtime_error("Clock cal kernel returned invalid status/ticks");
        }
        const uint64_t ticks = hostStats[3];
        const double us = static_cast<double>(ms) * 1000.0;
        xs.push_back(static_cast<double>(ticks));
        ys.push_back(us);
        tickPts.push_back(ticks);
        usPts.push_back(us);
    }

    double sumX = 0.0, sumY = 0.0;
    const double n = static_cast<double>(xs.size());
    for (size_t i = 0; i < xs.size(); ++i) {
        sumX += xs[i];
        sumY += ys[i];
    }
    const double meanX = sumX / n;
    const double meanY = sumY / n;
    double sxx = 0.0, sxy = 0.0, syy = 0.0;
    for (size_t i = 0; i < xs.size(); ++i) {
        const double dx = xs[i] - meanX;
        const double dy = ys[i] - meanY;
        sxx += dx * dx;
        sxy += dx * dy;
        syy += dy * dy;
    }
    const double usPerTick = sxy / sxx;
    const double interceptUs = meanY - usPerTick * meanX;
    const double nsPerTick = usPerTick * 1000.0;
    double ssRes = 0.0;
    double maxAbsResidUs = 0.0;
    for (size_t i = 0; i < xs.size(); ++i) {
        const double pred = interceptUs + usPerTick * xs[i];
        const double r = ys[i] - pred;
        ssRes += r * r;
        maxAbsResidUs = std::max(maxAbsResidUs, std::abs(r));
    }
    const double r2 = 1.0 - (ssRes / syy);

    std::ostringstream oss;
    oss << std::fixed << std::setprecision(10)
        << "{\n"
        << "  \"device\": " << cfg.device << ",\n"
        << "  \"ns_per_tick\": " << nsPerTick << ",\n"
        << "  \"intercept_us\": " << std::setprecision(4) << interceptUs << ",\n"
        << "  \"r2\": " << std::setprecision(10) << r2 << ",\n"
        << "  \"max_abs_resid_us\": " << std::setprecision(4) << maxAbsResidUs << ",\n"
        << "  \"points\": [\n";
    for (size_t i = 0; i < spins.size(); ++i) {
        oss << "    {\"spin_cycles\": " << spins[i]
            << ", \"ticks\": " << tickPts[i]
            << ", \"event_us\": " << std::setprecision(4) << usPts[i] << "}"
            << (i + 1U < spins.size() ? "," : "") << "\n";
    }
    oss << "  ]\n}\n";
    if (!cfg.jsonOut.empty()) {
        std::ofstream ofs(cfg.jsonOut);
        ofs << oss.str();
        if (!ofs) {
            throw std::runtime_error("Failed to write clock calibration JSON");
        }
    }
    std::cout << oss.str();

    CheckRt(rtDevBinaryUnRegister(warmHandle), "unregister warm");
    CheckAcl(aclrtFree(statsDev), "free stats");
    CheckAcl(aclrtDestroyEvent(evStart), "destroy evStart");
    CheckAcl(aclrtDestroyEvent(evEnd), "destroy evEnd");
    CheckAcl(aclrtDestroyStream(stream), "destroy stream");
    CheckAcl(aclrtDestroyContext(ctx), "destroy ctx");
    CheckAcl(aclrtResetDevice(cfg.device), "reset device");
    CheckAcl(aclFinalize(), "aclFinalize");

    if (!(r2 > 0.9999 && nsPerTick > 0.8 && nsPerTick < 1.2)) {
        throw std::runtime_error("Clock calibration sanity gate failed");
    }
    return 0;
}

int RunBenchmarkCase(const Config& cfg)
{
    if (cfg.channels == 0 || cfg.channels > TileXR::detail::TILEXR_SDMA_A5_CHANNEL_COUNT ||
        cfg.aivs == 0 || cfg.perChannel == 0 || cfg.payload == 0 || cfg.stride < cfg.payload ||
        cfg.rounds == 0) {
        throw std::runtime_error("Invalid benchmark parameters");
    }
    if (cfg.mode != 0 && (cfg.aivs != cfg.channels || cfg.batchSqes < 2 || cfg.batchSqes > 512)) {
        throw std::runtime_error("Invalid batch mode parameters");
    }
    if (cfg.mode == 1 && (cfg.window < 1 || cfg.window > 2)) {
        throw std::runtime_error("Window must be 1 or 2 for mode=1");
    }

    const uint64_t totalPkts = cfg.channels * cfg.perChannel;
    const size_t arenaBytes = static_cast<size_t>(totalPkts * cfg.stride + kTailGuardBytes);
    const size_t reqsBytes = static_cast<size_t>(totalPkts * sizeof(SDMABatchCopy));
    const size_t scratchBytes = static_cast<size_t>(cfg.channels * kScratchStride);
    const size_t statsBytes = static_cast<size_t>(cfg.aivs * kStatsWords * sizeof(uint64_t));
    const bool enableTrace = (cfg.trace != 0 && cfg.mode == 0);
    const size_t traceBytes = enableTrace ?
        static_cast<size_t>(totalPkts * sizeof(TileXR::SDMASubmitTrace)) : 64U;

    CheckAcl(aclInit(nullptr), "aclInit");
    CheckAcl(aclrtSetDevice(cfg.device), "aclrtSetDevice");
    aclrtContext ctx = nullptr;
    CheckAcl(aclrtCreateContext(&ctx, cfg.device), "aclrtCreateContext");
    CheckAcl(aclrtSetCurrentContext(ctx), "aclrtSetCurrentContext");
    aclrtStream stream = nullptr;
    CheckAcl(aclrtCreateStream(&stream), "aclrtCreateStream");
    aclrtEvent evStart = nullptr, evEnd = nullptr;
    CheckAcl(aclrtCreateEvent(&evStart), "aclrtCreateEvent start");
    CheckAcl(aclrtCreateEvent(&evEnd), "aclrtCreateEvent end");

    TileXR::TileXRA5SDMABackend backend;
    if (!backend.Init(cfg.device)) {
        throw std::runtime_error("TileXRA5SDMABackend::Init failed");
    }
    GM_ADDR wsDev = backend.GetWorkspaceDev();
    if (wsDev == nullptr) {
        throw std::runtime_error("SDMA workspace pointer is null");
    }

    auto warmBlob = ReadFileBytes(cfg.warmBin);
    auto benchBlob = ReadFileBytes(cfg.benchBin);
    void* warmHandle = RegisterBinary(warmBlob, "register warm");
    void* benchHandle = RegisterBinary(benchBlob, "register bench");
    CheckRt(
        rtFunctionRegister(
            warmHandle, &g_prewarmStub, "sdma_prewarm_kernel", "sdma_prewarm_kernel", 0U),
        "register sdma_prewarm_kernel");
    CheckRt(
        rtFunctionRegister(
            benchHandle, &g_benchStub, "sdma_bench_kernel", "sdma_bench_kernel", 0U),
        "register sdma_bench_kernel");

    TileXR::CommArgs hostComm {};
    hostComm.rank = 0;
    hostComm.localRank = 0;
    hostComm.rankSize = 1;
    hostComm.localRankSize = 1;
    hostComm.extraFlag = TileXR::ExtraFlag::SDMA;
    hostComm.sdmaWorkspacePtr = wsDev;

    void* commDev = nullptr;
    void* warmStatsDev = nullptr;
    void* srcADev = nullptr;
    void* srcBDev = nullptr;
    void* dstDev = nullptr;
    void* reqsADev = nullptr;
    void* reqsBDev = nullptr;
    void* scratchDev = nullptr;
    void* statsDev = nullptr;
    void* traceDev = nullptr;
    CheckAcl(aclrtMalloc(&commDev, sizeof(hostComm), ACL_MEM_MALLOC_HUGE_FIRST), "malloc comm");
    CheckAcl(aclrtMalloc(&warmStatsDev, 64U, ACL_MEM_MALLOC_HUGE_FIRST), "malloc warmStats");
    CheckAcl(aclrtMalloc(&srcADev, arenaBytes, ACL_MEM_MALLOC_HUGE_FIRST), "malloc srcA");
    CheckAcl(aclrtMalloc(&srcBDev, arenaBytes, ACL_MEM_MALLOC_HUGE_FIRST), "malloc srcB");
    CheckAcl(aclrtMalloc(&dstDev, arenaBytes, ACL_MEM_MALLOC_HUGE_FIRST), "malloc dst");
    CheckAcl(aclrtMalloc(&reqsADev, reqsBytes, ACL_MEM_MALLOC_HUGE_FIRST), "malloc reqsA");
    CheckAcl(aclrtMalloc(&reqsBDev, reqsBytes, ACL_MEM_MALLOC_HUGE_FIRST), "malloc reqsB");
    CheckAcl(aclrtMalloc(&scratchDev, scratchBytes, ACL_MEM_MALLOC_HUGE_FIRST), "malloc scratch");
    CheckAcl(aclrtMalloc(&statsDev, statsBytes, ACL_MEM_MALLOC_HUGE_FIRST), "malloc stats");
    CheckAcl(aclrtMalloc(&traceDev, traceBytes, ACL_MEM_MALLOC_HUGE_FIRST), "malloc trace");

    CheckAcl(
        aclrtMemcpy(commDev, sizeof(hostComm), &hostComm, sizeof(hostComm), ACL_MEMCPY_HOST_TO_DEVICE),
        "H2D comm");
    CheckAcl(aclrtMemset(warmStatsDev, 64U, 0, 64U), "memset warmStats");
    CheckAcl(aclrtMemset(scratchDev, scratchBytes, 0, scratchBytes), "memset scratch");
    CheckAcl(aclrtMemset(traceDev, traceBytes, 0, traceBytes), "memset trace");

    std::vector<uint8_t> hostSrcA(arenaBytes);
    std::vector<uint8_t> hostSrcB(arenaBytes);
    std::vector<uint8_t> hostDst(arenaBytes);
    FillPatterns(hostSrcA, hostSrcB, totalPkts, cfg.payload, cfg.stride);

    std::vector<SDMABatchCopy> hostReqsA(totalPkts);
    std::vector<SDMABatchCopy> hostReqsB(totalPkts);
    const uint64_t srcABase = reinterpret_cast<uint64_t>(srcADev);
    const uint64_t srcBBase = reinterpret_cast<uint64_t>(srcBDev);
    const uint64_t dstBase = reinterpret_cast<uint64_t>(dstDev);
    for (uint64_t i = 0; i < totalPkts; ++i) {
        // Reverse distinct destination slots verify routing and catch aliasing.
        const uint64_t srcOff = i * cfg.stride;
        const uint64_t dstOff = (totalPkts - 1ULL - i) * cfg.stride;
        hostReqsA[i] = {dstBase + dstOff, srcABase + srcOff, static_cast<uint32_t>(cfg.payload), 0U};
        hostReqsB[i] = {dstBase + dstOff, srcBBase + srcOff, static_cast<uint32_t>(cfg.payload), 0U};
    }

    CheckAcl(aclrtMemcpy(srcADev, arenaBytes, hostSrcA.data(), arenaBytes, ACL_MEMCPY_HOST_TO_DEVICE), "H2D srcA");
    CheckAcl(aclrtMemcpy(srcBDev, arenaBytes, hostSrcB.data(), arenaBytes, ACL_MEMCPY_HOST_TO_DEVICE), "H2D srcB");
    CheckAcl(aclrtMemcpy(reqsADev, reqsBytes, hostReqsA.data(), reqsBytes, ACL_MEMCPY_HOST_TO_DEVICE), "H2D reqsA");
    CheckAcl(aclrtMemcpy(reqsBDev, reqsBytes, hostReqsB.data(), reqsBytes, ACL_MEMCPY_HOST_TO_DEVICE), "H2D reqsB");

    double prewarmEventMs = 0.0;
    double prewarmCycleMs = 0.0;
    if (cfg.prewarm != 0) {
        PrewarmArgs pArgs {static_cast<GM_ADDR>(commDev), static_cast<GM_ADDR>(warmStatsDev), cfg.channels};
        prewarmEventMs = static_cast<double>(
            LaunchAndTimeMs(&g_prewarmStub, 1U, &pArgs, sizeof(pArgs), stream, evStart, evEnd));
        uint64_t wStats[8] = {};
        CheckAcl(aclrtMemcpy(wStats, sizeof(wStats), warmStatsDev, sizeof(wStats), ACL_MEMCPY_DEVICE_TO_HOST), "D2H warmStats");
        if (wStats[0] != 0ULL || wStats[3] != cfg.channels) {
            throw std::runtime_error("SDMAPrewarmSqPages failed: status=" + std::to_string(wStats[0]));
        }
        prewarmCycleMs = static_cast<double>(wStats[2] - wStats[1]) * cfg.nsPerTick / 1e6;
        VerifyWorkspaceIdle(wsDev, cfg.channels, "post-prewarm");
    }

    std::vector<double> roundMpps, roundGbps, roundWallUs, roundIssueUs, roundMainEvtMs, roundWarmMs;
    std::vector<double> roundBoundaryCleanUs, roundNonBoundaryCleanUs;
    size_t lastBoundaryCount = 0, lastNonBoundaryCount = 0;
    DistSummary aggBoundDist, aggNonBoundDist;
    std::vector<double> allBoundClean, allNonBoundClean;
    bool allVerified = true;
    uint64_t expectedSqesPerCh = 0;
    uint64_t expectedDoorbellsPerCh = 0;
    uint64_t lastNumBatches = 0;

    std::ostringstream roundsJson;
    roundsJson << "[\n";
    std::vector<uint64_t> hostStats(cfg.aivs * kStatsWords);

    for (uint64_t r = 0; r < cfg.rounds; ++r) {
        const bool odd = (r & 1ULL) != 0ULL;
        void* warmReqsDev = odd ? reqsADev : reqsBDev;
        void* measReqsDev = odd ? reqsBDev : reqsADev;
        void* measSrcDev = odd ? srcBDev : srcADev;
        const std::vector<uint8_t>& measHostSrc = odd ? hostSrcB : hostSrcA;
        const std::vector<SDMABatchCopy>& measHostReqs = odd ? hostReqsB : hostReqsA;

        // Reset destination arena with guard byte before warmup so stale data cannot pass.
        CheckAcl(aclrtMemset(dstDev, arenaBytes, kDstGuardByte, arenaBytes), "memset dst");

        double warmTotalMs = 0.0;
        for (uint64_t w = 0; w < cfg.warmups; ++w) {
            BenchArgs wArgs {
                wsDev, static_cast<GM_ADDR>(scratchDev), static_cast<GM_ADDR>(warmReqsDev),
                static_cast<GM_ADDR>(statsDev), static_cast<GM_ADDR>(traceDev),
                cfg.channels, cfg.aivs, cfg.perChannel, cfg.mode, cfg.batchSqes, cfg.window, 0ULL
            };
            warmTotalMs += static_cast<double>(
                LaunchAndTimeMs(&g_benchStub, static_cast<uint32_t>(cfg.aivs), &wArgs, sizeof(wArgs), stream, evStart, evEnd));
            CheckAcl(aclrtMemcpy(hostStats.data(), statsBytes, statsDev, statsBytes, ACL_MEMCPY_DEVICE_TO_HOST), "D2H warmup stats");
            for (uint64_t a = 0; a < cfg.aivs; ++a) {
                if (hostStats[a * kStatsWords] != 0ULL) {
                    throw std::runtime_error(
                        "Warmup kernel failed round=" + std::to_string(r) +
                        " w=" + std::to_string(w) + " aiv=" + std::to_string(a) +
                        " rc=" + std::to_string(hostStats[a * kStatsWords]));
                }
            }
        }

        if (enableTrace) {
            CheckAcl(aclrtMemset(traceDev, traceBytes, 0, traceBytes), "memset trace");
        }
        BenchArgs mArgs {
            wsDev, static_cast<GM_ADDR>(scratchDev), static_cast<GM_ADDR>(measReqsDev),
            static_cast<GM_ADDR>(statsDev), static_cast<GM_ADDR>(traceDev),
            cfg.channels, cfg.aivs, cfg.perChannel, cfg.mode, cfg.batchSqes, cfg.window,
            enableTrace ? 1ULL : 0ULL
        };
        const double mainEvtMs = static_cast<double>(
            LaunchAndTimeMs(&g_benchStub, static_cast<uint32_t>(cfg.aivs), &mArgs, sizeof(mArgs), stream, evStart, evEnd));

        CheckAcl(aclrtMemcpy(hostStats.data(), statsBytes, statsDev, statsBytes, ACL_MEMCPY_DEVICE_TO_HOST), "D2H stats");
        uint64_t minStart = std::numeric_limits<uint64_t>::max();
        uint64_t maxIssue = 0ULL;
        uint64_t maxEnd = 0ULL;
        uint64_t sumPkts = 0ULL;
        uint64_t sumSqes = 0ULL;
        uint64_t sumDoorbells = 0ULL;
        uint64_t depthVal = 0ULL;
        std::vector<uint64_t> chSqMod(cfg.channels, 0ULL);
        for (uint64_t a = 0; a < cfg.aivs; ++a) {
            const uint64_t* s = hostStats.data() + a * kStatsWords;
            if (s[0] != 0ULL) {
                throw std::runtime_error(
                    "Measured kernel failed round=" + std::to_string(r) +
                    " aiv=" + std::to_string(a) + " rc=" + std::to_string(s[0]));
            }
            minStart = std::min(minStart, s[1]);
            maxIssue = std::max(maxIssue, s[2]);
            maxEnd = std::max(maxEnd, s[3]);
            sumSqes += s[4];
            sumDoorbells += s[5];
            sumPkts += s[6];
            depthVal = s[8];
            lastNumBatches = s[10];
            if (a < cfg.channels) {
                chSqMod[a] = s[11];
            }
        }
        if (sumPkts != totalPkts) {
            throw std::runtime_error("Packet count mismatch: got=" + std::to_string(sumPkts) +
                                     " expected=" + std::to_string(totalPkts));
        }
        expectedSqesPerCh = sumSqes / cfg.channels;
        expectedDoorbellsPerCh = sumDoorbells / cfg.channels;

        const double wallUs = static_cast<double>(maxEnd - minStart) * cfg.nsPerTick / 1000.0;
        const double issueUs = static_cast<double>(maxIssue - minStart) * cfg.nsPerTick / 1000.0;
        const double mpps = static_cast<double>(totalPkts) / wallUs;
        const double gbps = mpps * static_cast<double>(cfg.payload) / 1000.0;

        // Full verification: 100% payload bytes, 100% stride/tail guards, queue state.
        CheckAcl(aclrtMemcpy(hostDst.data(), arenaBytes, dstDev, arenaBytes, ACL_MEMCPY_DEVICE_TO_HOST), "D2H dst");
        for (uint64_t i = 0; i < totalPkts; ++i) {
            const uint64_t srcOff = i * cfg.stride;
            const uint64_t dstOff = (totalPkts - 1ULL - i) * cfg.stride;
            if (std::memcmp(hostDst.data() + dstOff, measHostSrc.data() + srcOff, cfg.payload) != 0) {
                throw std::runtime_error(
                    "Payload mismatch round=" + std::to_string(r) + " pkt=" + std::to_string(i));
            }
            if (cfg.stride > cfg.payload &&
                !AllBytesEqual(hostDst.data() + dstOff + cfg.payload, cfg.stride - cfg.payload, kDstGuardByte)) {
                throw std::runtime_error(
                    "Stride guard corrupted round=" + std::to_string(r) + " slot=" + std::to_string(totalPkts - 1ULL - i));
            }
        }
        if (!AllBytesEqual(hostDst.data() + totalPkts * cfg.stride, kTailGuardBytes, kDstGuardByte)) {
            throw std::runtime_error("Tail guard corrupted round=" + std::to_string(r));
        }

        const std::vector<uint64_t> wsSqMods = VerifyWorkspaceIdle(wsDev, cfg.channels, "post-round");

        // In mode=2, verify all per-batch completion record lines match exact expected generations.
        if (cfg.mode == 2) {
            std::vector<uint8_t> hostScratch(scratchBytes);
            CheckAcl(aclrtMemcpy(hostScratch.data(), scratchBytes, scratchDev, scratchBytes, ACL_MEMCPY_DEVICE_TO_HOST), "D2H scratch");
            for (uint64_t ch = 0; ch < cfg.channels; ++ch) {
                const uint64_t* s = hostStats.data() + ch * kStatsWords;
                const uint32_t nb = static_cast<uint32_t>(s[10]);
                uint32_t expGen = static_cast<uint32_t>(s[12]);
                const auto* lines = reinterpret_cast<const TileXR::detail::A5SdmaCompletionLine*>(
                    hostScratch.data() + ch * kScratchStride);
                for (uint32_t b = 0; b < nb; ++b) {
                    expGen = TileXR::detail::A5SdmaNextGeneration(expGen);
                    const uint32_t gotGen = lines[2U * b + 1U].generation;
                    if (gotGen != expGen) {
                        throw std::runtime_error(
                            "Mode2 completion mismatch round=" + std::to_string(r) +
                            " ch=" + std::to_string(ch) + " batch=" + std::to_string(b) +
                            " got=" + std::to_string(gotGen) + " exp=" + std::to_string(expGen));
                    }
                }
            }
        }

        // Verify source & request immutability on first and final rounds.
        if (r == 0 || r + 1U == cfg.rounds) {
            std::vector<SDMABatchCopy> reqCheck(totalPkts);
            CheckAcl(aclrtMemcpy(reqCheck.data(), reqsBytes, measReqsDev, reqsBytes, ACL_MEMCPY_DEVICE_TO_HOST), "D2H reqs check");
            if (std::memcmp(reqCheck.data(), measHostReqs.data(), reqsBytes) != 0) {
                throw std::runtime_error("Request buffer mutated round=" + std::to_string(r));
            }
            CheckAcl(aclrtMemcpy(hostDst.data(), arenaBytes, measSrcDev, arenaBytes, ACL_MEMCPY_DEVICE_TO_HOST), "D2H src check");
            if (std::memcmp(hostDst.data(), measHostSrc.data(), arenaBytes) != 0) {
                throw std::runtime_error("Source buffer mutated round=" + std::to_string(r));
            }
        }

        if (enableTrace) {
            std::vector<TileXR::SDMASubmitTrace> hostTrace(totalPkts);
            CheckAcl(aclrtMemcpy(hostTrace.data(), traceBytes, traceDev, traceBytes, ACL_MEMCPY_DEVICE_TO_HOST), "D2H trace");
            for (uint64_t ch = 0; ch < cfg.channels; ++ch) {
                for (uint64_t p = 0; p < cfg.perChannel; ++p) {
                    const auto& tr = hostTrace[ch * cfg.perChannel + p];
                    const double cleanUs = static_cast<double>(tr.cacheCleanEnd - tr.cacheCleanBegin) * cfg.nsPerTick / 1000.0;
                    const uint64_t d = tr.depth ? tr.depth : 2049ULL;
                    const uint64_t baseOff = wsSqMods[ch];
                    const uint64_t off0 = (baseOff + static_cast<uint64_t>(tr.tail) * 64ULL) & 4095ULL;
                    const uint64_t off1 = (baseOff + (static_cast<uint64_t>(tr.tail + 1U) % d) * 64ULL) & 4095ULL;
                    if (off0 == 0ULL || off1 == 0ULL) {
                        allBoundClean.push_back(cleanUs);
                    } else {
                        allNonBoundClean.push_back(cleanUs);
                    }
                }
            }
        }

        roundMpps.push_back(mpps);
        roundGbps.push_back(gbps);
        roundWallUs.push_back(wallUs);
        roundIssueUs.push_back(issueUs);
        roundMainEvtMs.push_back(mainEvtMs);
        roundWarmMs.push_back(warmTotalMs);

        roundsJson << std::fixed << std::setprecision(6)
                   << "    {\"round\":" << r
                   << ",\"warmups\":" << cfg.warmups
                   << ",\"warmup_total_ms\":" << std::setprecision(4) << warmTotalMs
                   << ",\"main_event_ms\":" << std::setprecision(4) << mainEvtMs
                   << ",\"steady_wall_us\":" << std::setprecision(4) << wallUs
                   << ",\"issue_wall_us\":" << std::setprecision(4) << issueUs
                   << ",\"mpps\":" << std::setprecision(6) << mpps
                   << ",\"gbps\":" << std::setprecision(6) << gbps
                   << ",\"total_pkts\":" << totalPkts
                   << ",\"total_sqes\":" << sumSqes
                   << ",\"total_doorbells\":" << sumDoorbells
                   << ",\"verify_ok\":true}"
                   << (r + 1U < cfg.rounds ? "," : "") << "\n";
    }
    roundsJson << "  ]";

    if (enableTrace) {
        aggBoundDist = ComputeDistUs(allBoundClean);
        aggNonBoundDist = ComputeDistUs(allNonBoundClean);
        lastBoundaryCount = aggBoundDist.count;
        lastNonBoundaryCount = aggNonBoundDist.count;
    }

    const StatsSummary mppsSt = ComputeStats(roundMpps);
    const StatsSummary gbpsSt = ComputeStats(roundGbps);
    const StatsSummary wallSt = ComputeStats(roundWallUs);
    const StatsSummary issueSt = ComputeStats(roundIssueUs);
    const StatsSummary evtSt = ComputeStats(roundMainEvtMs);
    const StatsSummary warmSt = ComputeStats(roundWarmMs);

    std::ostringstream out;
    out << "{\n"
        << "  \"case_id\": \"" << EscapeJson(cfg.caseId) << "\",\n"
        << "  \"device\": " << cfg.device << ",\n"
        << "  \"mode\": " << cfg.mode << ",\n"
        << "  \"channels\": " << cfg.channels << ",\n"
        << "  \"aivs\": " << cfg.aivs << ",\n"
        << "  \"per_channel\": " << cfg.perChannel << ",\n"
        << "  \"total_pkts\": " << totalPkts << ",\n"
        << "  \"payload\": " << cfg.payload << ",\n"
        << "  \"stride\": " << cfg.stride << ",\n"
        << "  \"batch_sqes\": " << cfg.batchSqes << ",\n"
        << "  \"window\": " << cfg.window << ",\n"
        << "  \"prewarm\": " << cfg.prewarm << ",\n"
        << "  \"warmups\": " << cfg.warmups << ",\n"
        << "  \"rounds\": " << cfg.rounds << ",\n"
        << "  \"sqes_per_ch\": " << expectedSqesPerCh << ",\n"
        << "  \"doorbells_per_ch\": " << expectedDoorbellsPerCh << ",\n"
        << "  \"batches_per_ch\": " << lastNumBatches << ",\n"
        << "  \"ns_per_tick\": " << std::fixed << std::setprecision(10) << cfg.nsPerTick << ",\n"
        << "  \"sq_prewarm_event_ms\": " << std::setprecision(4) << prewarmEventMs << ",\n"
        << "  \"sq_prewarm_cycle_ms\": " << std::setprecision(4) << prewarmCycleMs << ",\n"
        << "  \"all_rounds_verified\": " << (allVerified ? "true" : "false") << ",\n"
        << "  \"summary\": {\n"
        << "    \"mpps\": ";
    WriteJsonStats(out, mppsSt, 6);
    out << ",\n    \"gbps\": ";
    WriteJsonStats(out, gbpsSt, 6);
    out << ",\n    \"steady_wall_us\": ";
    WriteJsonStats(out, wallSt, 4);
    out << ",\n    \"issue_wall_us\": ";
    WriteJsonStats(out, issueSt, 4);
    out << ",\n    \"main_event_ms\": ";
    WriteJsonStats(out, evtSt, 4);
    out << ",\n    \"warmup_total_ms\": ";
    WriteJsonStats(out, warmSt, 4);
    out << "\n  },\n";
    if (enableTrace) {
        out << std::fixed << std::setprecision(4)
            << "  \"trace_stats\": {\n"
            << "    \"boundary\": {\"count\": " << lastBoundaryCount
            << ", \"p50_us\": " << aggBoundDist.p50Us
            << ", \"p99_us\": " << aggBoundDist.p99Us
            << ", \"max_us\": " << aggBoundDist.maxUs << "},\n"
            << "    \"non_boundary\": {\"count\": " << lastNonBoundaryCount
            << ", \"p50_us\": " << aggNonBoundDist.p50Us
            << ", \"p99_us\": " << aggNonBoundDist.p99Us
            << ", \"max_us\": " << aggNonBoundDist.maxUs << "}\n"
            << "  },\n";
    }
    out << "  \"per_round\": " << roundsJson.str() << "\n}\n";

    if (!cfg.jsonOut.empty()) {
        std::ofstream ofs(cfg.jsonOut);
        ofs << out.str();
        if (!ofs) {
            throw std::runtime_error("Failed to write JSON output: " + cfg.jsonOut);
        }
    }

    std::cout << std::fixed << std::setprecision(4)
              << "CASE_OK " << cfg.caseId
              << " mpps_mean=" << mppsSt.mean << " mpps_med=" << mppsSt.median
              << " gbps_mean=" << gbpsSt.mean << " gbps_med=" << gbpsSt.median
              << " wall_us_med=" << wallSt.median << " issue_us_med=" << issueSt.median
              << " prewarm_ms=" << prewarmEventMs << "\n";

    CheckRt(rtDevBinaryUnRegister(benchHandle), "unregister bench");
    CheckRt(rtDevBinaryUnRegister(warmHandle), "unregister warm");
    CheckAcl(aclrtFree(traceDev), "free trace");
    CheckAcl(aclrtFree(statsDev), "free stats");
    CheckAcl(aclrtFree(scratchDev), "free scratch");
    CheckAcl(aclrtFree(reqsBDev), "free reqsB");
    CheckAcl(aclrtFree(reqsADev), "free reqsA");
    CheckAcl(aclrtFree(dstDev), "free dst");
    CheckAcl(aclrtFree(srcBDev), "free srcB");
    CheckAcl(aclrtFree(srcADev), "free srcA");
    CheckAcl(aclrtFree(warmStatsDev), "free warmStats");
    CheckAcl(aclrtFree(commDev), "free comm");
    if (!backend.Shutdown()) {
        throw std::runtime_error("TileXRA5SDMABackend::Shutdown failed");
    }
    CheckAcl(aclrtDestroyEvent(evStart), "destroy evStart");
    CheckAcl(aclrtDestroyEvent(evEnd), "destroy evEnd");
    CheckAcl(aclrtDestroyStream(stream), "destroy stream");
    CheckAcl(aclrtDestroyContext(ctx), "destroy ctx");
    CheckAcl(aclrtResetDevice(cfg.device), "reset device");
    CheckAcl(aclFinalize(), "aclFinalize");
    return 0;
}

Config ParseArgs(int argc, char** argv)
{
    Config cfg;
    for (int i = 1; i < argc; ++i) {
        std::string k = argv[i];
        auto next = [&]() -> std::string {
            if (i + 1 >= argc) {
                throw std::runtime_error("Missing value for " + k);
            }
            return argv[++i];
        };
        if (k == "--calibrate-clock") {
            cfg.calibrateClock = true;
        } else if (k == "--device") {
            cfg.device = std::stoi(next());
        } else if (k == "--warm-bin") {
            cfg.warmBin = next();
        } else if (k == "--bench-bin") {
            cfg.benchBin = next();
        } else if (k == "--case-id") {
            cfg.caseId = next();
        } else if (k == "--mode") {
            cfg.mode = std::stoull(next());
        } else if (k == "--channels") {
            cfg.channels = std::stoull(next());
        } else if (k == "--aivs") {
            cfg.aivs = std::stoull(next());
        } else if (k == "--per-channel") {
            cfg.perChannel = std::stoull(next());
        } else if (k == "--payload") {
            cfg.payload = std::stoull(next());
        } else if (k == "--stride") {
            cfg.stride = std::stoull(next());
        } else if (k == "--batch-sqes") {
            cfg.batchSqes = std::stoull(next());
        } else if (k == "--window") {
            cfg.window = std::stoull(next());
        } else if (k == "--prewarm") {
            cfg.prewarm = std::stoull(next());
        } else if (k == "--warmups") {
            cfg.warmups = std::stoull(next());
        } else if (k == "--rounds") {
            cfg.rounds = std::stoull(next());
        } else if (k == "--trace") {
            cfg.trace = std::stoull(next());
        } else if (k == "--ns-per-tick") {
            cfg.nsPerTick = std::stod(next());
        } else if (k == "--json-out") {
            cfg.jsonOut = next();
        } else {
            throw std::runtime_error("Unknown argument: " + k);
        }
    }
    return cfg;
}

} // namespace

int main(int argc, char** argv)
{
    try {
        Config cfg = ParseArgs(argc, argv);
        if (cfg.calibrateClock) {
            return RunClockCalibration(cfg);
        }
        return RunBenchmarkCase(cfg);
    } catch (const std::exception& exc) {
        std::cerr << "ERROR: " << exc.what() << std::endl;
        return 1;
    }
}
