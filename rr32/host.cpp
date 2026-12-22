/*
 * Copyright (c) 2026 TileXR Project.
 * 独立 rr32 探针：复用已验证的注册式纯 AIV 启动流程；每进程创建新队列。
 * 预热同步与验收完成后才提交主核；失败不释放或复用设备可见存储，仅进程退出。
 */
#include <acl/acl.h>
#include <runtime/rt.h>
#include "sdma/tilexr_sdma_a5_backend.h"
#include <tilexr/comm/sdma/device/batch.h>
#include "validate.h"
#include <array>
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
constexpr double tickNs = 1.0000046540161962;
constexpr size_t sampleBytes = rr32::channels * sizeof(rr32::Sample);
using Samples = std::array<rr32::Sample, rr32::channels>;
[[noreturn]] void Fail(const char* what, int code = 1)
{
    std::cerr << "FAILED " << what << '=' << code
              << "; STOP_NO_REUSE_NO_FREE; process teardown only" << std::endl;
    std::_Exit(20);
}
void Check(int rc, const char* what) { if (rc) Fail(what, rc); }
void Require(bool ok, const char* what) { if (!ok) Fail(what); }
void Save(const std::string& path, const void* data, size_t n)
{
    std::ofstream f(path, std::ios::binary);
    f.write(static_cast<const char*>(data), n);
    Require(f.good(), "saveEvidence");
}
void CopyOut(void* host, size_t n, const void* device, const char* what)
{ Check(aclrtMemcpy(host, n, device, n, ACL_MEMCPY_DEVICE_TO_HOST), what); }
void CopyIn(void* device, size_t n, const void* host, const char* what)
{ Check(aclrtMemcpy(device, n, host, n, ACL_MEMCPY_HOST_TO_DEVICE), what); }
uint8_t Pattern(size_t offset)
{
    const uint64_t slot = offset / rr32::stride;
    return static_cast<uint8_t>((slot >> ((offset & 7U) * 8U)) ^ (offset * 37U) ^ 0x5aU);
}
bool InactiveUnchanged(const Samples& a, uint32_t active)
{
    const auto* b = reinterpret_cast<const uint8_t*>(a.data());
    for (size_t i = active * sizeof(rr32::Sample); i < sampleBytes; ++i)
        if (b[i] != 0xffU) return false;
    return true;
}
void SaveSamples(const std::string& prefix, const char* phase, const Samples& a, uint32_t active)
{
    Save(prefix + "." + phase + ".raw", a.data(), sampleBytes);
    std::ofstream f(prefix + "." + phase + ".samples.json");
    f << "{\"active_workers\":" << active << ",\"samples\":[";
    for (uint32_t i = 0; i < rr32::channels; ++i) {
        const auto& s = a[i];
        if (i) f << ',';
        f << "{\"start\":" << s.start << ",\"end\":" << s.end
          << ",\"filled\":" << s.filled << ",\"drain\":" << s.drain
          << ",\"status\":" << s.status << ",\"begin\":" << s.begin
          << ",\"count\":" << s.count << ",\"worker\":" << s.worker
          << ",\"posted\":" << s.posted << ",\"retired\":" << s.retired
          << ",\"peak\":" << s.peak << ",\"reserved\":" << s.reserved << '}';
    }
    f << "]}\n";
    Require(f.good(), "saveSampleJson");
}
double Millis(uint64_t ticks) { return ticks * tickNs / 1e6; }
}

