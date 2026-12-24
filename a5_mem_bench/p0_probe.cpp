#include "a5_mte_kernel.h"
#include <acl/acl.h>
#include <acl/acl_rt.h>

#include <algorithm>
#include <csignal>
#include <csetjmp>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <dlfcn.h>
#include <numa.h>
#include <numaif.h>
#include <pthread.h>
#include <sched.h>
#include <sys/mman.h>
#include <unistd.h>
#include <vector>

static sigjmp_buf g_segv_env;
static volatile sig_atomic_t g_in_probe = 0;

static void SegvHandler(int sig)
{
    if (g_in_probe) {
        siglongjmp(g_segv_env, sig);
    }
    signal(sig, SIG_DFL);
    raise(sig);
}

static double NowMs()
{
    struct timespec ts{};
    clock_gettime(CLOCK_MONOTONIC_RAW, &ts);
    return ts.tv_sec * 1000.0 + ts.tv_nsec * 1e-6;
}

static uint64_t ExpectedWord(uint64_t roundId, uint64_t devId, uint64_t wordIdx)
{
    return (roundId << 40) ^ (devId << 32) ^ (wordIdx * 0x9E3779B97F4A7C15ULL) ^ 0xA5A55A5A12345678ULL;
}

static bool SafeCpuProbeRW(void* ptr, uint64_t& readBack, int& caughtSig)
{
    caughtSig = 0;
    struct sigaction sa{}, oldSegv{}, oldBus{};
    sa.sa_handler = SegvHandler;
    sigemptyset(&sa.sa_mask);
    sa.sa_flags = 0;
    sigaction(SIGSEGV, &sa, &oldSegv);
    sigaction(SIGBUS, &sa, &oldBus);

    int sig = sigsetjmp(g_segv_env, 1);
    if (sig != 0) {
        g_in_probe = 0;
        sigaction(SIGSEGV, &oldSegv, nullptr);
        sigaction(SIGBUS, &oldBus, nullptr);
        caughtSig = sig;
        return false;
    }

    g_in_probe = 1;
    volatile uint64_t* p = reinterpret_cast<volatile uint64_t*>(ptr);
    constexpr uint64_t kMagic = 0x1122334455667788ULL;
    *p = kMagic;
    asm volatile("dsb sy" ::: "memory");
    readBack = *p;
    g_in_probe = 0;
    sigaction(SIGSEGV, &oldSegv, nullptr);
    sigaction(SIGBUS, &oldBus, nullptr);
    return (readBack == kMagic);
}

static void PrintPtrAttr(const char* tag, const void* ptr)
{
    aclrtPtrAttributes attr{};
    aclError r = aclrtPointerGetAttributes(ptr, &attr);
    std::printf("  [PtrAttr %s] ret=%d loc_type=%d loc_id=%u pageSize=%u\n",
                tag, (int)r, (int)attr.location.type, attr.location.id, attr.pageSize);
}

static bool VerifyHbmFromNpu(aclrtStream stream, void* buf, void* outDev, uint64_t bytes, uint64_t roundId, uint64_t devId, const char* label)
{
    constexpr uint32_t kBlks = 16;
    launch_a5_verify_fill(kBlks, stream, buf, outDev, bytes, roundId, devId, 1U);
    aclError r = aclrtSynchronizeStream(stream);
    if (r != ACL_SUCCESS) {
        std::printf("  [VERIFY %s] sync failed ret=%d\n", label, (int)r);
        return false;
    }
    uint64_t hostOut[kBlks * 16]{};
    aclrtMemcpy(hostOut, sizeof(hostOut), outDev, sizeof(hostOut), ACL_MEMCPY_DEVICE_TO_HOST);
    uint64_t totalBad = 0;
    for (uint32_t b = 0; b < kBlks; ++b) {
        totalBad += hostOut[b * 16 + 0];
    }
    if (totalBad != 0) {
        for (uint32_t b = 0; b < kBlks; ++b) {
            if (hostOut[b * 16 + 0] != 0) {
                std::printf("  [VERIFY %s] FAIL blk=%u mismatches=%llu firstIdx=%llu got=0x%llx exp=0x%llx\n",
                            label, b, (unsigned long long)totalBad,
                            (unsigned long long)hostOut[b * 16 + 1],
                            (unsigned long long)hostOut[b * 16 + 2],
                            (unsigned long long)hostOut[b * 16 + 3]);
                break;
            }
        }
        return false;
    }
    return true;
}

