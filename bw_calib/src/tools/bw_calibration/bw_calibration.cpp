/*
 * Copyright (c) 2026 TileXR Project.
 *
 * 功能：离线带宽标定 Host 主程序，扫描 AIC/AIV、读/写、HBM/L2/P2P、并发形态、搬运模式与对齐切片，
 *       采集每个档位的带宽分布（median/P5/P95）、并发总吞吐及策略 2 与策略 3 端到端算子耗时对照，
 *       并导出 CSV 与可直接接入 CoreBwPlan::SelectConfigWithCalibrationGB 的 C++14 标定表头文件。
 * 调用关系：通过 ACL Binary API（aclrtBinaryLoadFromFile / aclrtLaunchKernelWithHostArgs）加载并执行
 *           bw_calibration_kernel.o，不依赖 Host 侧 kernel 启动语法；依赖 tilexr/comm/device/bw_limiter.h。
 * 资源与生命周期：程序持有 ACL device/stream、GM/P2P 缓冲区与二进制句柄，退出前统一释放。
 */

#include <acl/acl.h>
#include <tilexr/comm/device/bw_limiter.h>

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <iomanip>
#include <sstream>
#include <string>
#include <vector>

#include "calib_abi.h"

namespace {

using namespace TileXR;
using namespace TileXRBwCalib;

void CheckAcl(aclError err, const char* expr, int line)
{
    if (err != ACL_SUCCESS) {
        std::fprintf(stderr, "[bw_calib] ACL error %d at %s:%d\n",
                     static_cast<int>(err), expr, line);
        std::exit(1);
    }
}

#define CHECK_ACL(expr) CheckAcl((expr), #expr, __LINE__)

const char* SubjectName(BwSubject s)
{
    return (s == BwSubject::AIC) ? "AIC" : "AIV";
}

const char* ChannelName(BwChannel c)
{
    return (c == BwChannel::READ) ? "READ" : "WRITE";
}

const char* MediumName(BwMedium m)
{
    if (m == BwMedium::HBM) {
        return "HBM";
    }
    if (m == BwMedium::L2) {
        return "L2";
    }
    return "P2P";
}

const char* ConcurrencyName(BwConcurrency c)
{
    switch (c) {
        case BwConcurrency::SINGLE_CORE: return "SINGLE_CORE";
        case BwConcurrency::ONE_C_ONE_V: return "ONE_C_ONE_V";
        case BwConcurrency::ONE_C_TWO_V: return "ONE_C_TWO_V";
        default: return "FULL_CHIP";
    }
}

const char* PatternName(BwAccessPattern p)
{
    switch (p) {
        case BwAccessPattern::CONTIGUOUS: return "CONTIGUOUS";
        case BwAccessPattern::STRIDED: return "STRIDED";
        default: return "ND2NZ";
    }
}

double Percentile(std::vector<double> values, double pct)
{
    if (values.empty()) {
        return 0.0;
    }
    std::sort(values.begin(), values.end());
    if (values.size() == 1U) {
        return values[0];
    }
    const double pos = (pct / 100.0) * static_cast<double>(values.size() - 1U);
    const size_t lo = static_cast<size_t>(std::floor(pos));
    const size_t hi = static_cast<size_t>(std::ceil(pos));
    const double frac = pos - static_cast<double>(lo);
    return values[lo] * (1.0 - frac) + values[hi] * frac;
}

struct CliOptions {
    std::string kernelPath = "bw_calibration_kernel.o";
    std::string outCsv;
    std::string outHeader;
    int32_t deviceId = 0;
    int32_t peerDeviceId = 1;
    uint32_t aicCount = 32U;
    uint32_t warmup = 2U;
    uint32_t iters = 9U;
    uint64_t windowUs = 250ULL;
    uint64_t fixedBytes = 4ULL * 1024ULL * 1024ULL;
    bool quick = false;
    bool enableP2P = true;
    std::vector<uint32_t> slices;
};

void PrintUsage(const char* prog)
{
    std::printf(
        "用法: %s [选项]\n"
        "  --kernel <path>       MIX ELF 路径（默认 bw_calibration_kernel.o）\n"
        "  --device <id>         主测试设备编号（默认 0）\n"
        "  --peer-device <id>    P2P 对端设备编号（默认 1，设为 -1 跳过 P2P）\n"
        "  --aic-count <n>       全片物理 AIC 数量（默认 32）\n"
        "  --warmup <n>          每档预热次数（默认 2）\n"
        "  --iters <n>           每档统计采样次数（默认 9）\n"
        "  --window-us <us>      带宽分布采样窗长度（默认 250）\n"
        "  --fixed-bytes <B>     端到端耗时对照固定搬运量（默认 4194304）\n"
        "  --slices <csv>        扫描切片粒度列表（默认 512,1024,2048,4096,8192,16384,32768）\n"
        "  --quick               快速模式（精简组合与采样次数，用于冒烟验证）\n"
        "  --out-csv <path>      导出 CSV 标定结果\n"
        "  --out-header <path>   导出 C++14 BwGranularityEntry 标定表头文件\n",
        prog);
}

std::vector<uint32_t> ParseSliceList(const std::string& text)
{
    std::vector<uint32_t> out;
    std::stringstream ss(text);
    std::string item;
    while (std::getline(ss, item, ',')) {
        if (!item.empty()) {
            const unsigned long val = std::strtoul(item.c_str(), nullptr, 10);
            if (val > 0UL) {
                out.push_back(BwAlignUp512(static_cast<uint32_t>(val)));
            }
        }
    }
    return out;
}

CliOptions ParseArgs(int argc, char** argv)
{
    CliOptions opt;
    opt.slices = {512U, 1024U, 2048U, 4096U, 8192U, 16384U, 32768U};
    for (int i = 1; i < argc; ++i) {
        const std::string arg = argv[i];
        auto nextVal = [&](const char* name) -> std::string {
            if (i + 1 >= argc) {
                std::fprintf(stderr, "缺少参数值: %s\n", name);
                std::exit(2);
            }
            return std::string(argv[++i]);
        };
        if (arg == "--help" || arg == "-h") {
            PrintUsage(argv[0]);
            std::exit(0);
        } else if (arg == "--kernel") {
            opt.kernelPath = nextVal("--kernel");
        } else if (arg == "--device") {
            opt.deviceId = std::atoi(nextVal("--device").c_str());
        } else if (arg == "--peer-device") {
            opt.peerDeviceId = std::atoi(nextVal("--peer-device").c_str());
            if (opt.peerDeviceId < 0) {
                opt.enableP2P = false;
            }
        } else if (arg == "--aic-count") {
            opt.aicCount = static_cast<uint32_t>(std::strtoul(nextVal("--aic-count").c_str(), nullptr, 10));
            if (opt.aicCount == 0U || opt.aicCount > CALIB_MAX_AIC) {
                opt.aicCount = CALIB_MAX_AIC;
            }
        } else if (arg == "--warmup") {
            opt.warmup = static_cast<uint32_t>(std::strtoul(nextVal("--warmup").c_str(), nullptr, 10));
        } else if (arg == "--iters") {
            opt.iters = static_cast<uint32_t>(std::strtoul(nextVal("--iters").c_str(), nullptr, 10));
        } else if (arg == "--window-us") {
            opt.windowUs = std::strtoull(nextVal("--window-us").c_str(), nullptr, 10);
        } else if (arg == "--fixed-bytes") {
            opt.fixedBytes = std::strtoull(nextVal("--fixed-bytes").c_str(), nullptr, 10);
        } else if (arg == "--slices") {
            opt.slices = ParseSliceList(nextVal("--slices"));
        } else if (arg == "--quick") {
            opt.quick = true;
            opt.warmup = 1U;
            opt.iters = 5U;
            opt.slices = {512U, 1024U, 2048U, 4096U, 8192U, 16384U};
        } else if (arg == "--out-csv") {
            opt.outCsv = nextVal("--out-csv");
        } else if (arg == "--out-header") {
            opt.outHeader = nextVal("--out-header");
        } else {
            std::fprintf(stderr, "未知选项: %s\n", arg.c_str());
            PrintUsage(argv[0]);
            std::exit(2);
        }
    }
    return opt;
}

struct SampleStats {
    double subjectMedianGBps;
    double subjectP05GBps;
    double subjectP95GBps;
    double totalMedianGBps;
    double subjectLatencyUs;
};

struct CalibRuntime {
    aclrtStream stream = nullptr;
    aclrtBinHandle bin = nullptr;
    aclrtFuncHandle fn = nullptr;
    void* dAicBuf = nullptr;
    void* dAivBuf = nullptr;
    void* dPeerBuf = nullptr;
    void* dProf = nullptr;
    int32_t deviceId = 0;
    int32_t peerDeviceId = -1;
    bool peerEnabled = false;
};

void SetupMasks(
    const BwCalibrationScenario& sc,
    uint32_t aicCount,
    CalibKernelArgs& args,
    uint32_t& gridBlocks)
{
    args.aicCount = aicCount;
    args.aicMask = 0U;
    args.aivMask = 0ULL;
    args.aicActive = 0U;
    args.aivActive = 0U;

    if (sc.concurrency == BwConcurrency::SINGLE_CORE) {
        gridBlocks = 1U;
        if (sc.subject == BwSubject::AIC) {
            args.aicMask = 1U;
            args.aicActive = 1U;
            args.leaderIsAic = 1U;
            args.leaderId = 0U;
        } else {
            args.aivMask = 1ULL;
            args.aivActive = 1U;
            args.leaderIsAic = 0U;
            args.leaderId = 0U;
        }
    } else if (sc.concurrency == BwConcurrency::ONE_C_ONE_V) {
        gridBlocks = 1U;
        args.aicMask = 1U;
        args.aivMask = 1ULL;
        args.aicActive = 1U;
        args.aivActive = 1U;
        args.leaderIsAic = 1U;
        args.leaderId = 0U;
    } else if (sc.concurrency == BwConcurrency::ONE_C_TWO_V) {
        gridBlocks = 1U;
        args.aicMask = 1U;
        args.aivMask = 3ULL;
        args.aicActive = 1U;
        args.aivActive = 1U;
        args.leaderIsAic = 1U;
        args.leaderId = 0U;
    } else {
        // FULL_CHIP：全部物理 AIC + 全部物理 AIV
        gridBlocks = aicCount;
        args.aicMask = (aicCount >= 32U) ? 0xFFFFFFFFU : ((1U << aicCount) - 1U);
        const uint32_t aivCount = aicCount * 2U;
        args.aivMask = (aivCount >= 64U) ? 0xFFFFFFFFFFFFFFFFULL : ((1ULL << aivCount) - 1ULL);
        args.aicActive = 1U;
        args.aivActive = 1U;
        args.leaderIsAic = 1U;
        args.leaderId = 0U;
    }
}

SampleStats MeasureRun(
    CalibRuntime& rt,
    const BwCalibrationScenario& sc,
    uint32_t aicCount,
    uint32_t warmup,
    uint32_t iters,
    uint64_t targetNs,
    uint64_t fixedBytes,
    const BwLimiterConfig& subjectCfg)
{
    CalibKernelArgs args {};
    args.aicBufAddr = reinterpret_cast<uint64_t>(rt.dAicBuf);
    args.aivBufAddr = reinterpret_cast<uint64_t>(rt.dAivBuf);
    args.peerBufAddr = reinterpret_cast<uint64_t>(rt.dPeerBuf);
    args.profAddr = reinterpret_cast<uint64_t>(rt.dProf);
    args.targetNs = targetNs;
    args.fixedBytes = fixedBytes;
    const bool isFullChip = (sc.concurrency == BwConcurrency::FULL_CHIP);
    args.aicRingBytes = isFullChip ? CALIB_AIC_RING_BYTES : CALIB_SINGLE_CORE_RING_BYTES;
    args.aivRingBytes = isFullChip ? CALIB_AIV_RING_BYTES : CALIB_SINGLE_CORE_RING_BYTES;
    args.subject = static_cast<uint8_t>(sc.subject);
    args.channel = static_cast<uint8_t>(sc.channel);
    args.medium = static_cast<uint8_t>(sc.medium);
    args.pattern = static_cast<uint8_t>(sc.pattern);

    const BwLimiterConfig bypass = CoreBwPlan::MakeBypass();
    if (sc.subject == BwSubject::AIC) {
        args.aicCfg = subjectCfg;
        args.aivCfg = bypass;
    } else {
        args.aicCfg = bypass;
        args.aivCfg = subjectCfg;
    }

    uint32_t gridBlocks = 1U;
    SetupMasks(sc, aicCount, args, gridBlocks);

    CalibProfBlock hProf {};
    std::vector<double> subSamples;
    std::vector<double> totSamples;
    std::vector<double> latSamples;
    subSamples.reserve(iters);
    totSamples.reserve(iters);
    latSamples.reserve(iters);

    const bool flushL2 = (sc.medium != BwMedium::L2);

    for (uint32_t it = 0U; it < warmup + iters; ++it) {
        CHECK_ACL(aclrtSynchronizeStreamWithTimeout(rt.stream, 10000));
        if (flushL2) {
            (void)aclrtDeviceL2CacheFlush(nullptr);
        }
        CHECK_ACL(aclrtMemsetAsync(rt.dProf, sizeof(CalibProfBlock), 0, sizeof(CalibProfBlock), rt.stream));
        CHECK_ACL(aclrtLaunchKernelWithHostArgs(
            rt.fn, gridBlocks, rt.stream, nullptr, &args, sizeof(args), nullptr, 0U));
        CHECK_ACL(aclrtSynchronizeStreamWithTimeout(rt.stream, 10000));

        if (it >= warmup) {
            CHECK_ACL(aclrtMemcpy(
                &hProf, sizeof(hProf), rt.dProf, sizeof(hProf), ACL_MEMCPY_DEVICE_TO_HOST));

            double aicTotalGBps = 0.0;
            double aivTotalGBps = 0.0;
            double subCoreGBps = 0.0;
            double subCoreUs = 0.0;
            uint32_t subCoreCount = 0U;

            for (uint32_t c = 0U; c < CALIB_MAX_AIC; ++c) {
                const CalibCoreStat& st = hProf.aic[c];
                if (st.valid != 0U && st.magic == CALIB_STAT_MAGIC && st.tEnd > st.tBegin) {
                    const double dtNs = static_cast<double>(st.tEnd - st.tBegin);
                    const double gbps = static_cast<double>(st.bytes) / dtNs;
                    aicTotalGBps += gbps;
                    if (sc.subject == BwSubject::AIC) {
                        subCoreGBps += gbps;
                        if (dtNs * 1e-3 > subCoreUs) {
                            subCoreUs = dtNs * 1e-3;
                        }
                        ++subCoreCount;
                    }
                }
            }
            for (uint32_t v = 0U; v < CALIB_MAX_AIV; ++v) {
                const CalibCoreStat& st = hProf.aiv[v];
                if (st.valid != 0U && st.magic == CALIB_STAT_MAGIC && st.tEnd > st.tBegin) {
                    const double dtNs = static_cast<double>(st.tEnd - st.tBegin);
                    const double gbps = static_cast<double>(st.bytes) / dtNs;
                    aivTotalGBps += gbps;
                    if (sc.subject == BwSubject::AIV) {
                        subCoreGBps += gbps;
                        if (dtNs * 1e-3 > subCoreUs) {
                            subCoreUs = dtNs * 1e-3;
                        }
                        ++subCoreCount;
                    }
                }
            }

            // 单受测核平均带宽（FULL_CHIP/ONE_C_TWO_V 记单核有效速率，totalThroughputGBps 记聚合总吞吐）
            const double perCoreGBps = (subCoreCount > 0U)
                ? (subCoreGBps / static_cast<double>(subCoreCount))
                : 0.0;
            subSamples.push_back(perCoreGBps);
            totSamples.push_back(aicTotalGBps + aivTotalGBps);
            latSamples.push_back(subCoreUs);
        }
    }

    SampleStats out {};
    out.subjectMedianGBps = Percentile(subSamples, 50.0);
    out.subjectP05GBps = Percentile(subSamples, 5.0);
    out.subjectP95GBps = Percentile(subSamples, 95.0);
    out.totalMedianGBps = Percentile(totSamples, 50.0);
    out.subjectLatencyUs = Percentile(latSamples, 50.0);
    return out;
}

std::vector<BwCalibrationScenario> BuildScenarioMatrix(bool quick, bool hasP2P)
{
    std::vector<BwCalibrationScenario> list;
    auto add = [&](BwSubject s, BwChannel ch, BwMedium m, BwConcurrency conc, BwAccessPattern pat) {
        list.push_back(BwCalibrationScenario {s, ch, m, conc, pat});
    };

    if (quick) {
        // 冒烟全维度覆盖：每个维度取值至少出现一次
        add(BwSubject::AIV, BwChannel::READ, BwMedium::HBM, BwConcurrency::SINGLE_CORE, BwAccessPattern::CONTIGUOUS);
        add(BwSubject::AIV, BwChannel::READ, BwMedium::HBM, BwConcurrency::ONE_C_ONE_V, BwAccessPattern::CONTIGUOUS);
        add(BwSubject::AIV, BwChannel::READ, BwMedium::HBM, BwConcurrency::ONE_C_TWO_V, BwAccessPattern::STRIDED);
        add(BwSubject::AIV, BwChannel::READ, BwMedium::L2, BwConcurrency::ONE_C_ONE_V, BwAccessPattern::CONTIGUOUS);
        add(BwSubject::AIV, BwChannel::READ, BwMedium::HBM, BwConcurrency::FULL_CHIP, BwAccessPattern::CONTIGUOUS);
        add(BwSubject::AIV, BwChannel::WRITE, BwMedium::HBM, BwConcurrency::ONE_C_ONE_V, BwAccessPattern::CONTIGUOUS);
        if (hasP2P) {
            add(BwSubject::AIV, BwChannel::WRITE, BwMedium::P2P, BwConcurrency::SINGLE_CORE, BwAccessPattern::CONTIGUOUS);
        }
        add(BwSubject::AIC, BwChannel::READ, BwMedium::HBM, BwConcurrency::ONE_C_ONE_V, BwAccessPattern::CONTIGUOUS);
        add(BwSubject::AIC, BwChannel::READ, BwMedium::HBM, BwConcurrency::ONE_C_ONE_V, BwAccessPattern::ND2NZ);
        add(BwSubject::AIC, BwChannel::WRITE, BwMedium::HBM, BwConcurrency::ONE_C_ONE_V, BwAccessPattern::CONTIGUOUS);
        return list;
    }

    const BwConcurrency concs[4] = {
        BwConcurrency::SINGLE_CORE,
        BwConcurrency::ONE_C_ONE_V,
        BwConcurrency::ONE_C_TWO_V,
        BwConcurrency::FULL_CHIP,
    };

    // 1. AIV READ / WRITE x {HBM, L2} x {4 并发} x {CONTIGUOUS, STRIDED}
    const BwChannel chs[2] = {BwChannel::READ, BwChannel::WRITE};
    const BwMedium localMeds[2] = {BwMedium::HBM, BwMedium::L2};
    const BwAccessPattern aivPats[2] = {BwAccessPattern::CONTIGUOUS, BwAccessPattern::STRIDED};
    for (int ci = 0; ci < 2; ++ci) {
        for (int mi = 0; mi < 2; ++mi) {
            for (int ki = 0; ki < 4; ++ki) {
                for (int pi = 0; pi < 2; ++pi) {
                    add(BwSubject::AIV, chs[ci], localMeds[mi], concs[ki], aivPats[pi]);
                }
            }
        }
    }

    // 2. AIV WRITE x P2P x {SINGLE_CORE, ONE_C_ONE_V, FULL_CHIP} x CONTIGUOUS
    if (hasP2P) {
        add(BwSubject::AIV, BwChannel::WRITE, BwMedium::P2P, BwConcurrency::SINGLE_CORE, BwAccessPattern::CONTIGUOUS);
        add(BwSubject::AIV, BwChannel::WRITE, BwMedium::P2P, BwConcurrency::ONE_C_ONE_V, BwAccessPattern::CONTIGUOUS);
        add(BwSubject::AIV, BwChannel::WRITE, BwMedium::P2P, BwConcurrency::FULL_CHIP, BwAccessPattern::CONTIGUOUS);
    }

    // 3. AIC READ x {HBM, L2} x {4 并发} x {CONTIGUOUS, STRIDED, ND2NZ}
    const BwAccessPattern aicReadPats[3] = {
        BwAccessPattern::CONTIGUOUS, BwAccessPattern::STRIDED, BwAccessPattern::ND2NZ
    };
    for (int mi = 0; mi < 2; ++mi) {
        for (int ki = 0; ki < 4; ++ki) {
            for (int pi = 0; pi < 3; ++pi) {
                add(BwSubject::AIC, BwChannel::READ, localMeds[mi], concs[ki], aicReadPats[pi]);
            }
        }
    }

    // 4. AIC WRITE x {HBM, L2} x {SINGLE_CORE, ONE_C_ONE_V, ONE_C_TWO_V} x {CONTIGUOUS, STRIDED}
    for (int mi = 0; mi < 2; ++mi) {
        for (int ki = 0; ki < 3; ++ki) {
            for (int pi = 0; pi < 2; ++pi) {
                add(BwSubject::AIC, BwChannel::WRITE, localMeds[mi], concs[ki], aivPats[pi]);
            }
        }
    }
    return list;
}

void ExportCsv(const std::string& path, const std::vector<BwGranularityEntry>& table)
{
    std::ofstream ofs(path.c_str());
    if (!ofs) {
        std::fprintf(stderr, "[bw_calib] 无法写入 CSV 文件: %s\n", path.c_str());
        return;
    }
    ofs << "subject,channel,medium,concurrency,pattern,slice_bytes,"
        << "median_gbps,p05_gbps,p95_gbps,total_gbps,gran_us,paced_us\n";
    ofs << std::fixed << std::setprecision(2);
    for (size_t i = 0; i < table.size(); ++i) {
        const BwGranularityEntry& e = table[i];
        ofs << SubjectName(static_cast<BwSubject>(e.subject)) << ","
            << ChannelName(static_cast<BwChannel>(e.channel)) << ","
            << MediumName(static_cast<BwMedium>(e.medium)) << ","
            << ConcurrencyName(static_cast<BwConcurrency>(e.concurrency)) << ","
            << PatternName(static_cast<BwAccessPattern>(e.pattern)) << ","
            << e.sliceBytes << ","
            << e.medianGBps << ","
            << e.p05GBps << ","
            << e.p95GBps << ","
            << e.totalThroughputGBps << ","
            << e.kernelLatencyUs << ","
            << e.pacedKernelLatencyUs << "\n";
    }
    std::printf("[bw_calib] 已导出 CSV 标定表（%zu 条）: %s\n", table.size(), path.c_str());
}

void ExportHeader(const std::string& path, const std::vector<BwGranularityEntry>& table)
{
    std::ofstream ofs(path.c_str());
    if (!ofs) {
        std::fprintf(stderr, "[bw_calib] 无法写入头文件: %s\n", path.c_str());
        return;
    }
    ofs << "/*\n"
        << " * Copyright (c) 2026 TileXR Project.\n"
        << " *\n"
        << " * 功能：由 tilexr_bw_calibrate 离线采集生成的策略 2 实测分布标定表。\n"
        << " * 调用关系：直接传入 TileXR::CoreBwPlan::SelectConfigWithCalibrationGB 参与策略择优与回退。\n"
        << " * 资源与生命周期：只读编译期常量数组，无动态分配。\n"
        << " */\n\n"
        << "#ifndef TILEXR_BW_CALIBRATION_TABLE_GENERATED_H\n"
        << "#define TILEXR_BW_CALIBRATION_TABLE_GENERATED_H\n\n"
        << "#include <cstdint>\n"
        << "#include <tilexr/comm/device/bw_limiter.h>\n\n"
        << "namespace TileXR {\n\n"
        << "static const uint32_t BW_CALIB_TABLE_COUNT = " << table.size() << "U;\n\n"
        << "static const BwGranularityEntry BW_CALIB_TABLE["
        << (table.empty() ? 1U : table.size()) << "] = {\n";
    ofs << std::fixed << std::setprecision(2);
    for (size_t i = 0; i < table.size(); ++i) {
        const BwGranularityEntry& e = table[i];
        ofs << "    {" << e.sliceBytes << "U, "
            << e.medianGBps << "f, "
            << e.p05GBps << "f, "
            << e.p95GBps << "f, "
            << e.totalThroughputGBps << "f, "
            << e.kernelLatencyUs << "f, "
            << e.pacedKernelLatencyUs << "f, "
            << static_cast<uint32_t>(e.subject) << "U, "
            << static_cast<uint32_t>(e.channel) << "U, "
            << static_cast<uint32_t>(e.medium) << "U, "
            << static_cast<uint32_t>(e.concurrency) << "U, "
            << static_cast<uint32_t>(e.pattern) << "U, {0U, 0U, 0U}},\n";
    }
    ofs << "};\n\n"
        << "} // namespace TileXR\n\n"
        << "#endif // TILEXR_BW_CALIBRATION_TABLE_GENERATED_H\n";
    std::printf("[bw_calib] 已导出 C++14 标定表头文件（%zu 条）: %s\n", table.size(), path.c_str());
}

} // namespace