int main(int argc, char** argv)
{
    if (argc != 5) return 2;
    const uint32_t warmWorkers = std::stoul(argv[2]), mainWorkers = std::stoul(argv[3]);
    if (!rr32::Valid(warmWorkers, true) || !rr32::Valid(mainWorkers, false)) return 3;
    static_assert(rr32::total == 51200 && rr32::bytes == 512 && rr32::entries == 1613,
                  "only the delivered 51200-copy contract is executable");
    const std::string prefix = argv[4];
    std::ifstream kf(argv[1], std::ios::binary);
    std::vector<char> binary((std::istreambuf_iterator<char>(kf)), {});
    Require(!binary.empty(), "readKernel");
    Check(aclInit(nullptr), "aclInit");
    Check(aclrtSetDevice(1), "setDevice1");
    int64_t cores = 0;
    uint32_t limit = 0;
    const int coreRc = aclrtGetDeviceInfo(1, ACL_DEV_ATTR_VECTOR_CORE_NUM, &cores);
    const int limitRc = aclrtGetDeviceResLimit(1, ACL_RT_DEV_RES_VECTOR_CORE, &limit);
    if (coreRc || limitRc || cores < std::max(warmWorkers, mainWorkers) ||
        limit < std::max(warmWorkers, mainWorkers)) {
        std::cout << "UNSUPPORTED_OR_UNCONFIRMED_AIV_CAPACITY_NO_KERNEL_LAUNCH" << std::endl;
        return 77;
    }
    TileXR::TileXRA5SDMABackend backend;
    Require(backend.Init(1), "normalBackendInit");
    aclrtStream stream = nullptr;
    Check(aclrtCreateStream(&stream), "createStream");
    const size_t payloadSpan = size_t(rr32::total) * rr32::stride;
    const size_t allocationBytes = payloadSpan + rr32::stride;
    const size_t requestBytes = size_t(rr32::total) * sizeof(TileXR::SDMABatchCopy);
    void *src = nullptr, *dst = nullptr, *scratch = nullptr, *requests = nullptr;
    void *warmOutput = nullptr, *mainOutput = nullptr, *comm = nullptr;
    auto allocate = [](void** ptr, size_t bytes, const char* label) {
        Check(aclrtMalloc(ptr, bytes, ACL_MEM_MALLOC_HUGE_FIRST), label);
        Require(reinterpret_cast<uintptr_t>(*ptr) % 64U == 0, "allocationAlignment");
    };
    allocate(&src, allocationBytes, "srcAlloc");
    allocate(&dst, allocationBytes, "dstAlloc");
    allocate(&scratch, rr32::channels * 256U, "scratchAlloc");
    allocate(&requests, requestBytes, "requestAlloc");
    allocate(&warmOutput, sampleBytes, "warmOutputAlloc");
    allocate(&mainOutput, sampleBytes, "mainOutputAlloc");
    Check(aclrtMemset(dst, allocationBytes, 0, allocationBytes), "zeroDst");
    Check(aclrtMemset(scratch, rr32::channels * 256U, 0, rr32::channels * 256U), "zeroScratch");
    Check(aclrtMemset(warmOutput, sampleBytes, 0xff, sampleBytes), "sentinelWarmOutput");
    Check(aclrtMemset(mainOutput, sampleBytes, 0xff, sampleBytes), "sentinelMainOutput");
    std::vector<uint8_t> input(allocationBytes), output(allocationBytes);
    for (size_t i = 0; i < allocationBytes; ++i) input[i] = Pattern(i);
    CopyIn(src, allocationBytes, input.data(), "initializeSrc");
    std::vector<TileXR::SDMABatchCopy> original(rr32::total), returned(rr32::total);
    for (size_t i = 0; i < rr32::total; ++i) {
        auto& r = original[i];
        r.src = reinterpret_cast<uint64_t>(src) + i * rr32::stride;
        r.dst = reinterpret_cast<uint64_t>(dst) + (rr32::total - 1U - i) * rr32::stride;
        r.bytes = rr32::bytes;
        r.reserved = 0;
    }
    CopyIn(requests, requestBytes, original.data(), "initializeImmutableRequests");
    TileXR::CommArgs ca{};
    ca.extraFlag = TileXR::ExtraFlag::SDMA;
    ca.sdmaWorkspacePtr = backend.GetWorkspaceDev();
    allocate(&comm, sizeof(ca), "commAlloc");
    CopyIn(comm, sizeof(ca), &ca, "initializeComm");
    rr32::Workspace before{}, afterWarm{}, afterMain{};
    CopyOut(&before, sizeof(before), backend.GetWorkspaceDev(), "workspaceBefore");
    Save(prefix + ".before.workspace.raw", &before, sizeof(before));
    Require(rr32::CheckWarm(before, before), "freshQueueContract");
    rtDevBinary_t bin{};
    bin.magic = RT_DEV_BINARY_MAGIC_ELF_AIVEC;
    bin.data = binary.data();
    bin.length = binary.size();
    void* handle = nullptr;
    static int warmSignature, mainSignature;
    Check(rtDevBinaryRegister(&bin, &handle), "registerBinary");
    Check(rtFunctionRegister(handle, &warmSignature, "rr32_warm", "rr32_warm", 0), "registerWarm");
    Check(rtFunctionRegister(handle, &mainSignature, "rr32_main", "rr32_main", 0), "registerMain");
    std::array<aclrtEvent, 6> ev{};
    for (auto& e : ev) Check(aclrtCreateEvent(&e), "createTimingEvent");
    rtTaskCfgInfo_t cfg{};
    cfg.schemMode = 1;
    struct WarmArgs { void* comm; void* output; uint32_t workers; } wa{comm, warmOutput, warmWorkers};
    struct MainArgs { void* ws; void* scratch; void* requests; void* output; uint32_t workers; }
        ma{backend.GetWorkspaceDev(), scratch, requests, mainOutput, mainWorkers};
    static_assert(sizeof(WarmArgs) == 24 && sizeof(MainArgs) == 40, "registered argument layout");
    rtArgsEx_t wx{};
    wx.args = &wa;
    wx.argsSize = sizeof(wa);
    rtArgsEx_t mx{};
    mx.args = &ma;
    mx.argsSize = sizeof(ma);
    Check(aclrtRecordEvent(ev[0], stream), "inclusiveStart");
    Check(aclrtRecordEvent(ev[1], stream), "warmStart");
    Check(rtKernelLaunchWithFlagV2(&warmSignature, warmWorkers, &wx, nullptr,
          reinterpret_cast<rtStream_t>(stream), 0, &cfg), "launchWarm");
    Check(aclrtRecordEvent(ev[2], stream), "warmEnd");
    Check(aclrtSynchronizeStream(stream), "warmSameStreamGate");
    Samples warm{}, main{};
    CopyOut(warm.data(), sampleBytes, warmOutput, "readWarmSamples");
    SaveSamples(prefix, "warm", warm, warmWorkers);
    CopyOut(&afterWarm, sizeof(afterWarm), backend.GetWorkspaceDev(), "readWarmWorkspace");
    Save(prefix + ".afterwarm.workspace.raw", &afterWarm, sizeof(afterWarm));
    rr32::Span warmSpan{}, mainSpan{};
    Require(rr32::CheckWarm(before, afterWarm), "CheckWarmBeforeMainSubmission");
    Require(rr32::CheckSamples(warm.data(), warmWorkers, true, warmSpan), "CheckWarmSamplesBeforeMainSubmission");
    Require(InactiveUnchanged(warm, warmWorkers), "unusedWarmSamplesUntouched");
    for (uint32_t i = 0; i < warmWorkers; ++i)
        Require(!warm[i].reserved && !warm[i].filled && !warm[i].drain && !warm[i].posted &&
                !warm[i].retired && !warm[i].peak, "warmSampleUnclaimedFields");
    std::array<uint8_t, rr32::channels * 256U> scratchAfterWarm{};
    CopyOut(scratchAfterWarm.data(), scratchAfterWarm.size(), scratch, "scratchAfterWarm");
    Require(std::all_of(scratchAfterWarm.begin(), scratchAfterWarm.end(), [](uint8_t x) { return x == 0; }),
            "warmDidNotTouchScratch");
    CopyOut(returned.data(), requestBytes, requests, "requestsAfterWarm");
    Require(!std::memcmp(original.data(), returned.data(), requestBytes), "warmRequestsUnchanged");
    Check(aclrtRecordEvent(ev[3], stream), "mainStart");
    Check(rtKernelLaunchWithFlagV2(&mainSignature, mainWorkers, &mx, nullptr,
          reinterpret_cast<rtStream_t>(stream), 0, &cfg), "launchMain");
    Check(aclrtRecordEvent(ev[4], stream), "mainEnd");
    Check(aclrtRecordEvent(ev[5], stream), "inclusiveEnd");
    Check(aclrtSynchronizeStream(stream), "mainSameStreamGate");
    CopyOut(main.data(), sampleBytes, mainOutput, "readMainSamples");
    SaveSamples(prefix, "main", main, mainWorkers);
    CopyOut(&afterMain, sizeof(afterMain), backend.GetWorkspaceDev(), "readFinalWorkspace");
    Save(prefix + ".aftermain.workspace.raw", &afterMain, sizeof(afterMain));
    Require(rr32::CheckQueues(before, afterMain), "CheckQueues");
    Require(rr32::CheckSamples(main.data(), mainWorkers, false, mainSpan), "CheckMainSamplesAndCommonSoftwareOverlap");
    Require(InactiveUnchanged(main, mainWorkers), "unusedMainSamplesUntouched");
    for (uint32_t i = 0; i < mainWorkers; ++i) Require(main[i].reserved == 0, "mainSampleReserved");
    CopyOut(output.data(), allocationBytes, dst, "readFullDestination");
    uint64_t mismatches = 0;
    for (size_t i = 0; i < allocationBytes; ++i) {
        const size_t inSlot = i % rr32::stride;
        const uint8_t expected = i < payloadSpan && inSlot < rr32::bytes
            ? input[(rr32::total - 1U - i / rr32::stride) * rr32::stride + inSlot] : 0;
        mismatches += output[i] != expected;
    }
    Require(mismatches == 0, "fullPayloadAndAllDestinationGuards");
    CopyOut(output.data(), allocationBytes, src, "readFullSource");
    Require(!std::memcmp(input.data(), output.data(), allocationBytes), "sourceUnchanged");
    CopyOut(returned.data(), requestBytes, requests, "readFinalRequests");
    Require(!std::memcmp(original.data(), returned.data(), requestBytes), "requestsUnchanged");
    TileXR::CommArgs returnedComm{};
    CopyOut(&returnedComm, sizeof(returnedComm), comm, "readFinalCommArgs");
    Require(!std::memcmp(&ca, &returnedComm, sizeof(ca)), "commArgsUnchanged");
    auto expectedWorkspace = before;
    for (uint32_t i = 0; i < rr32::channels; ++i) {
        auto& a = expectedWorkspace.channels[i];
        const auto& b = afterMain.channels[i];
        a.head = b.head; a.tail = b.tail; a.taskId = b.taskId;
        a.generation = b.generation; a.outstanding = b.outstanding;
    }
    Require(!std::memcmp(&expectedWorkspace, &afterMain, sizeof(afterMain)), "workspaceUnrelatedFieldsUnchanged");
    float warmEvent = 0, mainEvent = 0, inclusiveEvent = 0;
    Check(aclrtEventElapsedTime(&warmEvent, ev[1], ev[2]), "warmEventElapsed");
    Check(aclrtEventElapsedTime(&mainEvent, ev[3], ev[4]), "mainEventElapsed");
    Check(aclrtEventElapsedTime(&inclusiveEvent, ev[0], ev[5]), "inclusiveEventElapsed");
    std::ofstream queues(prefix + ".queues.json");
    queues << '[';
    for (uint32_t i = 0; i < rr32::channels; ++i) {
        const auto& a = before.channels[i]; const auto& b = afterMain.channels[i];
        if (i) queues << ',';
        queues << "{\"channel\":" << i << ",\"initial_tail\":" << a.tail
               << ",\"depth\":" << a.depth << ",\"final_tail\":" << b.tail
               << ",\"final_head\":" << b.head << ",\"outstanding\":" << b.outstanding
               << ",\"initial_generation\":" << a.generation << ",\"final_generation\":" << b.generation
               << ",\"initial_task_id\":" << a.taskId << ",\"final_task_id\":" << b.taskId << '}';
    }
    queues << "]\n"; queues.close(); Require(queues.good(), "saveQueues");
    const uint64_t ticks = mainSpan.last - mainSpan.first;
    const double seconds = ticks * tickNs / 1e9;
    std::ostringstream result;
    result << std::setprecision(15)
           << "{\"direction\":\"HBM_TO_HBM\",\"device\":1,\"total_requests\":" << rr32::total
           << ",\"channels\":32,\"requests_per_channel\":" << rr32::perChannel
           << ",\"bytes\":512,\"stride\":4096,\"batch_total_sqes\":128,\"window\":2"
           << ",\"warm_workers\":" << warmWorkers << ",\"main_workers\":" << mainWorkers
           << ",\"vector_cores\":" << cores << ",\"vector_core_limit\":" << limit
           << ",\"sample_bytes\":64,\"sample_slots_each\":32,\"outputs_separately_prefilled_ff\":true"
           << ",\"allocation_bytes_each\":" << allocationBytes << ",\"request_array_bytes\":" << requestBytes
           << ",\"expected_total_sqes\":" << rr32::totalEntries
           << ",\"expected_doorbells\":" << rr32::totalBatches
           << ",\"global_ticks\":" << ticks << ",\"ns_per_tick_empirical\":" << tickNs
           << ",\"steady_ms\":" << Millis(ticks)
           << ",\"GB_s\":" << double(rr32::total) * rr32::bytes / seconds / 1e9
           << ",\"Mpps\":" << rr32::total / seconds / 1e6
           << ",\"SQE_s\":" << rr32::totalEntries / seconds
           << ",\"software_filled_to_first_drain_overlap_ticks\":" << mainSpan.overlap
           << ",\"software_overlap_ms\":" << Millis(mainSpan.overlap)
           << ",\"software_peak_per_worker\":" << rr32::window * rr32::channels / mainWorkers
           << ",\"physical_inflight_not_measured\":true"
           << ",\"prewarm_ticks\":" << warmSpan.last - warmSpan.first
           << ",\"prewarm_ms\":" << Millis(warmSpan.last - warmSpan.first)
           << ",\"prewarm_fastest_worker_ms\":" << Millis(warmSpan.fastest)
           << ",\"prewarm_slowest_worker_ms\":" << Millis(warmSpan.slowest)
           << ",\"prewarm_common_worker_overlap_ticks\":" << warmSpan.overlap
           << ",\"warm_event_ms\":" << warmEvent << ",\"bench_event_ms\":" << mainEvent
           << ",\"inclusive_event_ms\":" << inclusiveEvent
           << ",\"warm_gate_passed_before_main\":true,\"queues_correct\":true"
           << ",\"inactive_samples_unchanged\":true,\"request_array_unchanged\":true"
           << ",\"source_unchanged\":true,\"workspace_contract_correct\":true"
           << ",\"full_payload_and_guards_correct\":true,\"mismatches\":0,\"correct\":true}";
    Check(rtDevBinaryUnRegister(handle), "unregisterBinary");
    for (auto e : ev) Check(aclrtDestroyEvent(e), "destroyEvent");
    Check(aclrtDestroyStream(stream), "destroyStream");
    Require(backend.Shutdown(), "backendShutdown");
    for (auto ptr : {comm, mainOutput, warmOutput, requests, scratch, dst, src})
        Check(aclrtFree(ptr), "freeSuccessfulRunStorage");
    Check(aclFinalize(), "aclFinalize");
    const std::string text = result.str() + '\n';
    Save(prefix + ".result.json", text.data(), text.size());
    std::cout << text;
    return 0;
}
