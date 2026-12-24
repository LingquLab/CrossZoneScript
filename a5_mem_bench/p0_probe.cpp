#include "a5_mte_kernel.h"
#include <acl/acl.h>
#include <acl/acl_rt.h>

#include <algorithm>
#include <atomic>
#include <csignal>
#include <csetjmp>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <numa.h>
#include <numaif.h>
#include <pthread.h>
#include <sched.h>
#include <sys/mman.h>
#include <thread>
#include <unistd.h>
#include <vector>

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

static inline void CpuStreamWriteStnp(void* dst, const void* src, size_t bytes)
{
    auto* d = static_cast<uint8_t*>(dst);
    const auto* s = static_cast<const uint8_t*>(src);
    size_t off = 0;
    for (; off + 64 <= bytes; off += 64) {
        uint64_t r0, r1, r2, r3, r4, r5, r6, r7;
        asm volatile(
            "ldp %0, %1, [%8, #0]\n\t"
            "ldp %2, %3, [%8, #16]\n\t"
            "ldp %4, %5, [%8, #32]\n\t"
            "ldp %6, %7, [%8, #48]\n\t"
            "stnp %0, %1, [%9, #0]\n\t"
            "stnp %2, %3, [%9, #16]\n\t"
            "stnp %4, %5, [%9, #32]\n\t"
            "stnp %6, %7, [%9, #48]\n\t"
            : "=&r"(r0), "=&r"(r1), "=&r"(r2), "=&r"(r3),
              "=&r"(r4), "=&r"(r5), "=&r"(r6), "=&r"(r7)
            : "r"(s + off), "r"(d + off)
            : "memory");
    }
    if (off < bytes) std::memcpy(d + off, s + off, bytes - off);
    asm volatile("dsb sy" ::: "memory");
}

static inline void CpuStreamWriteStp(void* dst, const void* src, size_t bytes)
{
    auto* d = static_cast<uint8_t*>(dst);
    const auto* s = static_cast<const uint8_t*>(src);
    size_t off = 0;
    for (; off + 64 <= bytes; off += 64) {
        uint64_t r0, r1, r2, r3, r4, r5, r6, r7;
        asm volatile(
            "ldp %0, %1, [%8, #0]\n\t"
            "ldp %2, %3, [%8, #16]\n\t"
            "ldp %4, %5, [%8, #32]\n\t"
            "ldp %6, %7, [%8, #48]\n\t"
            "stp %0, %1, [%9, #0]\n\t"
            "stp %2, %3, [%9, #16]\n\t"
            "stp %4, %5, [%9, #32]\n\t"
            "stp %6, %7, [%9, #48]\n\t"
            : "=&r"(r0), "=&r"(r1), "=&r"(r2), "=&r"(r3),
              "=&r"(r4), "=&r"(r5), "=&r"(r6), "=&r"(r7)
            : "r"(s + off), "r"(d + off)
            : "memory");
    }
    if (off < bytes) std::memcpy(d + off, s + off, bytes - off);
    asm volatile("dsb sy" ::: "memory");
}