int main(int argc, char** argv)
{
    std::setvbuf(stdout, nullptr, _IONBF, 0);
    const CliOptions opt = ParseArgs(argc, argv);

    CHECK_ACL(aclInit(nullptr));
    uint32_t devCount = 0U;
    CHECK_ACL(aclrtGetDeviceCount(&devCount));

    CalibRuntime rt {};
    rt.deviceId = opt.deviceId;
    const size_t aicTotalBytes = static_cast<size_t>(CALIB_MAX_AIC) * CALIB_AIC_RING_BYTES;
    const size_t aivTotalBytes = static_cast<size_t>(CALIB_MAX_AIV) * CALIB_AIV_RING_BYTES;

    if (opt.enableP2P && devCount > 1U &&
        opt.peerDeviceId >= 0 &&
        opt.peerDeviceId != opt.deviceId &&
        static_cast<uint32_t>(opt.peerDeviceId) < devCount) {
        int32_t canAccess = 0;
        if (aclrtDeviceCanAccessPeer(&canAccess, opt.deviceId, opt.peerDeviceId) == ACL_SUCCESS &&
            canAccess != 0) {
            CHECK_ACL(aclrtSetDevice(opt.peerDeviceId));
            CHECK_ACL(aclrtMalloc(&rt.dPeerBuf, aivTotalBytes, ACL_MEM_MALLOC_HUGE_FIRST));
            CHECK_ACL(aclrtMemset(rt.dPeerBuf, aivTotalBytes, 0x00, aivTotalBytes));
            rt.peerDeviceId = opt.peerDeviceId;
            rt.peerEnabled = true;
        }
    }

    CHECK_ACL(aclrtSetDevice(rt.deviceId));
    if (rt.peerEnabled) {
        CHECK_ACL(aclrtDeviceEnablePeerAccess(rt.peerDeviceId, 0U));
    }

    CHECK_ACL(aclrtCreateStream(&rt.stream));
    CHECK_ACL(aclrtBinaryLoadFromFile(opt.kernelPath.c_str(), nullptr, &rt.bin));
    CHECK_ACL(aclrtBinaryGetFunction(rt.bin, "tilexr_bw_calib_kernel", &rt.fn));

    CHECK_ACL(aclrtMalloc(&rt.dAicBuf, aicTotalBytes, ACL_MEM_MALLOC_HUGE_FIRST));
    CHECK_ACL(aclrtMalloc(&rt.dAivBuf, aivTotalBytes, ACL_MEM_MALLOC_HUGE_FIRST));
    CHECK_ACL(aclrtMalloc(&rt.dProf, sizeof(CalibProfBlock), ACL_MEM_MALLOC_HUGE_FIRST));
    CHECK_ACL(aclrtMemset(rt.dAicBuf, aicTotalBytes, 0x11, aicTotalBytes));
    CHECK_ACL(aclrtMemset(rt.dAivBuf, aivTotalBytes, 0x22, aivTotalBytes));

    const std::vector<BwCalibrationScenario> scenarios =
        BuildScenarioMatrix(opt.quick, rt.peerEnabled);

    std::printf("TileXR 离线带宽标定工具 | dev=%d peer=%d(enabled=%d) aic=%u scenarios=%zu slices=%zu iters=%u\n",
                rt.deviceId, rt.peerDeviceId, int(rt.peerEnabled), opt.aicCount,
                scenarios.size(), opt.slices.size(), opt.iters);
    std::printf("%-4s %-5s %-3s %-11s %-10s %6s | %7s %7s %7s | %8s | %8s %8s | %s\n",
                "Subj", "Dir", "Med", "Concurrency", "Pattern", "Slice",
                "MedGB/s", "P05GB/s", "P95GB/s", "TotGB/s", "GranUs", "PacedUs", "Winner");
    std::printf("----------------------------------------------------------------------------------------------------------------\n");

    std::vector<BwGranularityEntry> entries;
    entries.reserve(scenarios.size() * opt.slices.size());
    const uint64_t targetNs = opt.windowUs * 1000ULL;
    const BwPacingConstraints pacedConstraints = BwPacingConstraints::Default();
    const BwHardwareProfile profile = BwHardwareProfile::Ascend950DT();

    for (size_t si = 0; si < scenarios.size(); ++si) {
        const BwCalibrationScenario& sc = scenarios[si];
        const bool isAic = (sc.subject == BwSubject::AIC);
        for (size_t li = 0; li < opt.slices.size(); ++li) {
            const uint32_t slice = opt.slices[li];
            BwLimiterConfig granCfg {};
            granCfg.ticksPerByteQ16 = 0U;
            granCfg.sliceBytes = slice;
            granCfg.maxBurstTicks = 0U;
            granCfg.mode = static_cast<uint8_t>(BwControlMode::GRANULARITY_ONLY);

            // 1. 固定时间窗采集该拆包档位的实测带宽分布（median / P05 / P95 / totalThroughput）
            const SampleStats dist = MeasureRun(
                rt, sc, opt.aicCount, opt.warmup, opt.iters, targetNs, 0ULL, granCfg);

            // 2. 固定搬运量采集策略 2 端到端算子耗时
            const SampleStats granLat = MeasureRun(
                rt, sc, opt.aicCount, opt.warmup, opt.iters, 0ULL, opt.fixedBytes, granCfg);

            // 3. 以该档位实测中位带宽为目标，采集同场景策略 3（HYBRID_PACED）端到端对照耗时
            double pacedUs = 0.0;
            if (dist.subjectMedianGBps > 0.5) {
                const BwLimiterConfig pacedCfg = CoreBwPlan::MakeSingleCoreConfigGB(
                    static_cast<float>(dist.subjectMedianGBps),
                    isAic,
                    BwControlMode::HYBRID_PACED,
                    0U,
                    pacedConstraints,
                    profile);
                const SampleStats pacedLat = MeasureRun(
                    rt, sc, opt.aicCount, opt.warmup, opt.iters, 0ULL, opt.fixedBytes, pacedCfg);
                pacedUs = pacedLat.subjectLatencyUs;
            }

            BwGranularityEntry e {};
            e.sliceBytes = slice;
            e.medianGBps = static_cast<float>(dist.subjectMedianGBps);
            e.p05GBps = static_cast<float>(dist.subjectP05GBps);
            e.p95GBps = static_cast<float>(dist.subjectP95GBps);
            e.totalThroughputGBps = static_cast<float>(dist.totalMedianGBps);
            e.kernelLatencyUs = static_cast<float>(granLat.subjectLatencyUs);
            e.pacedKernelLatencyUs = static_cast<float>(pacedUs);
            e.subject = static_cast<uint8_t>(sc.subject);
            e.channel = static_cast<uint8_t>(sc.channel);
            e.medium = static_cast<uint8_t>(sc.medium);
            e.concurrency = static_cast<uint8_t>(sc.concurrency);
            e.pattern = static_cast<uint8_t>(sc.pattern);
            entries.push_back(e);

            const char* winner =
                (e.pacedKernelLatencyUs > 0.0f && e.kernelLatencyUs < e.pacedKernelLatencyUs)
                ? "GRAN"
                : "PACED";
            std::printf("%-4s %-5s %-3s %-11s %-10s %6u | %7.2f %7.2f %7.2f | %8.2f | %8.2f %8.2f | %s\n",
                        SubjectName(sc.subject), ChannelName(sc.channel), MediumName(sc.medium),
                        ConcurrencyName(sc.concurrency), PatternName(sc.pattern), slice,
                        e.medianGBps, e.p05GBps, e.p95GBps, e.totalThroughputGBps,
                        e.kernelLatencyUs, e.pacedKernelLatencyUs, winner);
        }
    }

    if (!opt.outCsv.empty()) {
        ExportCsv(opt.outCsv, entries);
    }
    if (!opt.outHeader.empty()) {
        ExportHeader(opt.outHeader, entries);
    }

    // 4. 使用刚采集的实测标定表，验证第三层 SelectConfigWithCalibrationGB 的命中与自动回退
    std::printf("\n[第三层自动决策自检（基于本次真机标定表）]\n");
    const BwCalibrationScenario checkHbm {
        BwSubject::AIV, BwChannel::READ, BwMedium::HBM,
        BwConcurrency::ONE_C_ONE_V, BwAccessPattern::CONTIGUOUS
    };
    const BwCalibrationScenario checkL2 {
        BwSubject::AIV, BwChannel::READ, BwMedium::L2,
        BwConcurrency::ONE_C_ONE_V, BwAccessPattern::CONTIGUOUS
    };
    const float testTargets[3] = {21.0f, 40.0f, 50.0f};
    const float testTols[2] = {0.05f, 0.01f};
    for (int ti = 0; ti < 3; ++ti) {
        for (int ei = 0; ei < 2; ++ei) {
            const BwLimiterConfig cfg = CoreBwPlan::SelectConfigWithCalibrationGB(
                testTargets[ti], testTols[ei], checkHbm,
                entries.data(), static_cast<uint32_t>(entries.size()),
                pacedConstraints, profile);
            const char* modeName =
                (cfg.mode == static_cast<uint8_t>(BwControlMode::GRANULARITY_ONLY))
                ? "GRANULARITY_ONLY"
                : "HYBRID_PACED(fallback)";
            std::printf("  AIV READ HBM 1C1V target=%5.1f GB/s tol=+/-%2.0f%% -> %-22s slice=%u B\n",
                        testTargets[ti], testTols[ei] * 100.0f, modeName, cfg.sliceBytes);
        }
    }
    const BwLimiterConfig cfgL2 = CoreBwPlan::SelectConfigWithCalibrationGB(
        40.0f, 0.05f, checkL2,
        entries.data(), static_cast<uint32_t>(entries.size()),
        pacedConstraints, profile);
    std::printf("  AIV READ L2  1C1V target= 40.0 GB/s tol=+/- 5%% -> %-22s slice=%u B\n",
                (cfgL2.mode == static_cast<uint8_t>(BwControlMode::GRANULARITY_ONLY))
                ? "GRANULARITY_ONLY"
                : "HYBRID_PACED(fallback)",
                cfgL2.sliceBytes);

    aclrtFree(rt.dProf);
    aclrtFree(rt.dAivBuf);
    aclrtFree(rt.dAicBuf);
    aclrtBinaryUnLoad(rt.bin);
    aclrtDestroyStream(rt.stream);
    if (rt.peerEnabled && rt.dPeerBuf != nullptr) {
        aclrtSetDevice(rt.peerDeviceId);
        aclrtFree(rt.dPeerBuf);
    }
    aclrtResetDevice(rt.deviceId);
    aclFinalize();
    return 0;
}