static bool VerifyCpuRead(const void* ptr, uint64_t bytes, uint64_t roundId, uint64_t devId, const char* label)
{
    const uint64_t* p = reinterpret_cast<const uint64_t*>(ptr);
    const uint64_t n = bytes / 8ULL;
    for (uint64_t i = 0; i < n; ++i) {
        uint64_t exp = ExpectedWord(roundId, devId, i);
        uint64_t got = p[i];
        if (got != exp) {
            std::printf("  [CPU_VERIFY %s] FAIL at word=%llu got=0x%llx exp=0x%llx\n",
                        label, (unsigned long long)i, (unsigned long long)got, (unsigned long long)exp);
            return false;
        }
    }
    return true;
}

static void CpuFillPattern(void* ptr, uint64_t bytes, uint64_t roundId, uint64_t devId)
{
    uint64_t* p = reinterpret_cast<uint64_t*>(ptr);
    const uint64_t n = bytes / 8ULL;
    for (uint64_t i = 0; i < n; ++i) {
        p[i] = ExpectedWord(roundId, devId, i);
    }
    asm volatile("dsb sy" ::: "memory");
}

static void* AllocNumaHost(size_t bytes, int numaId, bool useThp)
{
    void* p = nullptr;
    if (posix_memalign(&p, 2ULL << 20, bytes) != 0 || !p) {
        return nullptr;
    }
    madvise(p, bytes, useThp ? MADV_HUGEPAGE : MADV_NOHUGEPAGE);
    if (numaId >= 0) {
        unsigned long mask = 1UL << numaId;
        mbind(p, bytes, MPOL_BIND, &mask, 64, MPOL_MF_STRICT | MPOL_MF_MOVE);
    }
    std::memset(p, 0, bytes);
    return p;
}

static void RunCpuHbmFullVerify(aclrtStream stream, void* ptr, void* outDev, int devId, const char* name)
{
    const uint64_t sizes[] = {64ULL, 4096ULL, 1ULL << 20, 64ULL << 20};
    for (int si = 0; si < 4; ++si) {
        uint64_t b = sizes[si];
        CpuFillPattern(ptr, b, 100 + si, devId);
        bool v1 = VerifyHbmFromNpu(stream, ptr, outDev, b, 100 + si, devId, "CPU->HBM");
        launch_a5_verify_fill(16, stream, ptr, outDev, b, 200 + si, devId, 0U);
        aclrtSynchronizeStream(stream);
        bool v2 = VerifyCpuRead(ptr, b, 200 + si, devId, "HBM->CPU");
        std::printf("  [%s] size=%llu B: CPU->NPU=%s NPU->CPU=%s\n",
                    name, (unsigned long long)b, v1 ? "PASS" : "FAIL", v2 ? "PASS" : "FAIL");
    }
}