static bool VerifyHbmFromNpu(aclrtStream stream, void* buf, void* outDev, uint64_t bytes, uint64_t roundId, uint64_t devId, const char* label)
{
    constexpr uint32_t kBlks = 16;
    launch_a5_verify_fill(kBlks, stream, buf, outDev, bytes, roundId, devId, 1U);
    aclError r = aclrtSynchronizeStream(stream);
    if (r != ACL_SUCCESS) {
        const char* msg = aclGetRecentErrMsg();
        std::printf("  [VERIFY %s] sync failed ret=%d err=%.200s\n", label, (int)r, msg ? msg : "");
        return false;
    }
    uint64_t hostOut[kBlks * 16]{};
    aclrtMemcpy(hostOut, sizeof(hostOut), outDev, sizeof(hostOut), ACL_MEMCPY_DEVICE_TO_HOST);
    uint64_t totalBad = 0;
    for (uint32_t b = 0; b < kBlks; ++b) totalBad += hostOut[b * 16 + 0];
    if (totalBad != 0) {
        for (uint32_t b = 0; b < kBlks; ++b) {
            if (hostOut[b * 16 + 0] != 0) {
                std::printf("  [VERIFY %s] FAIL blk=%u bad=%llu idx=%llu got=0x%llx exp=0x%llx\n",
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
            std::printf("  [CPU_VERIFY %s] FAIL word=%llu got=0x%llx exp=0x%llx\n",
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
    for (uint64_t i = 0; i < n; ++i) p[i] = ExpectedWord(roundId, devId, i);
    asm volatile("dsb sy" ::: "memory");
}

static void* AllocNumaHost(size_t bytes, int numaId, bool useThp)
{
    void* p = nullptr;
    if (posix_memalign(&p, 2ULL << 20, bytes) != 0 || !p) return nullptr;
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
    int baseCpu = localNuma * 48;
    std::printf("=== P0-v3 Clean Gate Verification & Preliminary BW (devId=%d, localNuma=%d) ===\n", devId, localNuma);

    numa_run_on_node(localNuma);
    aclInit(nullptr);
    aclrtSetDevice(devId);
    aclrtStream stream = nullptr;
    aclrtCreateStream(&stream);

    // Query device attributes (form factor, vector core count, host-dev connect type)
    for (int attr = 0; attr < 40; ++attr) {
        int64_t val = -1;
        aclError r = aclrtGetDeviceInfo(devId, static_cast<aclrtDevAttr>(attr), &val);
        if (r == ACL_SUCCESS) {
            std::printf("  [DevAttr %2d] val=%lld\n", attr, (long long)val);
        }
    }

    void* outDev = nullptr;
    void* timingDev = nullptr;
    void* sinkDev = nullptr;
    aclrtMalloc(&outDev, 16384, ACL_MEM_MALLOC_HUGE_FIRST);
    aclrtMalloc(&timingDev, 16384, ACL_MEM_MALLOC_HUGE_FIRST);
    aclrtMalloc(&sinkDev, 16384, ACL_MEM_MALLOC_HUGE_FIRST);

    const size_t sz64 = 64ULL << 20;
    const size_t sz256 = 256ULL << 20;

    // 1. Clean CPU Direct MEM to Device HBM (VMM MapMem + SetAccess HOST only)
    std::printf("\n--- [1] Clean CPU Direct MEM to HBM (VMM MapMem + SetAccess HOST) ---\n");
    {
        aclrtPhysicalMemProp prop{};
        prop.handleType = ACL_MEM_HANDLE_TYPE_NONE;
        prop.allocationType = ACL_MEM_ALLOCATION_TYPE_PINNED;
        prop.memAttr = ACL_HBM_MEM_HUGE;
        prop.location = {(uint32_t)devId, ACL_MEM_LOCATION_TYPE_DEVICE};

        void* vp = nullptr;
        aclrtDrvMemHandle h = nullptr;
        aclError r1 = aclrtReserveMemAddress(&vp, sz256, 0, nullptr, 0);
        aclError r2 = aclrtMallocPhysical(&h, sz256, &prop, 0);
        aclError r3 = aclrtMapMem(vp, sz256, 0, h, 0);
        aclrtMemAccessDesc hostDesc{};
        hostDesc.location = {0, ACL_MEM_LOCATION_TYPE_HOST};
        hostDesc.flags = ACL_RT_MEM_ACCESS_FLAGS_READWRITE;
        aclError r4 = aclrtMemSetAccess(vp, sz256, &hostDesc, 1);
        aclrtPtrAttributes pa{};
        aclrtPointerGetAttributes(vp, &pa);
        std::printf("[VMM_HBM_256M] res=%d phy=%d map=%d setHost=%d loc=(%d,%u) page=%u\n",
                    (int)r1, (int)r2, (int)r3, (int)r4, (int)pa.location.type, pa.location.id, pa.pageSize);

        if (r4 == ACL_SUCCESS) {
            const uint64_t sizes[] = {64ULL, 4096ULL, 1ULL << 20, 64ULL << 20};
            for (int si = 0; si < 4; ++si) {
                uint64_t b = sizes[si];
                CpuFillPattern(vp, b, 100 + si, devId);
                bool v1 = VerifyHbmFromNpu(stream, vp, outDev, b, 100 + si, devId, "VMM_CPU->HBM");
                launch_a5_verify_fill(16, stream, vp, outDev, b, 200 + si, devId, 0U);
                aclrtSynchronizeStream(stream);
                bool v2 = VerifyCpuRead(vp, b, 200 + si, devId, "VMM_HBM->CPU");
                std::printf("  [VMM_CPU_HBM] size=%llu B: CPU->NPU=%s NPU->CPU=%s\n",
                            (unsigned long long)b, v1 ? "PASS" : "FAIL", v2 ? "PASS" : "FAIL");
            }

            // Quick multi-thread CPU H2D (memcpy / stp / stnp) sanity BW on 256 MiB!
            void* srcHost = AllocNumaHost(sz256, localNuma, true);
            std::memset(srcHost, 0x5A, sz256);
            for (int mode = 0; mode < 3; ++mode) {
                const char* mname = (mode == 0) ? "memcpy" : (mode == 1 ? "stp" : "stnp");
                for (int nthr : {1, 8, 16, 32}) {
                    pthread_barrier_t bar;
                    pthread_barrier_init(&bar, nullptr, nthr);
                    double elapsedMs = 0.0;
                    std::vector<std::thread> ts;
                    size_t chunk = (sz256 / nthr) & ~63ULL;
                    for (int t = 0; t < nthr; ++t) {
                        ts.emplace_back([&, t]() {
                            cpu_set_t cs; CPU_ZERO(&cs); CPU_SET(baseCpu + t, &cs);
                            pthread_setaffinity_np(pthread_self(), sizeof(cs), &cs);
                            void* d = static_cast<uint8_t*>(vp) + t * chunk;
                            const void* s = static_cast<const uint8_t*>(srcHost) + t * chunk;
                            // warmup
                            pthread_barrier_wait(&bar);
                            if (mode == 0) { std::memcpy(d, s, chunk); asm volatile("dsb sy":::"memory"); }
                            else if (mode == 1) CpuStreamWriteStp(d, s, chunk);
                            else CpuStreamWriteStnp(d, s, chunk);
                            pthread_barrier_wait(&bar);
                            double t0 = NowMs();
                            if (mode == 0) { std::memcpy(d, s, chunk); asm volatile("dsb sy":::"memory"); }
                            else if (mode == 1) CpuStreamWriteStp(d, s, chunk);
                            else CpuStreamWriteStnp(d, s, chunk);
                            pthread_barrier_wait(&bar);
                            if (t == 0) elapsedMs = NowMs() - t0;
                        });
                    }
                    for (auto& th : ts) th.join();
                    pthread_barrier_destroy(&bar);
                    std::printf("  [CPU_H2D_256M %s thr=%2d] ms=%.3f bw=%.2f GB/s\n",
                                mname, nthr, elapsedMs, (double)(chunk * nthr) / (elapsedMs * 1e6));
                }
            }
            free(srcHost);
        }
        aclrtSynchronizeStream(stream);
        aclrtUnmapMem(vp);
        aclrtFreePhysical(h);
        aclrtReleaseMemAddress(vp);
    }

    // 2. Clean VMM Host-NUMA + SetAccess(DEVICE) for NPU MTE!
    std::printf("\n--- [2] Clean VMM Host-NUMA + SetAccess(DEVICE) ---\n");
    void* hbmA = nullptr; void* hbmB = nullptr;
    aclrtMalloc(&hbmA, sz64, ACL_MEM_MALLOC_HUGE_FIRST);
    aclrtMalloc(&hbmB, sz64, ACL_MEM_MALLOC_HUGE_FIRST);

    for (auto attr : {ACL_MEM_HUGE, ACL_MEM_NORMAL}) {
        const char* tag = (attr == ACL_MEM_HUGE) ? "VMM_HostNuma_HUGE" : "VMM_HostNuma_NORMAL";
        aclrtPhysicalMemProp prop{};
        prop.handleType = ACL_MEM_HANDLE_TYPE_NONE;
        prop.allocationType = ACL_MEM_ALLOCATION_TYPE_PINNED;
        prop.memAttr = attr;
        prop.location = {(uint32_t)localNuma, ACL_MEM_LOCATION_TYPE_HOST_NUMA};
        void* vp = nullptr; aclrtDrvMemHandle ph = nullptr;
        aclError r1 = aclrtReserveMemAddress(&vp, sz64, 0, nullptr, 0);
        aclError r2 = aclrtMallocPhysical(&ph, sz64, &prop, 0);
        aclError r3 = aclrtMapMem(vp, sz64, 0, ph, 0);
        aclrtMemAccessDesc devDesc{};
        devDesc.location = {(uint32_t)devId, ACL_MEM_LOCATION_TYPE_DEVICE};
        devDesc.flags = ACL_RT_MEM_ACCESS_FLAGS_READWRITE;
        aclError r4 = aclrtMemSetAccess(vp, sz64, &devDesc, 1);
        aclrtPtrAttributes pa{};
        aclrtPointerGetAttributes(vp, &pa);
        std::printf("[%s] res=%d phy=%d map=%d setDev=%d loc=(%d,%u) page=%u\n",
                    tag, (int)r1, (int)r2, (int)r3, (int)r4, (int)pa.location.type, pa.location.id, pa.pageSize);
        if (r4 == ACL_SUCCESS) {
            const uint64_t sizes[] = {64ULL, 4096ULL, 1ULL << 20, 64ULL << 20};
            for (int si = 0; si < 4; ++si) {
                uint64_t b = sizes[si];
                uint32_t tile = (b < 65536ULL) ? (uint32_t)b : 65536U;
                uint32_t blks = std::max(1U, std::min(16U, (uint32_t)(b / tile)));
                CpuFillPattern(vp, b, 810 + si, devId);
                __atomic_thread_fence(__ATOMIC_RELEASE);
                launch_a5_mte_bw(blks, stream, vp, hbmA, vp, hbmB, timingDev, sinkDev, b, b, tile, 1, 2U, 0U);
                aclrtSynchronizeStream(stream);
                bool vh = VerifyHbmFromNpu(stream, hbmA, outDev, b, 810 + si, devId, "VMM_HN_H2D");
                std::memset(vp, 0xCC, b);
                launch_a5_verify_fill(16, stream, hbmA, outDev, b, 820 + si, devId, 0U);
                launch_a5_mte_bw(blks, stream, vp, hbmA, vp, hbmB, timingDev, sinkDev, b, b, tile, 1, 4U, 0U);
                aclrtSynchronizeStream(stream);
                bool vd = VerifyCpuRead(vp, b, 820 + si, devId, "VMM_HN_D2H");
                std::printf("  [%s] size=%llu B: MTE_H2D=%s MTE_D2H=%s\n",
                            tag, (unsigned long long)b, vh ? "PASS" : "FAIL", vd ? "PASS" : "FAIL");
            }
            // Quick BW check on VMM_HostNuma
            aclrtEvent evS = nullptr, evE = nullptr;
            aclrtCreateEvent(&evS); aclrtCreateEvent(&evE);
            for (uint32_t md : {2U, 4U}) {
                launch_a5_mte_bw(16, stream, vp, hbmA, vp, hbmB, timingDev, sinkDev, sz64, sz64, 65536U, 1, md, 0U);
                aclrtSynchronizeStream(stream);
                aclrtRecordEvent(evS, stream);
                launch_a5_mte_bw(16, stream, vp, hbmA, vp, hbmB, timingDev, sinkDev, sz64, sz64, 65536U, 4, md, 0U);
                aclrtRecordEvent(evE, stream);
                aclrtSynchronizeStream(stream);
                float ms = 0.0f; aclrtEventElapsedTime(&ms, evS, evE);
                std::printf("  [%s] MTE_%s 4x64MiB (16 AIV): ev_ms=%.3f bw=%.2f GB/s\n",
                            tag, md == 2U ? "H2D_E2E" : "D2H_E2E", ms, (4.0 * sz64) / (ms * 1e6));
            }
            aclrtDestroyEvent(evS); aclrtDestroyEvent(evE);
        }
        aclrtSynchronizeStream(stream);
        aclrtUnmapMem(vp);
        aclrtFreePhysical(ph);
        aclrtReleaseMemAddress(vp);
    }

    aclrtFree(hbmB); aclrtFree(hbmA);
    aclrtFree(sinkDev); aclrtFree(timingDev); aclrtFree(outDev);
    aclrtDestroyStream(stream);
    aclrtResetDevice(devId);
    aclFinalize();
    return 0;
}
