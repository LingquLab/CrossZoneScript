#include "a5_mte_kernel.h"
#include <acl/acl.h>
#include <acl/acl_rt.h>

#include <csignal>
#include <csetjmp>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <dlfcn.h>
#include <numa.h>
#include <numaif.h>
#include <pthread.h>
#include <sched.h>
#include <sys/mman.h>
#include <unistd.h>
#include <vector>
#include <string>
#include <algorithm>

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
    uint64_t hostOut[kBlks * 4]{};
    aclrtMemcpy(hostOut, sizeof(hostOut), outDev, sizeof(hostOut), ACL_MEMCPY_DEVICE_TO_HOST);
    uint64_t totalBad = 0;
    for (uint32_t b = 0; b < kBlks; ++b) {
        totalBad += hostOut[b * 4 + 0];
    }
    if (totalBad != 0) {
        for (uint32_t b = 0; b < kBlks; ++b) {
            if (hostOut[b * 4 + 0] != 0) {
                std::printf("  [VERIFY %s] FAIL mismatches=%llu firstIdx=%llu got=0x%llx exp=0x%llx\n",
                            label, (unsigned long long)totalBad,
                            (unsigned long long)hostOut[b * 4 + 1],
                            (unsigned long long)hostOut[b * 4 + 2],
                            (unsigned long long)hostOut[b * 4 + 3]);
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

int main(int argc, char** argv)
{
    int devId = (argc > 1) ? std::atoi(argv[1]) : 0;
    int localNuma = (devId == 0 || devId == 1 || devId == 6 || devId == 7) ? 3 : 1;
    std::printf("=== P0 Capability Probe & 100%% Bit Verification (devId=%d, localNuma=%d) ===\n", devId, localNuma);

    // Pin probe thread to local NUMA
    numa_run_on_node(localNuma);

    aclError ret = aclInit(nullptr);
    if (ret != ACL_SUCCESS) {
        std::printf("aclInit failed: %d\n", (int)ret);
        return 1;
    }
    ret = aclrtSetDevice(devId);
    if (ret != ACL_SUCCESS) {
        std::printf("aclrtSetDevice(%d) failed: %d\n", devId, (int)ret);
        aclFinalize();
        return 1;
    }
    aclrtStream stream = nullptr;
    aclrtCreateStream(&stream);

    // 1. Capabilities & DeviceInfo
    aclrtHostMemMapCapability capAiv = ACL_RT_HOST_MEM_MAP_NOT_SUPPORTED;
    ret = aclrtHostMemMapCapabilities(devId, ACL_RT_HAC_TYPE_AIV, &capAiv);
    std::printf("[CAP] aclrtHostMemMapCapabilities(AIV): ret=%d cap=%d\n", (int)ret, (int)capAiv);

    void* outDev = nullptr;
    aclrtMalloc(&outDev, 4096, ACL_MEM_MALLOC_HUGE_FIRST);

    // 2. Probe CPU direct access to Device HBM
    std::printf("\n--- [SECTION A] CPU Direct MEM to Device HBM Probes ---\n");
    const size_t probeSz = 64ULL << 20; // 64 MiB

    // A1: VMM aclrtMemMapNoAccess + aclrtMemSetAccess (Device RW + Host_NUMA RW)
    auto testVmmCpuHbm = [&](bool useNoAccess, aclrtMemLocationType hostLocType, uint32_t hostLocId, const char* name) {
        aclrtPhysicalMemProp prop{};
        prop.handleType = ACL_MEM_HANDLE_TYPE_NONE;
        prop.allocationType = ACL_MEM_ALLOCATION_TYPE_PINNED;
        prop.memAttr = ACL_HBM_MEM_HUGE;
        prop.location.type = ACL_MEM_LOCATION_TYPE_DEVICE;
        prop.location.id = static_cast<uint32_t>(devId);

        size_t gran = 0;
        aclError r = aclrtMemGetAllocationGranularity(&prop, ACL_RT_MEM_ALLOC_GRANULARITY_RECOMMENDED, &gran);
        size_t sz = (gran > 0) ? ((probeSz + gran - 1) / gran) * gran : probeSz;
        void* virPtr = nullptr;
        aclrtDrvMemHandle handle = nullptr;
        r = aclrtReserveMemAddress(&virPtr, sz, gran, nullptr, 0);
        if (r != ACL_SUCCESS) {
            std::printf("[%s] ReserveMemAddress failed ret=%d\n", name, (int)r);
            return false;
        }
        r = aclrtMallocPhysical(&handle, sz, &prop, 0);
        if (r != ACL_SUCCESS) {
            std::printf("[%s] MallocPhysical failed ret=%d\n", name, (int)r);
            aclrtReleaseMemAddress(virPtr);
            return false;
        }
        r = useNoAccess ? aclrtMemMapNoAccess(virPtr, sz, 0, handle, 0)
                        : aclrtMapMem(virPtr, sz, 0, handle, 0);
        if (r != ACL_SUCCESS) {
            std::printf("[%s] Map failed ret=%d\n", name, (int)r);
            aclrtFreePhysical(handle);
            aclrtReleaseMemAddress(virPtr);
            return false;
        }
        aclrtMemAccessDesc descs[2]{};
        descs[0].location.type = ACL_MEM_LOCATION_TYPE_DEVICE;
        descs[0].location.id = static_cast<uint32_t>(devId);
        descs[0].flags = ACL_RT_MEM_ACCESS_FLAGS_READWRITE;
        descs[1].location.type = hostLocType;
        descs[1].location.id = hostLocId;
        descs[1].flags = ACL_RT_MEM_ACCESS_FLAGS_READWRITE;
        aclError rSet = aclrtMemSetAccess(virPtr, sz, descs, 2);
        std::printf("[%s] gran=%zu Map=%d SetAccess(dev+hostType%d/id%u)=%d\n",
                    name, gran, (int)r, (int)hostLocType, hostLocId, (int)rSet);
        PrintPtrAttr(name, virPtr);

        bool ok = false;
        if (rSet == ACL_SUCCESS || !useNoAccess) {
            uint64_t rb = 0;
            int sig = 0;
            bool cpuOk = SafeCpuProbeRW(virPtr, rb, sig);
            std::printf("  [%s] CPU direct 8B RW: ok=%d sig=%d rb=0x%llx\n", name, (int)cpuOk, sig, (unsigned long long)rb);
            if (cpuOk) {
                // Full 64B / 4KiB / 1MiB / 64MiB bidirectional bit verification
                const uint64_t sizes[] = {64ULL, 4096ULL, 1ULL << 20, 64ULL << 20};
                ok = true;
                for (int si = 0; si < 4; ++si) {
                    uint64_t b = sizes[si];
                    // CPU write -> dsb sy -> NPU verify
                    CpuFillPattern(virPtr, b, 100 + si, devId);
                    bool v1 = VerifyHbmFromNpu(stream, virPtr, outDev, b, 100 + si, devId, "CPU->HBM");
                    // NPU write -> sync -> CPU verify
                    launch_a5_verify_fill(16, stream, virPtr, outDev, b, 200 + si, devId, 0U);
                    aclrtSynchronizeStream(stream);
                    bool v2 = VerifyCpuRead(virPtr, b, 200 + si, devId, "HBM->CPU");
                    std::printf("  [%s] size=%llu B: CPU->NPU=%s NPU->CPU=%s\n",
                                name, (unsigned long long)b, v1 ? "PASS" : "FAIL", v2 ? "PASS" : "FAIL");
                    if (!v1 || !v2) ok = false;
                }
            }
        }
        aclrtSynchronizeStream(stream);
        aclrtUnmapMem(virPtr);
        aclrtFreePhysical(handle);
        aclrtReleaseMemAddress(virPtr);
        return ok;
    };

    bool vmmNoAccHostNuma = testVmmCpuHbm(true, ACL_MEM_LOCATION_TYPE_HOST_NUMA, localNuma, "VMM_NoAcc_HostNuma");
    bool vmmNoAccHost0    = testVmmCpuHbm(true, ACL_MEM_LOCATION_TYPE_HOST, 0, "VMM_NoAcc_Host0");
    bool vmmMapHostNuma   = testVmmCpuHbm(false, ACL_MEM_LOCATION_TYPE_HOST_NUMA, localNuma, "VMM_Map_HostNuma");
    bool vmmMapHost0      = testVmmCpuHbm(false, ACL_MEM_LOCATION_TYPE_HOST, 0, "VMM_Map_Host0");

    // A2: Plain aclrtMalloc direct CPU probe
    {
        void* p = nullptr;
        aclError r = aclrtMalloc(&p, 4ULL << 20, ACL_MEM_MALLOC_HUGE_FIRST);
        if (r == ACL_SUCCESS && p) {
            PrintPtrAttr("aclrtMalloc_HUGE_FIRST", p);
            uint64_t rb = 0; int sig = 0;
            bool cpuOk = SafeCpuProbeRW(p, rb, sig);
            std::printf("[aclrtMalloc_HUGE_FIRST] CPU direct 8B RW: ok=%d sig=%d rb=0x%llx\n", (int)cpuOk, sig, (unsigned long long)rb);
            if (cpuOk) {
                CpuFillPattern(p, 4ULL << 20, 301, devId);
                bool v1 = VerifyHbmFromNpu(stream, p, outDev, 4ULL << 20, 301, devId, "aclrtMalloc CPU->HBM");
                launch_a5_verify_fill(16, stream, p, outDev, 4ULL << 20, 302, devId, 0U);
                aclrtSynchronizeStream(stream);
                bool v2 = VerifyCpuRead(p, 4ULL << 20, 302, devId, "aclrtMalloc HBM->CPU");
                std::printf("  [aclrtMalloc_HUGE_FIRST] 4MiB CPU->NPU=%s NPU->CPU=%s\n", v1 ? "PASS" : "FAIL", v2 ? "PASS" : "FAIL");
            }
            aclrtFree(p);
        }
    }

    // A3: aclrtMallocWithCfg with VA_FLAG probe
    for (uint32_t vf : {1U, 2U, 3U, 4U, 8U}) {
        aclrtMallocAttribute attr{};
        attr.attr = ACL_RT_MEM_ATTR_VA_FLAG;
        attr.value.vaFlag = vf;
        aclrtMallocConfig cfg{&attr, 1};
        void* p = nullptr;
        aclError r = aclrtMallocWithCfg(&p, 4ULL << 20, ACL_MEM_MALLOC_HUGE_FIRST, &cfg);
        std::printf("[aclrtMallocWithCfg vaFlag=%u] ret=%d ptr=%p\n", vf, (int)r, p);
        if (r == ACL_SUCCESS && p) {
            PrintPtrAttr("MallocWithCfg", p);
            uint64_t rb = 0; int sig = 0;
            bool cpuOk = SafeCpuProbeRW(p, rb, sig);
            std::printf("  [MallocWithCfg vaFlag=%u] CPU direct 8B RW: ok=%d sig=%d\n", vf, (int)cpuOk, sig);
            aclrtFree(p);
        }
    }

    // A4: Dynamic check for UVM aclrtMallocManaged
    using MallocManagedFn = aclError (*)(void**, size_t, uint32_t);
    auto fnManaged = reinterpret_cast<MallocManagedFn>(dlsym(RTLD_DEFAULT, "aclrtMallocManaged"));
    std::printf("[UVM] dlsym(aclrtMallocManaged)=%p\n", (void*)fnManaged);
    if (fnManaged) {
        void* mp = nullptr;
        aclError r = fnManaged(&mp, 4ULL << 20, ACL_RT_MEM_ATTACH_GLOBAL);
        std::printf("  [UVM] aclrtMallocManaged ret=%d ptr=%p\n", (int)r, mp);
        if (r == ACL_SUCCESS && mp) {
            aclrtMemManagedLocation loc{ACL_MEM_LOCATIONTYPE_DEVICE, devId};
            aclError rAdv = aclrtMemManagedAdvise(mp, 4ULL << 20, ACL_MEM_ADVISE_SET_PREFERRED_LOCATION, loc);
            aclError rPre = aclrtMemManagedPrefetchAsync(mp, 4ULL << 20, loc, 0, stream);
            aclrtSynchronizeStream(stream);
            int32_t prefType = -1, prefId = -1, lastType = -1, lastId = -1;
            aclrtMemManagedGetAttr(ACL_MEM_RANGE_ATTRIBUTE_PREFERRED_LOCATION_TYPE, mp, 4ULL << 20, &prefType, sizeof(prefType));
            aclrtMemManagedGetAttr(ACL_MEM_RANGE_ATTRIBUTE_PREFERRED_LOCATION_ID, mp, 4ULL << 20, &prefId, sizeof(prefId));
            aclrtMemManagedGetAttr(ACL_MEM_RANGE_ATTRIBUTE_LAST_PREFETCH_LOCATION_TYPE, mp, 4ULL << 20, &lastType, sizeof(lastType));
            aclrtMemManagedGetAttr(ACL_MEM_RANGE_ATTRIBUTE_LAST_PREFETCH_LOCATION_ID, mp, 4ULL << 20, &lastId, sizeof(lastId));
            uint64_t rb = 0; int sig = 0;
            bool cpuOk = SafeCpuProbeRW(mp, rb, sig);
            // Re-check location after CPU access to see if page migrated!
            int32_t afterType = -1, afterId = -1;
            aclrtMemManagedGetAttr(ACL_MEM_RANGE_ATTRIBUTE_LAST_PREFETCH_LOCATION_TYPE, mp, 4ULL << 20, &afterType, sizeof(afterType));
            aclrtMemManagedGetAttr(ACL_MEM_RANGE_ATTRIBUTE_LAST_PREFETCH_LOCATION_ID, mp, 4ULL << 20, &afterId, sizeof(afterId));
            std::printf("  [UVM] advise=%d prefetch=%d pref=(%d,%d) lastBefore=(%d,%d) cpuOk=%d sig=%d lastAfter=(%d,%d)\n",
                        (int)rAdv, (int)rPre, prefType, prefId, lastType, lastId, (int)cpuOk, sig, afterType, afterId);
            PrintPtrAttr("UVM", mp);
            aclrtFree(mp);
        }
    }

    // 3. Probe NPU MTE direct access to Host DDR
    std::printf("\n--- [SECTION B] NPU MTE Direct MEM to Host DDR Probes ---\n");
    void* hbmA = nullptr;
    void* hbmB = nullptr;
    void* timingDev = nullptr;
    void* sinkDev = nullptr;
    aclrtMalloc(&hbmA, probeSz, ACL_MEM_MALLOC_HUGE_FIRST);
    aclrtMalloc(&hbmB, probeSz, ACL_MEM_MALLOC_HUGE_FIRST);
    aclrtMalloc(&timingDev, 4096, ACL_MEM_MALLOC_HUGE_FIRST);
    aclrtMalloc(&sinkDev, 4096, ACL_MEM_MALLOC_HUGE_FIRST);

    auto runMteVerifySuite = [&](void* hostA, void* devHostA, void* hostB, void* devHostB, const char* label) {
        const uint64_t sizes[] = {64ULL, 4096ULL, 1ULL << 20, 64ULL << 20};
        bool allPass = true;
        for (int si = 0; si < 4; ++si) {
            uint64_t b = sizes[si];
            uint32_t tile = (b < 65536ULL) ? static_cast<uint32_t>(b) : 65536U;
            uint32_t blks = (b / tile >= 16ULL) ? 16U : static_cast<uint32_t>(b / tile);
            if (blks == 0) blks = 1;

            // H2D_E2E: CPU fill hostA -> MTE copy to hbmA -> NPU verify hbmA
            CpuFillPattern(hostA, b, 400 + si, devId);
            __atomic_thread_fence(__ATOMIC_RELEASE);
            launch_a5_mte_bw(blks, stream, devHostA, hbmA, devHostB, hbmB, timingDev, sinkDev, b, b, tile, 1, 2U, 0U);
            aclrtSynchronizeStream(stream);
            bool vH2D = VerifyHbmFromNpu(stream, hbmA, outDev, b, 400 + si, devId, "MTE_H2D_E2E");

            // D2H_E2E: NPU fill hbmA -> MTE copy to hostA -> CPU verify hostA directly (no aclrtMemcpy!)
            std::memset(hostA, 0xCC, b);
            launch_a5_verify_fill(16, stream, hbmA, outDev, b, 500 + si, devId, 0U);
            launch_a5_mte_bw(blks, stream, devHostA, hbmA, devHostB, hbmB, timingDev, sinkDev, b, b, tile, 1, 4U, 0U);
            aclrtSynchronizeStream(stream);
            bool vD2H = VerifyCpuRead(hostA, b, 500 + si, devId, "MTE_D2H_E2E");

            // BIDIR_SPLIT (when blks >= 2 or tile <= b)
            bool vBidir = true;
            if (b >= 64ULL) {
                uint32_t bTile = (b < 65536ULL) ? static_cast<uint32_t>(b) : 65536U;
                uint32_t bBlks = (b / bTile >= 16ULL) ? 16U : static_cast<uint32_t>((b / bTile) * 2ULL);
                if (bBlks < 2) bBlks = 2;
                CpuFillPattern(hostA, b, 600 + si, devId);
                std::memset(hostB, 0xDD, b);
                launch_a5_verify_fill(16, stream, hbmB, outDev, b, 700 + si, devId, 0U);
                __atomic_thread_fence(__ATOMIC_RELEASE);
                launch_a5_mte_bw(bBlks, stream, devHostA, hbmA, devHostB, hbmB, timingDev, sinkDev, b, b, bTile, 1, 5U, 0U);
                aclrtSynchronizeStream(stream);
                bool bh = VerifyHbmFromNpu(stream, hbmA, outDev, b, 600 + si, devId, "BIDIR_H2D");
                bool bd = VerifyCpuRead(hostB, b, 700 + si, devId, "BIDIR_D2H");
                vBidir = (bh && bd);
            }
            std::printf("  [%s] size=%llu B: H2D=%s D2H=%s BIDIR=%s\n",
                        label, (unsigned long long)b, vH2D ? "PASS" : "FAIL", vD2H ? "PASS" : "FAIL", vBidir ? "PASS" : "FAIL");
            if (!vH2D || !vD2H || !vBidir) allPass = false;
        }
        return allPass;
    };

    // B1: aclrtHostRegister(..., ACL_HOST_REGISTER_MAPPED, &devPtr) with THP (2MiB) and 4KiB
    for (bool useThp : {true, false}) {
        const char* tag = useThp ? "HostReg_MAPPED_THP" : "HostReg_MAPPED_4K";
        void* hA = AllocNumaHost(probeSz, localNuma, useThp);
        void* hB = AllocNumaHost(probeSz, localNuma, useThp);
        void* dA = nullptr; void* dB = nullptr;
        aclError rA = aclrtHostRegister(hA, probeSz, ACL_HOST_REGISTER_MAPPED, &dA);
        aclError rB = aclrtHostRegister(hB, probeSz, ACL_HOST_REGISTER_MAPPED, &dB);
        std::printf("[%s] retA=%d dA=%p retB=%d dB=%p\n", tag, (int)rA, dA, (int)rB, dB);
        if (rA == ACL_SUCCESS && rB == ACL_SUCCESS) {
            PrintPtrAttr(tag, dA);
            runMteVerifySuite(hA, dA, hB, dB, tag);
            aclrtSynchronizeStream(stream);
        }
        if (rA == ACL_SUCCESS) aclrtHostUnregister(hA);
        if (rB == ACL_SUCCESS) aclrtHostUnregister(hB);
        free(hA); free(hB);
    }

    // B2: aclrtHostRegisterV2(..., ACL_HOST_REG_MAPPED) + aclrtHostGetDevicePointer
    {
        void* hA = AllocNumaHost(probeSz, localNuma, true);
        void* hB = AllocNumaHost(probeSz, localNuma, true);
        void* dA = nullptr; void* dB = nullptr;
        aclError r1 = aclrtHostRegisterV2(hA, probeSz, ACL_HOST_REG_MAPPED);
        aclError r2 = aclrtHostRegisterV2(hB, probeSz, ACL_HOST_REG_MAPPED);
        aclError g1 = (r1 == ACL_SUCCESS) ? aclrtHostGetDevicePointer(hA, &dA, 0) : r1;
        aclError g2 = (r2 == ACL_SUCCESS) ? aclrtHostGetDevicePointer(hB, &dB, 0) : r2;
        std::printf("[HostRegV2_MAPPED] reg=(%d,%d) getDev=(%d,%d) dA=%p\n", (int)r1, (int)r2, (int)g1, (int)g2, dA);
        if (g1 == ACL_SUCCESS && g2 == ACL_SUCCESS) {
            PrintPtrAttr("HostRegV2_MAPPED", dA);
            runMteVerifySuite(hA, dA, hB, dB, "HostRegV2_MAPPED");
            aclrtSynchronizeStream(stream);
        }
        if (r1 == ACL_SUCCESS) aclrtHostUnregister(hA);
        if (r2 == ACL_SUCCESS) aclrtHostUnregister(hB);
        free(hA); free(hB);
    }

    // B3: VMM HOST_NUMA (ACL_MEM_HUGE and ACL_MEM_NORMAL)
    for (auto memAttr : {ACL_MEM_HUGE, ACL_MEM_NORMAL, ACL_DDR_MEM_HUGE}) {
        const char* tag = (memAttr == ACL_MEM_HUGE) ? "VMM_HostNuma_HUGE"
                        : (memAttr == ACL_MEM_NORMAL) ? "VMM_HostNuma_NORMAL"
                        : "VMM_HostNuma_DDR_HUGE";
        aclrtPhysicalMemProp prop{};
        prop.handleType = ACL_MEM_HANDLE_TYPE_NONE;
        prop.allocationType = ACL_MEM_ALLOCATION_TYPE_PINNED;
        prop.memAttr = memAttr;
        prop.location.type = ACL_MEM_LOCATION_TYPE_HOST_NUMA;
        prop.location.id = static_cast<uint32_t>(localNuma);
        size_t gran = 0;
        aclError rg = aclrtMemGetAllocationGranularity(&prop, ACL_RT_MEM_ALLOC_GRANULARITY_RECOMMENDED, &gran);
        size_t sz = (gran > 0) ? ((probeSz + gran - 1) / gran) * gran : probeSz;
        void* vA = nullptr; void* vB = nullptr;
        aclrtDrvMemHandle pA = nullptr, pB = nullptr;
        aclError r1 = aclrtReserveMemAddress(&vA, sz, gran, nullptr, 0);
        aclError r2 = (r1 == ACL_SUCCESS) ? aclrtMallocPhysical(&pA, sz, &prop, 0) : r1;
        aclError r3 = (r2 == ACL_SUCCESS) ? aclrtMapMem(vA, sz, 0, pA, 0) : r2;
        aclError r4 = (r3 == ACL_SUCCESS) ? aclrtReserveMemAddress(&vB, sz, gran, nullptr, 0) : r3;
        aclError r5 = (r4 == ACL_SUCCESS) ? aclrtMallocPhysical(&pB, sz, &prop, 0) : r4;
        aclError r6 = (r5 == ACL_SUCCESS) ? aclrtMapMem(vB, sz, 0, pB, 0) : r5;
        std::printf("[%s] gran=%zu rg=%d steps=(%d,%d,%d) vA=%p\n", tag, gran, (int)rg, (int)r1, (int)r2, (int)r3, vA);
        if (r6 == ACL_SUCCESS) {
            // Try SetAccess for both Host & Device just in case, or probe CPU access directly
            PrintPtrAttr(tag, vA);
            uint64_t rb = 0; int sig = 0;
            bool cpuOk = SafeCpuProbeRW(vA, rb, sig);
            std::printf("  [%s] CPU direct RW before SetAccess: ok=%d sig=%d\n", tag, (int)cpuOk, sig);
            if (!cpuOk) {
                aclrtMemAccessDesc descs[2]{};
                descs[0].location = {static_cast<uint32_t>(devId), ACL_MEM_LOCATION_TYPE_DEVICE};
                descs[0].flags = ACL_RT_MEM_ACCESS_FLAGS_READWRITE;
                descs[1].location = {static_cast<uint32_t>(localNuma), ACL_MEM_LOCATION_TYPE_HOST_NUMA};
                descs[1].flags = ACL_RT_MEM_ACCESS_FLAGS_READWRITE;
                aclError rsA = aclrtMemSetAccess(vA, sz, descs, 2);
                aclError rsB = aclrtMemSetAccess(vB, sz, descs, 2);
                cpuOk = SafeCpuProbeRW(vA, rb, sig);
                std::printf("  [%s] SetAccess=(%d,%d) CPU direct RW after: ok=%d sig=%d\n", tag, (int)rsA, (int)rsB, (int)cpuOk, sig);
            }
            if (cpuOk) {
                runMteVerifySuite(vA, vA, vB, vB, tag);
                aclrtSynchronizeStream(stream);
            }
        }
        if (r6 == ACL_SUCCESS) aclrtUnmapMem(vB);
        if (r5 == ACL_SUCCESS) aclrtFreePhysical(pB);
        if (r4 == ACL_SUCCESS) aclrtReleaseMemAddress(vB);
        if (r3 == ACL_SUCCESS) aclrtUnmapMem(vA);
        if (r2 == ACL_SUCCESS) aclrtFreePhysical(pA);
        if (r1 == ACL_SUCCESS) aclrtReleaseMemAddress(vA);
    }

    // B4: aclrtMallocHost + aclrtHostGetDevicePointer
    {
        void* hA = nullptr; void* dA = nullptr;
        aclError r1 = aclrtMallocHost(&hA, 4ULL << 20);
        aclError r2 = (r1 == ACL_SUCCESS) ? aclrtHostGetDevicePointer(hA, &dA, 0) : r1;
        std::printf("[aclrtMallocHost+GetDevPtr] malloc=%d getDev=%d hA=%p dA=%p\n", (int)r1, (int)r2, hA, dA);
        if (r1 == ACL_SUCCESS) aclrtFreeHost(hA);
    }

    // 4. Calibrate GetSystemCycle() cycles_per_us against aclrtEventElapsedTime (>= 15 ms workload)
    std::printf("\n--- [SECTION C] GetSystemCycle() Calibration (>= 15 ms) ---\n");
    {
        void* hCal = AllocNumaHost(probeSz, localNuma, true);
        void* dCal = nullptr;
        aclrtHostRegister(hCal, probeSz, ACL_HOST_REGISTER_MAPPED, &dCal);
        aclrtEvent evStart = nullptr, evStop = nullptr;
        aclrtCreateEvent(&evStart);
        aclrtCreateEvent(&evStop);

        // Warmup
        launch_a5_mte_bw(16, stream, dCal, hbmA, dCal, hbmB, timingDev, sinkDev, probeSz, probeSz, 65536U, 2, 4U, 0U);
        aclrtSynchronizeStream(stream);

        // Calibrate over 5 trials with loops chosen to exceed 15 ms
        std::vector<double> ratios;
        uint32_t calLoops = 16;
        for (int tr = 0; tr < 5; ++tr) {
            aclrtRecordEvent(evStart, stream);
            launch_a5_mte_bw(16, stream, dCal, hbmA, dCal, hbmB, timingDev, sinkDev, probeSz, probeSz, 65536U, calLoops, 4U, 0U);
            aclrtRecordEvent(evStop, stream);
            aclrtSynchronizeStream(stream);
            float ms = 0.0f;
            aclrtEventElapsedTime(&ms, evStart, evStop);
            if (tr == 0 && ms < 15.0f && ms > 0.1f) {
                calLoops = static_cast<uint32_t>(calLoops * (25.0f / ms)) + 1U;
                --tr;
                continue;
            }
            uint64_t tHost[32]{};
            aclrtMemcpy(tHost, sizeof(tHost), timingDev, sizeof(tHost), ACL_MEMCPY_DEVICE_TO_HOST);
            uint64_t minS = tHost[0], maxE = tHost[1];
            for (int b = 1; b < 16; ++b) {
                if (tHost[b * 2] < minS) minS = tHost[b * 2];
                if (tHost[b * 2 + 1] > maxE) maxE = tHost[b * 2 + 1];
            }
            double cyc = static_cast<double>(maxE - minS);
            double cpu_ratio = cyc / (static_cast<double>(ms) * 1000.0);
            ratios.push_back(cpu_ratio);
            std::printf("  [CAL trial %d] loops=%u event_ms=%.3f delta_cycles=%.0f cycles_per_us=%.4f\n",
                        tr, calLoops, ms, cyc, cpu_ratio);
        }
        std::sort(ratios.begin(), ratios.end());
        double med = ratios[ratios.size() / 2];
        std::printf("[CAL_RESULT] median_cycles_per_us=%.4f (approx %.2f MHz)\n", med, med);

        aclrtDestroyEvent(evStart);
        aclrtDestroyEvent(evStop);
        aclrtSynchronizeStream(stream);
        aclrtHostUnregister(hCal);
        free(hCal);
    }

    aclrtFree(sinkDev);
    aclrtFree(timingDev);
    aclrtFree(hbmB);
    aclrtFree(hbmA);
    aclrtFree(outDev);
    aclrtDestroyStream(stream);
    aclrtResetDevice(devId);
    aclFinalize();

    std::printf("\n[P0_SUMMARY] vmmNoAccHostNuma=%d vmmNoAccHost0=%d vmmMapHostNuma=%d vmmMapHost0=%d\n",
                (int)vmmNoAccHostNuma, (int)vmmNoAccHost0, (int)vmmMapHostNuma, (int)vmmMapHost0);
    return 0;
}