int main(int argc, char** argv)
{
    int devId = (argc > 1) ? std::atoi(argv[1]) : 0;
    int localNuma = (devId == 0 || devId == 1 || devId == 6 || devId == 7) ? 3 : 1;
    std::printf("=== P0-v2 Capability Probe & 100%% Bit Verification (devId=%d, localNuma=%d) ===\n", devId, localNuma);

    numa_run_on_node(localNuma);
    aclInit(nullptr);
    aclrtSetDevice(devId);
    aclrtStream stream = nullptr;
    aclrtCreateStream(&stream);

    aclrtHostMemMapCapability capAiv = ACL_RT_HOST_MEM_MAP_NOT_SUPPORTED;
    aclError ret = aclrtHostMemMapCapabilities(devId, ACL_RT_HAC_TYPE_AIV, &capAiv);
    std::printf("[CAP] aclrtHostMemMapCapabilities(AIV): ret=%d cap=%d\n", (int)ret, (int)capAiv);

    // 16 blocks * 128 bytes = 2048 bytes (alloc 16 KiB)
    void* outDev = nullptr;
    aclrtMalloc(&outDev, 16384, ACL_MEM_MALLOC_HUGE_FIRST);
    const size_t probeSz = 64ULL << 20;

    std::printf("\n--- [SECTION A] CPU Direct MEM to Device HBM Probes ---\n");

    // A0: Test aclrtReserveMemAddress alignment & flags matrix
    for (size_t align : {(size_t)0, (size_t)(2ULL << 20)}) {
        for (uint64_t fl : {0ULL, 1ULL, 2ULL}) {
            void* vp = nullptr;
            aclError r = aclrtReserveMemAddress(&vp, probeSz, align, nullptr, fl);
            std::printf("  [ReserveProbe] align=%zu flags=%llu -> ret=%d vp=%p\n",
                        align, (unsigned long long)fl, (int)r, vp);
            if (r == ACL_SUCCESS && vp) {
                aclrtReleaseMemAddress(vp);
            }
        }
    }
    // Also test aclrtReserveMemAddressNoUCMemory
    {
        void* vp = nullptr;
        aclError r = aclrtReserveMemAddressNoUCMemory(&vp, probeSz, 0, nullptr, 0);
        std::printf("  [ReserveNoUCProbe] align=0 flags=0 -> ret=%d vp=%p\n", (int)r, vp);
        if (r == ACL_SUCCESS && vp) aclrtReleaseMemAddress(vp);
    }

    // A1: VMM Device HBM with alignment=0 and flags=0 (plus test NoAccess & MapMem & SetAccess)
    auto testVmmDevice = [&](bool useNoAccess, uint64_t resFlags, const char* name) {
        aclrtPhysicalMemProp prop{};
        prop.handleType = ACL_MEM_HANDLE_TYPE_NONE;
        prop.allocationType = ACL_MEM_ALLOCATION_TYPE_PINNED;
        prop.memAttr = ACL_HBM_MEM_HUGE;
        prop.location.type = ACL_MEM_LOCATION_TYPE_DEVICE;
        prop.location.id = static_cast<uint32_t>(devId);

        size_t gran = 0;
        aclrtMemGetAllocationGranularity(&prop, ACL_RT_MEM_ALLOC_GRANULARITY_RECOMMENDED, &gran);
        size_t sz = (gran > 0) ? ((probeSz + gran - 1) / gran) * gran : probeSz;
        void* vp = nullptr;
        aclrtDrvMemHandle h = nullptr;
        aclError r1 = aclrtReserveMemAddress(&vp, sz, 0, nullptr, resFlags);
        aclError r2 = (r1 == ACL_SUCCESS) ? aclrtMallocPhysical(&h, sz, &prop, 0) : r1;
        aclError r3 = (r2 == ACL_SUCCESS) ? (useNoAccess ? aclrtMemMapNoAccess(vp, sz, 0, h, 0) : aclrtMapMem(vp, sz, 0, h, 0)) : r2;
        std::printf("[%s] gran=%zu res=%d phy=%d map=%d vp=%p\n", name, gran, (int)r1, (int)r2, (int)r3, vp);
        if (r3 == ACL_SUCCESS) {
            PrintPtrAttr(name, vp);
            // Try CPU access before SetAccess
            uint64_t rb = 0; int sig = 0;
            bool ok0 = SafeCpuProbeRW(vp, rb, sig);
            std::printf("  [%s] CPU RW before SetAccess: ok=%d sig=%d\n", name, (int)ok0, sig);

            // Try SetAccess with various combinations
            struct AccessTry { const char* desc; aclrtMemLocationType lt; uint32_t id; };
            AccessTry tries[] = {
                {"DEV+HOST_NUMA(local)", ACL_MEM_LOCATION_TYPE_HOST_NUMA, (uint32_t)localNuma},
                {"DEV+HOST(0)",          ACL_MEM_LOCATION_TYPE_HOST, 0},
                {"DEV+HOST_NUMA(0)",     ACL_MEM_LOCATION_TYPE_HOST_NUMA, 0},
            };
            bool passed = ok0;
            for (auto& t : tries) {
                aclrtMemAccessDesc descs[2]{};
                descs[0].location = {(uint32_t)devId, ACL_MEM_LOCATION_TYPE_DEVICE};
                descs[0].flags = ACL_RT_MEM_ACCESS_FLAGS_READWRITE;
                descs[1].location = {t.id, t.lt};
                descs[1].flags = ACL_RT_MEM_ACCESS_FLAGS_READWRITE;
                aclError rs = aclrtMemSetAccess(vp, sz, descs, 2);
                aclError rs1 = ACL_SUCCESS;
                if (rs != ACL_SUCCESS) {
                    // Also try single host descriptor (in case dev already has access)
                    rs1 = aclrtMemSetAccess(vp, sz, &descs[1], 1);
                }
                bool ok1 = SafeCpuProbeRW(vp, rb, sig);
                std::printf("  [%s] SetAccess(%s) ret2=%d ret1=%d -> CPU RW ok=%d sig=%d\n",
                            name, t.desc, (int)rs, (int)rs1, (int)ok1, sig);
                if (ok1 && !passed) {
                    passed = true;
                }
            }
            if (passed) {
                RunCpuHbmFullVerify(stream, vp, outDev, devId, name);
            }
        }
        aclrtSynchronizeStream(stream);
        if (r3 == ACL_SUCCESS) aclrtUnmapMem(vp);
        if (r2 == ACL_SUCCESS) aclrtFreePhysical(h);
        if (r1 == ACL_SUCCESS) aclrtReleaseMemAddress(vp);
    };

    testVmmDevice(true, 0, "VMM_NoAcc_f0");
    testVmmDevice(false, 0, "VMM_Map_f0");
    testVmmDevice(true, 1, "VMM_NoAcc_f1");
    testVmmDevice(false, 1, "VMM_Map_f1");

    // A2: UVM aclrtMemAllocManaged (confirmed exported in libascendcl.so!)
    using MemAllocManagedFn = aclError (*)(void**, size_t, uint32_t);
    auto fnManaged = reinterpret_cast<MemAllocManagedFn>(dlsym(RTLD_DEFAULT, "aclrtMemAllocManaged"));
    std::printf("[UVM] dlsym(aclrtMemAllocManaged)=%p\n", (void*)fnManaged);
    if (fnManaged) {
        void* mp = nullptr;
        aclError r = fnManaged(&mp, probeSz, ACL_RT_MEM_ATTACH_GLOBAL);
        std::printf("  [UVM] aclrtMemAllocManaged(64MiB, ATTACH_GLOBAL) ret=%d ptr=%p\n", (int)r, mp);
        if (r == ACL_SUCCESS && mp) {
            PrintPtrAttr("UVM_initial", mp);
            aclrtMemManagedLocation devLoc{ACL_MEM_LOCATIONTYPE_DEVICE, devId};
            aclrtMemManagedLocation hostLoc{ACL_MEM_LOCATIONTYPE_HOST_NUMA, localNuma};
            aclError rAdv1 = aclrtMemManagedAdvise(mp, probeSz, ACL_MEM_ADVISE_SET_PREFERRED_LOCATION, devLoc);
            aclError rAdv2 = aclrtMemManagedAdvise(mp, probeSz, ACL_MEM_ADVISE_SET_ACCESSED_BY, hostLoc);
            aclError rPre  = aclrtMemManagedPrefetchAsync(mp, probeSz, devLoc, 0, stream);
            aclrtSynchronizeStream(stream);

            auto checkManagedAttrs = [&](const char* stage) {
                int32_t prefT = -1, prefId = -1, lastT = -1, lastId = -1;
                aclError g1 = aclrtMemManagedGetAttr(ACL_MEM_RANGE_ATTRIBUTE_PREFERRED_LOCATION_TYPE, mp, probeSz, &prefT, sizeof(prefT));
                aclError g2 = aclrtMemManagedGetAttr(ACL_MEM_RANGE_ATTRIBUTE_PREFERRED_LOCATION_ID, mp, probeSz, &prefId, sizeof(prefId));
                aclError g3 = aclrtMemManagedGetAttr(ACL_MEM_RANGE_ATTRIBUTE_LAST_PREFETCH_LOCATION_TYPE, mp, probeSz, &lastT, sizeof(lastT));
                aclError g4 = aclrtMemManagedGetAttr(ACL_MEM_RANGE_ATTRIBUTE_LAST_PREFETCH_LOCATION_ID, mp, probeSz, &lastId, sizeof(lastId));
                std::printf("  [UVM %s] getAttr=(%d,%d,%d,%d) pref=(type=%d,id=%d) lastPrefetch=(type=%d,id=%d)\n",
                            stage, (int)g1, (int)g2, (int)g3, (int)g4, prefT, prefId, lastT, lastId);
            };
            std::printf("  [UVM] advisePrefDev=%d adviseAccHostNuma=%d prefetchDev=%d\n",
                        (int)rAdv1, (int)rAdv2, (int)rPre);
            checkManagedAttrs("before_CPU_RW");

            uint64_t rb = 0; int sig = 0;
            bool cpuOk = SafeCpuProbeRW(mp, rb, sig);
            std::printf("  [UVM] CPU direct 8B RW: ok=%d sig=%d\n", (int)cpuOk, sig);
            if (cpuOk) {
                RunCpuHbmFullVerify(stream, mp, outDev, devId, "UVM_PrefDev");
                checkManagedAttrs("after_CPU_RW");
                PrintPtrAttr("UVM_after", mp);
            }
            aclrtSynchronizeStream(stream);
            aclrtFree(mp);
        }
    }

    // A3: VMM HOST_NUMA with alignment=0
    std::printf("\n--- [SECTION B] VMM Host-NUMA & HostRegister Verification ---\n");
    void* hbmA = nullptr; void* hbmB = nullptr; void* timingDev = nullptr; void* sinkDev = nullptr;
    aclrtMalloc(&hbmA, probeSz, ACL_MEM_MALLOC_HUGE_FIRST);
    aclrtMalloc(&hbmB, probeSz, ACL_MEM_MALLOC_HUGE_FIRST);
    aclrtMalloc(&timingDev, 16384, ACL_MEM_MALLOC_HUGE_FIRST);
    aclrtMalloc(&sinkDev, 16384, ACL_MEM_MALLOC_HUGE_FIRST);

    for (auto memAttr : {ACL_MEM_HUGE, ACL_MEM_NORMAL, ACL_DDR_MEM_HUGE}) {
        const char* tag = (memAttr == ACL_MEM_HUGE) ? "VMM_HostNuma_HUGE"
                        : (memAttr == ACL_MEM_NORMAL) ? "VMM_HostNuma_NORMAL" : "VMM_HostNuma_DDR_HUGE";
        aclrtPhysicalMemProp prop{};
        prop.handleType = ACL_MEM_HANDLE_TYPE_NONE;
        prop.allocationType = ACL_MEM_ALLOCATION_TYPE_PINNED;
        prop.memAttr = memAttr;
        prop.location.type = ACL_MEM_LOCATION_TYPE_HOST_NUMA;
        prop.location.id = static_cast<uint32_t>(localNuma);
        size_t gran = 0;
        aclrtMemGetAllocationGranularity(&prop, ACL_RT_MEM_ALLOC_GRANULARITY_RECOMMENDED, &gran);
        size_t sz = (gran > 0) ? ((probeSz + gran - 1) / gran) * gran : probeSz;
        void* vp = nullptr; aclrtDrvMemHandle ph = nullptr;
        aclError r1 = aclrtReserveMemAddress(&vp, sz, 0, nullptr, 0);
        aclError r2 = (r1 == ACL_SUCCESS) ? aclrtMallocPhysical(&ph, sz, &prop, 0) : r1;
        aclError r3 = (r2 == ACL_SUCCESS) ? aclrtMapMem(vp, sz, 0, ph, 0) : r2;
        std::printf("[%s] gran=%zu steps=(%d,%d,%d) vp=%p\n", tag, gran, (int)r1, (int)r2, (int)r3, vp);
        if (r3 == ACL_SUCCESS) {
            PrintPtrAttr(tag, vp);
            uint64_t rb = 0; int sig = 0;
            bool cpuOk = SafeCpuProbeRW(vp, rb, sig);
            std::printf("  [%s] CPU direct RW: ok=%d sig=%d\n", tag, (int)cpuOk, sig);
            if (cpuOk) {
                CpuFillPattern(vp, 4096, 801, devId);
                __atomic_thread_fence(__ATOMIC_RELEASE);
                launch_a5_mte_bw(1, stream, vp, hbmA, vp, hbmB, timingDev, sinkDev, 4096, 4096, 4096, 1, 2U, 0U);
                aclrtSynchronizeStream(stream);
                bool vh = VerifyHbmFromNpu(stream, hbmA, outDev, 4096, 801, devId, "VMM_HN_H2D");
                launch_a5_verify_fill(16, stream, hbmA, outDev, 4096, 802, devId, 0U);
                launch_a5_mte_bw(1, stream, vp, hbmA, vp, hbmB, timingDev, sinkDev, 4096, 4096, 4096, 1, 4U, 0U);
                aclrtSynchronizeStream(stream);
                bool vd = VerifyCpuRead(vp, 4096, 802, devId, "VMM_HN_D2H");
                std::printf("  [%s] 4KiB MTE H2D=%s D2H=%s\n", tag, vh ? "PASS" : "FAIL", vd ? "PASS" : "FAIL");
            }
        }
        aclrtSynchronizeStream(stream);
        if (r3 == ACL_SUCCESS) aclrtUnmapMem(vp);
        if (r2 == ACL_SUCCESS) aclrtFreePhysical(ph);
        if (r1 == ACL_SUCCESS) aclrtReleaseMemAddress(vp);
    }

    // Re-verify HostReg_MAPPED_THP 64B..64MiB with false-sharing fixed!
    {
        void* hA = AllocNumaHost(probeSz, localNuma, true);
        void* hB = AllocNumaHost(probeSz, localNuma, true);
        void* dA = nullptr; void* dB = nullptr;
        aclrtHostRegister(hA, probeSz, ACL_HOST_REGISTER_MAPPED, &dA);
        aclrtHostRegister(hB, probeSz, ACL_HOST_REGISTER_MAPPED, &dB);
        const uint64_t sizes[] = {64ULL, 4096ULL, 1ULL << 20, 64ULL << 20};
        for (int si = 0; si < 4; ++si) {
            uint64_t b = sizes[si];
            uint32_t tile = (b < 65536ULL) ? (uint32_t)b : 65536U;
            uint32_t blks = (b / tile >= 16ULL) ? 16U : std::max(1U, (uint32_t)(b / tile));
            CpuFillPattern(hA, b, 400 + si, devId);
            __atomic_thread_fence(__ATOMIC_RELEASE);
            launch_a5_mte_bw(blks, stream, dA, hbmA, dB, hbmB, timingDev, sinkDev, b, b, tile, 1, 2U, 0U);
            aclrtSynchronizeStream(stream);
            bool vh = VerifyHbmFromNpu(stream, hbmA, outDev, b, 400 + si, devId, "HR_H2D");
            std::memset(hA, 0xCC, b);
            launch_a5_verify_fill(16, stream, hbmA, outDev, b, 500 + si, devId, 0U);
            launch_a5_mte_bw(blks, stream, dA, hbmA, dB, hbmB, timingDev, sinkDev, b, b, tile, 1, 4U, 0U);
            aclrtSynchronizeStream(stream);
            bool vd = VerifyCpuRead(hA, b, 500 + si, devId, "HR_D2H");
            uint32_t bBlks = std::max(2U, std::min(16U, (uint32_t)((b / tile) * 2ULL)));
            CpuFillPattern(hA, b, 600 + si, devId);
            std::memset(hB, 0xDD, b);
            launch_a5_verify_fill(16, stream, hbmB, outDev, b, 700 + si, devId, 0U);
            __atomic_thread_fence(__ATOMIC_RELEASE);
            launch_a5_mte_bw(bBlks, stream, dA, hbmA, dB, hbmB, timingDev, sinkDev, b, b, tile, 1, 5U, 0U);
            aclrtSynchronizeStream(stream);
            bool bh = VerifyHbmFromNpu(stream, hbmA, outDev, b, 600 + si, devId, "HR_BI_H");
            bool bd = VerifyCpuRead(hB, b, 700 + si, devId, "HR_BI_D");
            std::printf("[HostReg_THP_Fixed] size=%llu B: H2D=%s D2H=%s BIDIR=%s\n",
                        (unsigned long long)b, vh ? "PASS" : "FAIL", vd ? "PASS" : "FAIL", (bh && bd) ? "PASS" : "FAIL");
        }

        // Section C: Calibration & sanity bandwidth check (MTE D2H vs MTE H2D vs HBM-HBM vs aclrtMemcpyAsync)
        std::printf("\n--- [SECTION C] GetSystemCycle() Calibration & Sanity Check ---\n");
        aclrtEvent evS = nullptr, evE = nullptr;
        aclrtCreateEvent(&evS); aclrtCreateEvent(&evE);

        auto benchCal = [&](const char* label, void* srcHost, void* dstHbm, uint32_t mode, uint32_t blks, uint32_t loops) {
            // warmup
            launch_a5_mte_bw(blks, stream, srcHost, dstHbm, srcHost, dstHbm, timingDev, sinkDev, probeSz, probeSz, 65536U, 1, mode, 0U);
            aclrtSynchronizeStream(stream);

            std::vector<double> ratios;
            for (int tr = 0; tr < 3; ++tr) {
                double w0 = NowMs();
                aclrtRecordEvent(evS, stream);
                launch_a5_mte_bw(blks, stream, srcHost, dstHbm, srcHost, dstHbm, timingDev, sinkDev, probeSz, probeSz, 65536U, loops, mode, 0U);
                aclrtRecordEvent(evE, stream);
                aclrtSynchronizeStream(stream);
                double wallMs = NowMs() - w0;
                float evMs = 0.0f;
                aclrtEventElapsedTime(&evMs, evS, evE);

                uint64_t tHost[64 * 16]{};
                aclrtMemcpy(tHost, blks * 16 * sizeof(uint64_t), timingDev, blks * 16 * sizeof(uint64_t), ACL_MEMCPY_DEVICE_TO_HOST);
                uint64_t minS = tHost[0], maxE = tHost[1];
                for (uint32_t b = 1; b < blks; ++b) {
                    if (tHost[b * 16] < minS) minS = tHost[b * 16];
                    if (tHost[b * 16 + 1] > maxE) maxE = tHost[b * 16 + 1];
                }
                double cyc = (double)(maxE - minS);
                double cpu_us_ev = cyc / ((double)evMs * 1000.0);
                double bw_gbps = ((double)probeSz * loops) / (wallMs * 1e6);
                ratios.push_back(cpu_us_ev);
                std::printf("  [%s tr%d] blks=%u loops=%u wall_ms=%.3f ev_ms=%.3f cyc=%.0f cyc/us=%.4f bw=%.2f GB/s\n",
                            label, tr, blks, loops, wallMs, evMs, cyc, cpu_us_ev, bw_gbps);
            }
        };

        benchCal("MTE_HBM_TO_HBM", hbmB, hbmA, 4U, 32, 8);
        benchCal("MTE_D2H_E2E_16b", dA, hbmA, 4U, 16, 4);
        benchCal("MTE_D2H_E2E_32b", dA, hbmA, 4U, 32, 4);
        benchCal("MTE_H2D_E2E_32b", dA, hbmA, 2U, 32, 4);
        benchCal("MTE_D2H_ONLY_32b", dA, hbmA, 3U, 32, 4);
        benchCal("MTE_H2D_ONLY_32b", dA, hbmA, 1U, 32, 4);

        // aclrtMemcpyAsync sanity check
        for (int kind = 0; kind < 2; ++kind) {
            auto mk = (kind == 0) ? ACL_MEMCPY_HOST_TO_DEVICE : ACL_MEMCPY_DEVICE_TO_HOST;
            void* dst = (kind == 0) ? hbmA : hA;
            void* src = (kind == 0) ? hA : hbmA;
            aclrtMemcpyAsync(dst, probeSz, src, probeSz, mk, stream);
            aclrtSynchronizeStream(stream);
            double w0 = NowMs();
            aclrtRecordEvent(evS, stream);
            for (int l = 0; l < 4; ++l) aclrtMemcpyAsync(dst, probeSz, src, probeSz, mk, stream);
            aclrtRecordEvent(evE, stream);
            aclrtSynchronizeStream(stream);
            double wallMs = NowMs() - w0;
            float evMs = 0.0f;
            aclrtEventElapsedTime(&evMs, evS, evE);
            std::printf("  [DMA_%s] 4x64MiB wall_ms=%.3f ev_ms=%.3f bw=%.2f GB/s\n",
                        kind == 0 ? "H2D" : "D2H", wallMs, evMs, (4.0 * probeSz) / (evMs * 1e6));
        }

        aclrtDestroyEvent(evS); aclrtDestroyEvent(evE);
        aclrtSynchronizeStream(stream);
        aclrtHostUnregister(hA); aclrtHostUnregister(hB);
        free(hA); free(hB);
    }

    aclrtFree(sinkDev); aclrtFree(timingDev); aclrtFree(hbmB); aclrtFree(hbmA); aclrtFree(outDev);
    aclrtDestroyStream(stream);
    aclrtResetDevice(devId);
    aclFinalize();
    return 0;
}
