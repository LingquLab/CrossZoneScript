/*
 * Copyright (c) 2026 TileXR Project.
 * 独立 issue32 Host：保持两个交付目录各自契约，先验收 rr32_warm，再测纯下发。
 * 所有失败立即停止且不释放或复用设备可见存储。计数器校准独立于性能矩阵。
 */
#include <acl/acl.h>
#include <runtime/rt.h>
#include "sdma/tilexr_sdma_a5_backend.h"
#include <tilexr/comm/sdma/device/batch.h>
#include "rr32/validate.h"
#include "issue32_ablation/check.h"
#include <array>
#include <cmath>
#include <chrono>
#include <cstddef>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <iterator>
#include <sstream>
#include <string>
#include <vector>

namespace {
using Warm = std::array<rr32::Sample, 32>;
using Results = std::array<issue32::Result, 32>;
[[noreturn]] void Fail(const char* name, int rc = 1) {
    std::cerr << "FAILED " << name << '=' << rc << "; STOP_NO_REUSE_NO_FREE; process teardown only" << std::endl;
    std::_Exit(20);
}
void Check(int rc, const char* name) { if (rc) Fail(name, rc); }
void Need(bool ok, const char* name) { if (!ok) Fail(name); }
void Save(const std::string& path, const void* ptr, size_t n) {
    std::ofstream f(path, std::ios::binary);
    f.write(static_cast<const char*>(ptr), n); f.close(); Need(f.good(), "saveEvidence");
}
void Out(void* host, size_t n, const void* dev, const char* name) {
    Check(aclrtMemcpy(host, n, dev, n, ACL_MEMCPY_DEVICE_TO_HOST), name);
}
void In(void* dev, size_t n, const void* host, const char* name) {
    Check(aclrtMemcpy(dev, n, host, n, ACL_MEMCPY_HOST_TO_DEVICE), name);
}
void Allocate(void** ptr, size_t n, const char* name) {
    Check(aclrtMalloc(ptr, n, ACL_MEM_MALLOC_HUGE_FIRST), name);
    Need(reinterpret_cast<uintptr_t>(*ptr) % 64U == 0, "alignment");
}
std::vector<char> ReadBinary(const char* path) {
    std::ifstream f(path, std::ios::binary);
    std::vector<char> b((std::istreambuf_iterator<char>(f)), {});
    Need(!b.empty(), "readBinary"); return b;
}
void Register(std::vector<char>& b, void** handle) {
    rtDevBinary_t bin{}; bin.magic = RT_DEV_BINARY_MAGIC_ELF_AIVEC;
    bin.data = b.data(); bin.length = b.size();
    Check(rtDevBinaryRegister(&bin, handle), "registerBinary");
}
bool Inactive(const void* ptr, size_t active, size_t total) {
    const auto* b = static_cast<const uint8_t*>(ptr);
    for (size_t i = active; i < total; ++i) if (b[i] != 0xffU) return false;
    return true;
}
uint8_t Pattern(size_t offset) {
    const uint64_t slot = offset / issue32::stride;
    return static_cast<uint8_t>((slot >> ((offset & 7U) * 8U)) ^ (offset * 37U) ^ 0x5aU);
}
void SaveWarm(const std::string& prefix, const Warm& a) {
    Save(prefix + ".warm.raw", a.data(), sizeof(a));
    std::ofstream f(prefix + ".warm.json");
    const auto& s = a[0];
    f << "{\"start\":" << s.start << ",\"end\":" << s.end << ",\"status\":" << s.status
      << ",\"begin\":" << s.begin << ",\"count\":" << s.count << ",\"worker\":" << s.worker << "}\n";
    Need(f.good(), "saveWarmJson");
}
int Calibrate(const char* binaryPath, uint64_t target, const std::string& prefix) {
    Need(target >= 100000 && target <= 256000000, "calibrationTarget");
    Check(aclInit(nullptr), "aclInit"); Check(aclrtSetDevice(1), "setDevice1");
    auto binary = ReadBinary(binaryPath); void* handle = nullptr; Register(binary, &handle);
    static int signature;
    Check(rtFunctionRegister(handle, &signature, "issue32_clock", "issue32_clock", 0), "registerClock");
    void* output = nullptr; Allocate(&output, 64, "clockOutput");
    Check(aclrtMemset(output, 64, 0xff, 64), "clockSentinel");
    aclrtStream stream = nullptr; Check(aclrtCreateStream(&stream), "clockStream");
    aclrtEvent start{}, end{}; Check(aclrtCreateEvent(&start), "clockStartEvent"); Check(aclrtCreateEvent(&end), "clockEndEvent");
    struct Args { void* output; uint64_t ticks; } a{output, target};
    rtArgsEx_t x{}; x.args = &a; x.argsSize = sizeof(a); rtTaskCfgInfo_t cfg{}; cfg.schemMode = 1;
    Check(aclrtRecordEvent(start, stream), "clockStart");
    Check(rtKernelLaunchWithFlagV2(&signature, 1, &x, nullptr, reinterpret_cast<rtStream_t>(stream), 0, &cfg), "launchClock");
    Check(aclrtRecordEvent(end, stream), "clockEnd"); Check(aclrtSynchronizeStream(stream), "clockSync");
    std::array<uint64_t, 8> raw{}; Out(raw.data(), sizeof(raw), output, "clockReadback");
    Save(prefix + ".clock.raw", raw.data(), sizeof(raw));
    Need(raw[0] && raw[1] > raw[0] && raw[1] - raw[0] >= target && raw[2] == target && raw[3] == 0, "clockValues");
    Need(Inactive(raw.data(), 32, 64), "clockGuard");
    float ms = 0; Check(aclrtEventElapsedTime(&ms, start, end), "clockElapsed"); Need(ms > 0, "clockPositiveEvent");
    std::ostringstream s; s << std::setprecision(15)
        << "{\"correct\":true,\"device\":1,\"target_ticks\":" << target << ",\"start\":" << raw[0]
        << ",\"end\":" << raw[1] << ",\"raw_ticks\":" << raw[1] - raw[0] << ",\"event_ms\":" << ms << "}\n";
    Check(rtDevBinaryUnRegister(handle), "clockUnregister"); Check(aclrtDestroyEvent(start), "clockDestroyStart");
    Check(aclrtDestroyEvent(end), "clockDestroyEnd"); Check(aclrtDestroyStream(stream), "clockDestroyStream");
    Check(aclrtFree(output), "clockFree"); Check(aclFinalize(), "clockFinalize");
    const auto text = s.str(); Save(prefix + ".result.json", text.data(), text.size()); std::cout << text; return 0;
}
}

int main(int argc, char** argv) {
    if (argc == 5 && std::string(argv[1]) == "--calibrate")
        return Calibrate(argv[2], std::stoull(argv[3]), argv[4]);
    if (argc != 10) return 2;
    const issue32::Config c{uint32_t(std::stoul(argv[3])), uint32_t(std::stoul(argv[4])),
        uint32_t(std::stoul(argv[5])), uint32_t(std::stoul(argv[6])), uint32_t(std::stoul(argv[7]))};
    const uint32_t mode = uint32_t(std::stoul(argv[8]));
    if (!issue32::Allowed(c, mode)) return 3;
    const char* nsText = std::getenv("ISSUE32_NS_PER_TICK");
    Need(nsText != nullptr, "calibrationRequired");
    const double ns = std::strtod(nsText, nullptr); Need(std::isfinite(ns) && ns > 0, "validCalibration");
    const auto firstUseStart = std::chrono::steady_clock::now();
    const std::string prefix = argv[9]; auto warmBinary = ReadBinary(argv[1]); auto binary = ReadBinary(argv[2]);
    Check(aclInit(nullptr), "aclInit"); Check(aclrtSetDevice(1), "setDevice1");
    int64_t cores = 0; uint32_t limit = 0;
    Check(aclrtGetDeviceInfo(1, ACL_DEV_ATTR_VECTOR_CORE_NUM, &cores), "vectorCoreQuery");
    Check(aclrtGetDeviceResLimit(1, ACL_RT_DEV_RES_VECTOR_CORE, &limit), "vectorLimitQuery");
    Need(cores >= 32 && limit >= 32, "capacityForPrepare32");
    TileXR::TileXRA5SDMABackend backend; Need(backend.Init(1), "normalBackendInit");
    aclrtStream stream = nullptr; Check(aclrtCreateStream(&stream), "createStream");
    const size_t total = size_t(issue32::channels) * c.count, span = total * issue32::stride;
    const size_t n = span + issue32::stride, reqBytes = total * sizeof(TileXR::SDMABatchCopy);
    void *src = nullptr, *dst = nullptr, *scratch = nullptr, *requests = nullptr, *warmOutput = nullptr, *output = nullptr, *comm = nullptr;
    Allocate(&src, n, "srcAlloc"); Allocate(&dst, n, "dstAlloc"); Allocate(&scratch, issue32::arenaBytes, "arenaAlloc");
    Allocate(&requests, reqBytes, "requestsAlloc"); Allocate(&warmOutput, sizeof(Warm), "warmOutputAlloc");
    Allocate(&output, sizeof(Results), "outputAlloc");
    Check(aclrtMemset(dst, n, 0, n), "zeroDst");
    Check(aclrtMemset(scratch, issue32::arenaBytes, 0, issue32::arenaBytes), "zeroEntireArena");
    Check(aclrtMemset(warmOutput, sizeof(Warm), 0xff, sizeof(Warm)), "warmSentinel");
    Check(aclrtMemset(output, sizeof(Results), 0xff, sizeof(Results)), "resultSentinel");
    std::vector<uint8_t> input(n), returned(n); for (size_t i = 0; i < n; ++i) input[i] = Pattern(i);
    In(src, n, input.data(), "initializeSrc");
    std::vector<TileXR::SDMABatchCopy> list(total), readList(total);
    for (size_t i = 0; i < total; ++i)
        list[i] = {reinterpret_cast<uint64_t>(dst) + (total - 1 - i) * issue32::stride,
                   reinterpret_cast<uint64_t>(src) + i * issue32::stride, c.size, 0};
    In(requests, reqBytes, list.data(), "initializeRequests");
    TileXR::CommArgs ca{}; ca.extraFlag = TileXR::ExtraFlag::SDMA; ca.sdmaWorkspacePtr = backend.GetWorkspaceDev();
    Allocate(&comm, sizeof(ca), "commAlloc"); In(comm, sizeof(ca), &ca, "initializeComm");
    rr32::Workspace before{}, afterWarm{}, after{}; Out(&before, sizeof(before), backend.GetWorkspaceDev(), "workspaceBefore");
    Save(prefix + ".before.workspace.raw", &before, sizeof(before)); Need(rr32::CheckWarm(before, before), "freshQueues");
    void *warmHandle = nullptr, *handle = nullptr; Register(warmBinary, &warmHandle); Register(binary, &handle);
    static int warmSignature, prepSignature, mainSignature;
    Check(rtFunctionRegister(warmHandle, &warmSignature, "ablation_warm", "ablation_warm", 0), "registerWarm");
    Check(rtFunctionRegister(handle, &prepSignature, "ablation_prepare", "ablation_prepare", 0), "registerPrepare");
    Check(rtFunctionRegister(handle, &mainSignature, "ablation_main", "ablation_main", 0), "registerMain");
    std::array<aclrtEvent, 8> ev{}; for (auto& e : ev) Check(aclrtCreateEvent(&e), "createEvent");
    rtTaskCfgInfo_t cfg{}; cfg.schemMode = 1;
    struct WArgs { void* comm; void* output; uint32_t workers; } wa{comm, warmOutput, 1};
    struct PrepArgs { void* ws; void* arena; void* requests; uint32_t mode; uint32_t padding; }
        pa{backend.GetWorkspaceDev(), scratch, requests, mode, 0};
    struct Args { void* ws; void* scratch; void* requests; void* output; uint32_t workers, size, sqes, count, diag, mode; }
        a{backend.GetWorkspaceDev(), scratch, requests, output, c.workers, c.size, c.sqes, c.count, c.diag, mode};
    static_assert(sizeof(WArgs) == 24 && sizeof(Args) == 56, "registered ABI");
    static_assert(sizeof(PrepArgs) == 32 && offsetof(Args, mode) == 52, "prepare and mode ABI");
    rtArgsEx_t wx{}; wx.args = &wa; wx.argsSize = sizeof(wa);
    rtArgsEx_t ax{}; ax.args = &a; ax.argsSize = sizeof(a);
    rtArgsEx_t px{}; px.args = &pa; px.argsSize = sizeof(pa);
    Check(aclrtRecordEvent(ev[0], stream), "inclusiveStart"); Check(aclrtRecordEvent(ev[1], stream), "warmStart");
    Check(rtKernelLaunchWithFlagV2(&warmSignature, 1, &wx, nullptr, reinterpret_cast<rtStream_t>(stream), 0, &cfg), "launchWarm");
    Check(aclrtRecordEvent(ev[2], stream), "warmEnd"); Check(aclrtSynchronizeStream(stream), "warmSyncGate");
    Warm warm{}; Out(warm.data(), sizeof(warm), warmOutput, "warmReadback"); SaveWarm(prefix, warm);
    Out(&afterWarm, sizeof(afterWarm), backend.GetWorkspaceDev(), "workspaceAfterWarm");
    Save(prefix + ".afterwarm.workspace.raw", &afterWarm, sizeof(afterWarm));
    rr32::Span warmSpan{}; Need(rr32::CheckWarm(before, afterWarm), "rr32CheckWarmBeforeMain");
    Need(rr32::CheckSamples(warm.data(), 1, true, warmSpan), "rr32CheckWarmSamplesBeforeMain");
    Need(Inactive(warm.data(), sizeof(rr32::Sample), sizeof(warm)), "unusedWarmSamples");
    std::vector<uint8_t> frozen(issue32::arenaBytes), finalArena(issue32::arenaBytes);
    Out(frozen.data(), frozen.size(), scratch, "arenaAfterWarm");
    Need(std::all_of(frozen.begin(), frozen.end(), [](uint8_t x) { return x == 0; }), "entireArenaUnchangedByWarm");
    Out(readList.data(), reqBytes, requests, "requestsAfterWarm"); Need(!std::memcmp(list.data(), readList.data(), reqBytes), "warmRequestsUnchanged");
    const bool prepared = mode == issue32::A3 || mode == issue32::M2;
    if (prepared) {
        Check(aclrtRecordEvent(ev[6], stream), "prepareStart");
        Check(rtKernelLaunchWithFlagV2(&prepSignature, 32, &px, nullptr, reinterpret_cast<rtStream_t>(stream), 0, &cfg), "launchPrepare32");
        Check(aclrtRecordEvent(ev[7], stream), "prepareEnd");
        Check(aclrtSynchronizeStream(stream), "prepareSyncGate");
        rr32::Workspace afterPrep{}; Out(&afterPrep, sizeof(afterPrep), backend.GetWorkspaceDev(), "workspaceAfterPrepare");
        Save(prefix + ".afterprep.workspace.raw", &afterPrep, sizeof(afterPrep));
        Need(!std::memcmp(&before, &afterPrep, sizeof(before)), "prepareWorkspaceUnchanged");
        Out(readList.data(), reqBytes, requests, "requestsAfterPrepare");
        Need(!std::memcmp(list.data(), readList.data(), reqBytes), "prepareRequestsUnchanged");
        Out(frozen.data(), frozen.size(), scratch, "readFullPreparedArena");
        Need(issue32::CheckPrep(c, mode, before, frozen.data(), frozen.size(), reinterpret_cast<uint64_t>(scratch),
            list.data(), list.size(), reinterpret_cast<uint64_t>(requests)), "CheckPrepBeforeMain");
    }
    Save(prefix + ".frozen-arena.raw", frozen.data(), frozen.size());
    Check(aclrtRecordEvent(ev[3], stream), "mainStart");
    Check(rtKernelLaunchWithFlagV2(&mainSignature, c.workers, &ax, nullptr, reinterpret_cast<rtStream_t>(stream), 0, &cfg), "launchIssue");
    Check(aclrtRecordEvent(ev[4], stream), "mainEnd"); Check(aclrtRecordEvent(ev[5], stream), "inclusiveEnd");
    Check(aclrtSynchronizeStream(stream), "mainSync");
    Results rows{}; Out(rows.data(), sizeof(rows), output, "readAllResults");
    Save(prefix + ".all-results.raw", rows.data(), sizeof(rows));
    Out(&after, sizeof(after), backend.GetWorkspaceDev(), "workspaceAfterMain");
    Save(prefix + ".aftermain.workspace.raw", &after, sizeof(after));
    issue32::Summary summary{}; Need(issue32::Check(c, rows.data(), before, after, summary), "issue32Check");
    Need(Inactive(rows.data(), c.workers * sizeof(issue32::Result), sizeof(rows)), "unusedResultSlots");
    Out(returned.data(), n, dst, "readFullDst"); uint64_t mismatches = 0;
    for (size_t i = 0; i < n; ++i) {
        const size_t in = i % issue32::stride;
        const uint8_t expected = i < span && in < c.size ? input[(total - 1 - i / issue32::stride) * issue32::stride + in] : 0;
        mismatches += returned[i] != expected;
    }
    Need(!mismatches, "fullPayloadAndGuard");
    Out(returned.data(), n, src, "readFullSrc"); Need(!std::memcmp(input.data(), returned.data(), n), "sourceUnchanged");
    Out(readList.data(), reqBytes, requests, "readFinalRequests"); Need(!std::memcmp(list.data(), readList.data(), reqBytes), "requestsUnchanged");
    TileXR::CommArgs readCa{}; Out(&readCa, sizeof(readCa), comm, "readFinalComm"); Need(!std::memcmp(&ca, &readCa, sizeof(ca)), "commUnchanged");
    auto allowed = before;
    for (unsigned i = 0; i < 32; ++i) {
        auto& x = allowed.channels[i]; const auto& y = after.channels[i];
        x.head = y.head; x.tail = y.tail; x.taskId = y.taskId; x.generation = y.generation; x.outstanding = y.outstanding;
    }
    Need(!std::memcmp(&allowed, &after, sizeof(after)), "workspaceOtherFieldsUnchanged");
    Out(finalArena.data(), finalArena.size(), scratch, "readFinalArena");
    Need(!std::memcmp(frozen.data() + issue32::scratchBytes, finalArena.data() + issue32::scratchBytes,
        issue32::arenaBytes - issue32::scratchBytes), "ticketsAndImageFrozenAfterMain");
    Save(prefix + ".final-arena.raw", finalArena.data(), finalArena.size());
    float warmMs = 0, prepMs = 0, mainMs = 0, inclusiveMs = 0;
    Check(aclrtEventElapsedTime(&warmMs, ev[1], ev[2]), "warmElapsed");
    Check(aclrtEventElapsedTime(&mainMs, ev[3], ev[4]), "mainElapsed");
    Check(aclrtEventElapsedTime(&inclusiveMs, ev[0], ev[5]), "inclusiveElapsed");
    if (prepared) Check(aclrtEventElapsedTime(&prepMs, ev[6], ev[7]), "prepareElapsed");
    std::ofstream q(prefix + ".queues.json"); q << '[';
    for (unsigned i = 0; i < 32; ++i) {
        if (i) q << ','; const auto& x = before.channels[i]; const auto& y = after.channels[i];
        q << "{\"channel\":" << i << ",\"depth\":" << x.depth << ",\"initial_tail\":" << x.tail
          << ",\"final_tail\":" << y.tail << ",\"final_head\":" << y.head << ",\"outstanding\":" << y.outstanding
          << ",\"initial_generation\":" << x.generation << ",\"final_generation\":" << y.generation
          << ",\"initial_task_id\":" << x.taskId << ",\"final_task_id\":" << y.taskId << '}';
    }
    q << "]\n"; q.close(); Need(q.good(), "saveQueues");
    std::ostringstream s; s << std::setprecision(15)
      << "{\"correct\":true,\"workers\":" << c.workers << ",\"size\":" << c.size << ",\"sqes\":" << c.sqes
      << ",\"count\":" << c.count << ",\"diag\":" << c.diag << ",\"mode\":" << mode << ",\"total_requests\":" << total
      << ",\"calibrated_ns_per_tick\":" << ns << ",\"first_wave_ticks\":" << summary.firstWave << ",\"e2e_ticks\":" << summary.e2e
      << ",\"issue_sum_ticks\":" << summary.issue << ",\"wait_sum_ticks\":" << summary.wait
      << ",\"marker_sum_ticks\":" << summary.control << ",\"submit_sum_ticks\":" << summary.submitTotal
      << ",\"posts\":" << summary.posts << ",\"data\":" << summary.data << ",\"measured_sqes\":" << summary.sqes
      << ",\"first_wave_us\":" << summary.firstWave * ns / 1000 << ",\"e2e_us\":" << summary.e2e * ns / 1000
      << ",\"prewarm_ticks\":" << warmSpan.last - warmSpan.first << ",\"prewarm_ms\":" << (warmSpan.last - warmSpan.first) * ns / 1e6
      << ",\"warm_event_ms\":" << warmMs << ",\"prepare_event_ms\":" << prepMs << ",\"prepared\":" << (prepared ? "true" : "false")
      << ",\"arena_bytes\":" << issue32::arenaBytes << ",\"frozen_suffix_unchanged\":true,\"prepare_gate_passed_before_main\":true"
      << ",\"main_event_ms\":" << mainMs << ",\"inclusive_event_ms\":" << inclusiveMs
      << ",\"all_checks_passed\":true,\"mismatches\":0,\"first_packet_retained\":true,\"physical_core_ids_not_sampled\":true";
    Check(rtDevBinaryUnRegister(handle), "unregisterIssue"); Check(rtDevBinaryUnRegister(warmHandle), "unregisterWarm");
    for (auto e : ev) Check(aclrtDestroyEvent(e), "destroyEvent"); Check(aclrtDestroyStream(stream), "destroyStream");
    Need(backend.Shutdown(), "backendShutdown");
    for (auto ptr : {comm, output, warmOutput, requests, scratch, dst, src}) Check(aclrtFree(ptr), "freeSuccessfulStorage");
    Check(aclFinalize(), "aclFinalize");
    const double firstUseMs = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - firstUseStart).count();
    s << ",\"cleanup_passed\":true,\"first_use_wall_ms_including_validation_cleanup\":" << firstUseMs << "}\n";
    const auto text = s.str(); Save(prefix + ".result.json", text.data(), text.size());
    Save(prefix + ".bin", rows.data(), c.workers * sizeof(issue32::Result));
    std::cout << text; return 0;
}
