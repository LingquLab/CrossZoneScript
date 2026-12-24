#include "a5_mte_kernel.h"
#include <acl/acl.h>
#include <acl/acl_rt.h>

#include <algorithm>
#include <atomic>
#include <cmath>
#include <csetjmp>
#include <csignal>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <fcntl.h>
#include <fstream>
#include <numa.h>
#include <numaif.h>
#include <numeric>
#include <pthread.h>
#include <random>
#include <sched.h>
#include <sstream>
#include <string>
#include <sys/mman.h>
#include <thread>
#include <unistd.h>
#include <vector>

static constexpr double kCyclesPerUs = 1000.0; // Verified by P0 calibration (999.2-999.5 cycles/us)
static constexpr int kWarmup = 5;
static constexpr int kMeasured = 20;

static double NowUs()
{
    struct timespec ts{};
    clock_gettime(CLOCK_MONOTONIC_RAW, &ts);
    return ts.tv_sec * 1e6 + ts.tv_nsec * 1e-3;
}

static int AffinityNumaForNpu(int devId)
{
    // Verified by npu-smi info -t topo: NPU 0,1,6,7 -> CPU 144-191 (NUMA 3); NPU 2,3,4,5 -> CPU 48-95 (NUMA 1)
    return (devId == 0 || devId == 1 || devId == 6 || devId == 7) ? 3 : 1;
}

static std::vector<int> BuildCpuList(int primaryNuma, int count)
{
    std::vector<int> order;
    // Same-socket peer NUMA first if count > 48
    int peer = (primaryNuma == 3) ? 2 : (primaryNuma == 2 ? 3 : (primaryNuma == 1 ? 0 : 1));
    int numas[4] = {primaryNuma, peer, (primaryNuma < 2 ? 3 : 1), (primaryNuma < 2 ? 2 : 0)};
    for (int ni = 0; ni < 4; ++ni) {
        int base = numas[ni] * 48;
        for (int c = 0; c < 48 && (int)order.size() < count; ++c) {
            order.push_back(base + c);
        }
    }
    return order;
}

static void PinThreadToCpu(int cpu)
{
    cpu_set_t cs;
    CPU_ZERO(&cs);
    CPU_SET(cpu, &cs);
    pthread_setaffinity_np(pthread_self(), sizeof(cs), &cs);
}

static void* AllocNumaHost(size_t bytes, int numaId, bool useThp, bool* usedMmap = nullptr)
{
    size_t aligned = ((bytes + (2ULL << 20) - 1) / (2ULL << 20)) * (2ULL << 20);
    if (aligned == 0) aligned = 2ULL << 20;
    // Use mmap + MADV_HUGEPAGE (2MiB aligned via over-alloc if needed) so THP actually materializes in smaps
    size_t mapLen = aligned + (2ULL << 20);
    void* raw = mmap(nullptr, mapLen, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (raw == MAP_FAILED) {
        std::fprintf(stderr, "mmap(%zu) failed\n", mapLen);
        std::exit(2);
    }
    uintptr_t rAddr = reinterpret_cast<uintptr_t>(raw);
    uintptr_t alignedAddr = (rAddr + (2ULL << 20) - 1) & ~((2ULL << 20) - 1);
    size_t headTrim = alignedAddr - rAddr;
    size_t tailTrim = mapLen - headTrim - aligned;
    if (headTrim > 0) munmap(raw, headTrim);
    if (tailTrim > 0) munmap(reinterpret_cast<void*>(alignedAddr + aligned), tailTrim);
    void* p = reinterpret_cast<void*>(alignedAddr);
    madvise(p, aligned, useThp ? MADV_HUGEPAGE : MADV_NOHUGEPAGE);
    if (numaId >= 0) {
        unsigned long mask = 1UL << numaId;
        mbind(p, aligned, MPOL_BIND, &mask, 64, MPOL_MF_STRICT | MPOL_MF_MOVE);
    }
    std::memset(p, 0x3C, aligned);
    if (usedMmap) *usedMmap = true;
    return p;
}

static void FreeNumaHost(void* p, size_t bytes)
{
    if (!p) return;
    size_t aligned = ((bytes + (2ULL << 20) - 1) / (2ULL << 20)) * (2ULL << 20);
    if (aligned == 0) aligned = 2ULL << 20;
    munmap(p, aligned);
}

static size_t CheckSmapsAnonHugeKB(const void* ptr)
{
    uintptr_t addr = reinterpret_cast<uintptr_t>(ptr);
    std::ifstream f("/proc/self/smaps");
    std::string line;
    bool inVma = false;
    while (std::getline(f, line)) {
        if (line.find('-') != std::string::npos && line.find(' ') != std::string::npos && line[0] != ' ') {
            unsigned long long s = 0, e = 0;
            if (std::sscanf(line.c_str(), "%llx-%llx", &s, &e) == 2) {
                inVma = (addr >= s && addr < e);
            }
        } else if (inVma && line.rfind("AnonHugePages:", 0) == 0) {
            unsigned long long kb = 0;
            std::sscanf(line.c_str() + 14, "%llu", &kb);
            return static_cast<size_t>(kb);
        }
    }
    return 0;
}

struct VmmHbmBuf {
    void* ptr = nullptr;
    aclrtDrvMemHandle handle = nullptr;
    size_t size = 0;
    uint32_t pageSize = 0;

    bool Alloc(int devId, size_t reqBytes, aclrtMemAttr attr = ACL_HBM_MEM_HUGE)
    {
        aclrtPhysicalMemProp prop{};
        prop.handleType = ACL_MEM_HANDLE_TYPE_NONE;
        prop.allocationType = ACL_MEM_ALLOCATION_TYPE_PINNED;
        prop.memAttr = attr;
        prop.location = {static_cast<uint32_t>(devId), ACL_MEM_LOCATION_TYPE_DEVICE};
        size_t gran = 0;
        aclrtMemGetAllocationGranularity(&prop, ACL_RT_MEM_ALLOC_GRANULARITY_RECOMMENDED, &gran);
        if (gran == 0) gran = 2ULL << 20;
        size = ((reqBytes + gran - 1) / gran) * gran;
        if (aclrtReserveMemAddress(&ptr, size, 0, nullptr, 0) != ACL_SUCCESS) return false;
        if (aclrtMallocPhysical(&handle, size, &prop, 0) != ACL_SUCCESS) {
            aclrtReleaseMemAddress(ptr); ptr = nullptr; return false;
        }
        if (aclrtMapMem(ptr, size, 0, handle, 0) != ACL_SUCCESS) {
            aclrtFreePhysical(handle); aclrtReleaseMemAddress(ptr); ptr = nullptr; handle = nullptr; return false;
        }
        aclrtMemAccessDesc hostDesc{};
        hostDesc.location = {0, ACL_MEM_LOCATION_TYPE_HOST};
        hostDesc.flags = ACL_RT_MEM_ACCESS_FLAGS_READWRITE;
        if (aclrtMemSetAccess(ptr, size, &hostDesc, 1) != ACL_SUCCESS) {
            aclrtUnmapMem(ptr); aclrtFreePhysical(handle); aclrtReleaseMemAddress(ptr);
            ptr = nullptr; handle = nullptr; return false;
        }
        aclrtPtrAttributes pa{};
        if (aclrtPointerGetAttributes(ptr, &pa) == ACL_SUCCESS) pageSize = pa.pageSize;
        return true;
    }

    void Free()
    {
        if (ptr) {
            aclrtUnmapMem(ptr);
            aclrtFreePhysical(handle);
            aclrtReleaseMemAddress(ptr);
            ptr = nullptr; handle = nullptr; size = 0;
        }
    }
};

// ARM64 CPU MEM kernels
static inline void CpuCopyMemcpy(void* dst, const void* src, size_t bytes)
{
    std::memcpy(dst, src, bytes);
    asm volatile("dsb sy" ::: "memory");
}

static inline void CpuWriteStp(void* dst, const void* src, size_t bytes)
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

static inline void CpuWriteStnp(void* dst, const void* src, size_t bytes)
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
    for (; off + 16 <= bytes; off += 16) {
        uint64_t r0, r1;
        asm volatile(
            "ldp %0, %1, [%2, #0]\n\t"
            "stnp %0, %1, [%3, #0]\n\t"
            : "=&r"(r0), "=&r"(r1)
            : "r"(s + off), "r"(d + off)
            : "memory");
    }
    if (off < bytes) std::memcpy(d + off, s + off, bytes - off);
    asm volatile("dsb sy" ::: "memory");
}

static inline void CpuWriteStnpSimd(void* dst, const void* src, size_t bytes)
{
    auto* d = static_cast<uint8_t*>(dst);
    const auto* s = static_cast<const uint8_t*>(src);
    size_t off = 0;
    for (; off + 64 <= bytes; off += 64) {
        asm volatile(
            "ldp q0, q1, [%0, #0]\n\t"
            "ldp q2, q3, [%0, #32]\n\t"
            "stnp q0, q1, [%1, #0]\n\t"
            "stnp q2, q3, [%1, #32]\n\t"
            :
            : "r"(s + off), "r"(d + off)
            : "v0", "v1", "v2", "v3", "memory");
    }
    if (off < bytes) std::memcpy(d + off, s + off, bytes - off);
    asm volatile("dsb sy" ::: "memory");
}

static inline void CpuReadLdnp(void* dst, const void* src, size_t bytes)
{
    auto* d = static_cast<uint8_t*>(dst);
    const auto* s = static_cast<const uint8_t*>(src);
    size_t off = 0;
    for (; off + 64 <= bytes; off += 64) {
        uint64_t r0, r1, r2, r3, r4, r5, r6, r7;
        asm volatile(
            "ldnp %0, %1, [%8, #0]\n\t"
            "ldnp %2, %3, [%8, #16]\n\t"
            "ldnp %4, %5, [%8, #32]\n\t"
            "ldnp %6, %7, [%8, #48]\n\t"
            "stp %0, %1, [%9, #0]\n\t"
            "stp %2, %3, [%9, #16]\n\t"
            "stp %4, %5, [%9, #32]\n\t"
            "stp %6, %7, [%9, #48]\n\t"
            : "=&r"(r0), "=&r"(r1), "=&r"(r2), "=&r"(r3),
              "=&r"(r4), "=&r"(r5), "=&r"(r6), "=&r"(r7)
            : "r"(s + off), "r"(d + off)
            : "memory");
    }
    for (; off + 16 <= bytes; off += 16) {
        uint64_t r0, r1;
        asm volatile(
            "ldnp %0, %1, [%2, #0]\n\t"
            "stp %0, %1, [%3, #0]\n\t"
            : "=&r"(r0), "=&r"(r1)
            : "r"(s + off), "r"(d + off)
            : "memory");
    }
    if (off < bytes) std::memcpy(d + off, s + off, bytes - off);
    asm volatile("dsb sy" ::: "memory");
}

static inline void CpuReadLdnpSimd(void* dst, const void* src, size_t bytes)
{
    auto* d = static_cast<uint8_t*>(dst);
    const auto* s = static_cast<const uint8_t*>(src);
    size_t off = 0;
    for (; off + 64 <= bytes; off += 64) {
        asm volatile(
            "ldnp q0, q1, [%0, #0]\n\t"
            "ldnp q2, q3, [%0, #32]\n\t"
            "stp q0, q1, [%1, #0]\n\t"
            "stp q2, q3, [%1, #32]\n\t"
            :
            : "r"(s + off), "r"(d + off)
            : "v0", "v1", "v2", "v3", "memory");
    }
    if (off < bytes) std::memcpy(d + off, s + off, bytes - off);
    asm volatile("dsb sy" ::: "memory");
}

struct Stats {
    double med = 0, mn = 0, mx = 0, p5 = 0, p95 = 0;
};

static Stats ComputeStats(std::vector<double> v)
{
    Stats s{};
    if (v.empty()) return s;
    std::sort(v.begin(), v.end());
    size_t n = v.size();
    s.mn = v.front();
    s.mx = v.back();
    s.med = (n & 1) ? v[n / 2] : 0.5 * (v[n / 2 - 1] + v[n / 2]);
    auto pct = [&](double q) {
        double idx = q * (n - 1);
        size_t lo = static_cast<size_t>(std::floor(idx));
        size_t hi = static_cast<size_t>(std::ceil(idx));
        return v[lo] + (idx - lo) * (v[hi] - v[lo]);
    };
    s.p5 = pct(0.05);
    s.p95 = pct(0.95);
    return s;
}

class CsvWriter {
public:
    explicit CsvWriter(const std::string& path) : f_(path)
    {
        f_ << "suite,case_name,mode,dev_id,numa_id,page_type,payload_bytes,tile_or_row_bytes,threads_or_aiv,double_buf,loops,sample_idx,"
              "dev_us,ev_us,wall_us,bw_dev_gbps,bw_ev_gbps,h2d_gbps,d2h_gbps,extra\n";
    }
    void Row(const std::string& suite, const std::string& cname, const std::string& mode,
             int devId, int numaId, const std::string& pageType, uint64_t payload, uint32_t tile,
             int workers, int dblBuf, uint32_t loops, int sampleIdx,
             double devUs, double evUs, double wallUs,
             double bwDev, double bwEv, double h2dGbps, double d2hGbps, const std::string& extra = "")
    {
        f_ << suite << "," << cname << "," << mode << "," << devId << "," << numaId << "," << pageType << ","
           << payload << "," << tile << "," << workers << "," << dblBuf << "," << loops << "," << sampleIdx << ","
           << devUs << "," << evUs << "," << wallUs << ","
           << bwDev << "," << bwEv << "," << h2dGbps << "," << d2hGbps << "," << extra << "\n";
    }
    void Flush() { f_.flush(); }
private:
    std::ofstream f_;
};

// Multi-thread CPU BW runner (supports H2D, D2H, BIDIR, Cold slide or Warm reuse)
enum CpuOp { CPU_OP_H2D_MEMCPY, CPU_OP_H2D_STP, CPU_OP_H2D_STNP, CPU_OP_H2D_STNP_SIMD, CPU_OP_D2H_MEMCPY, CPU_OP_D2H_LDNP, CPU_OP_D2H_LDNP_SIMD, CPU_OP_BIDIR };

static void RunCpuBwCase(
    CsvWriter& csv, const std::string& suite, const std::string& cname, CpuOp op,
    void* hostA, void* hbmA, void* hostB, void* hbmB,
    size_t payloadBytes, size_t poolBytes, uint32_t loops,
    int nthr, const std::vector<int>& cpus,
    int devId, int numaId, const std::string& pageType, const std::string& extra = "")
{
    int actualThr = nthr;
    if (op == CPU_OP_BIDIR && actualThr < 2) actualThr = 2;
    size_t numSlides = (poolBytes >= payloadBytes && payloadBytes > 0) ? (poolBytes / payloadBytes) : 1;

    pthread_barrier_t barStart, barEnd;
    pthread_barrier_init(&barStart, nullptr, actualThr);
    pthread_barrier_init(&barEnd, nullptr, actualThr);

    std::vector<double> wallSamples(kMeasured, 0.0);
    std::vector<double> h2dUsSamples(kMeasured, 0.0);
    std::vector<double> d2hUsSamples(kMeasured, 0.0);
    std::vector<double> thrUs(actualThr, 0.0);

    auto doCopy = [&](int kind, void* dst, const void* src, size_t len) {
        if (kind == CPU_OP_H2D_MEMCPY || kind == CPU_OP_D2H_MEMCPY) CpuCopyMemcpy(dst, src, len);
        else if (kind == CPU_OP_H2D_STP) CpuWriteStp(dst, src, len);
        else if (kind == CPU_OP_H2D_STNP) CpuWriteStnp(dst, src, len);
        else if (kind == CPU_OP_H2D_STNP_SIMD) CpuWriteStnpSimd(dst, src, len);
        else if (kind == CPU_OP_D2H_LDNP) CpuReadLdnp(dst, src, len);
        else if (kind == CPU_OP_D2H_LDNP_SIMD) CpuReadLdnpSimd(dst, src, len);
    };

    std::vector<std::thread> threads;
    threads.reserve(actualThr);
    for (int t = 0; t < actualThr; ++t) {
        threads.emplace_back([&, t]() {
            PinThreadToCpu(cpus[t % cpus.size()]);
            int role = 0; // 0 = single dir, 1 = bidir H2D, 2 = bidir D2H
            int groupRank = t, groupSize = actualThr;
            if (op == CPU_OP_BIDIR) {
                role = (t % 2 == 0) ? 1 : 2;
                groupRank = t / 2;
                groupSize = (role == 1) ? ((actualThr + 1) / 2) : (actualThr / 2);
            }
            size_t total64 = payloadBytes / 64;
            size_t base64 = total64 / groupSize;
            size_t rem64 = total64 % groupSize;
            size_t my64 = base64 + ((size_t)groupRank < rem64 ? 1 : 0);
            size_t offBytes = (groupRank * base64 + std::min<size_t>(groupRank, rem64)) * 64;
            size_t myBytes = my64 * 64;

            for (int iter = 0; iter < kWarmup + kMeasured; ++iter) {
                pthread_barrier_wait(&barStart);
                double t0 = NowUs();
                for (uint32_t lp = 0; lp < loops; ++lp) {
                    size_t sOff = (numSlides > 1) ? (((size_t)(iter * loops + lp) % numSlides) * payloadBytes) : 0;
                    if (myBytes > 0) {
                        if (op == CPU_OP_BIDIR) {
                            if (role == 1) {
                                CpuWriteStnp(static_cast<uint8_t*>(hbmA) + sOff + offBytes,
                                             static_cast<const uint8_t*>(hostA) + sOff + offBytes, myBytes);
                            } else {
                                CpuReadLdnp(static_cast<uint8_t*>(hostB) + sOff + offBytes,
                                            static_cast<const uint8_t*>(hbmB) + sOff + offBytes, myBytes);
                            }
                        } else if (op == CPU_OP_D2H_MEMCPY || op == CPU_OP_D2H_LDNP || op == CPU_OP_D2H_LDNP_SIMD) {
                            doCopy(op, static_cast<uint8_t*>(hostA) + sOff + offBytes,
                                   static_cast<const uint8_t*>(hbmA) + sOff + offBytes, myBytes);
                        } else {
                            doCopy(op, static_cast<uint8_t*>(hbmA) + sOff + offBytes,
                                   static_cast<const uint8_t*>(hostA) + sOff + offBytes, myBytes);
                        }
                    }
                }
                double dt = NowUs() - t0;
                thrUs[t] = dt;
                pthread_barrier_wait(&barEnd);
                if (t == 0 && iter >= kWarmup) {
                    int si = iter - kWarmup;
                    double mxAll = 0, mxH = 0, mxD = 0;
                    for (int k = 0; k < actualThr; ++k) {
                        if (thrUs[k] > mxAll) mxAll = thrUs[k];
                        if (op == CPU_OP_BIDIR) {
                            if ((k & 1) == 0 && thrUs[k] > mxH) mxH = thrUs[k];
                            if ((k & 1) == 1 && thrUs[k] > mxD) mxD = thrUs[k];
                        }
                    }
                    wallSamples[si] = mxAll;
                    h2dUsSamples[si] = mxH;
                    d2hUsSamples[si] = mxD;
                }
            }
        });
    }
    for (auto& th : threads) th.join();
    pthread_barrier_destroy(&barStart);
    pthread_barrier_destroy(&barEnd);

    std::vector<double> bwList, hList, dList;
    double bytesPerIter = static_cast<double>(payloadBytes) * loops;
    for (int i = 0; i < kMeasured; ++i) {
        double us = wallSamples[i];
        double bw = 0, hb = 0, db = 0;
        if (op == CPU_OP_BIDIR) {
            hb = bytesPerIter / (h2dUsSamples[i] * 1e3);
            db = bytesPerIter / (d2hUsSamples[i] * 1e3);
            bw = (2.0 * bytesPerIter) / (us * 1e3);
            hList.push_back(hb); dList.push_back(db);
        } else {
            bw = bytesPerIter / (us * 1e3);
        }
        bwList.push_back(bw);
        csv.Row(suite, cname, cname, devId, numaId, pageType, payloadBytes, 64, actualThr, 0, loops, i,
                us, us, us, bw, bw, hb, db, extra);
    }
    Stats st = ComputeStats(bwList);
    if (op == CPU_OP_BIDIR) {
        Stats sh = ComputeStats(hList), sd = ComputeStats(dList);
        std::printf("[%-22s] sz=%9zu thr=%2d loops=%4u | Total=%.2f [%.2f,%.2f] P5=%.2f | H2D=%.2f D2H=%.2f GB/s %s\n",
                    cname.c_str(), payloadBytes, actualThr, loops, st.med, st.mn, st.mx, st.p5, sh.med, sd.med, extra.c_str());
    } else {
        std::printf("[%-22s] sz=%9zu thr=%2d loops=%4u | BW=%.2f [%.2f,%.2f] P5=%.2f GB/s %s\n",
                    cname.c_str(), payloadBytes, actualThr, loops, st.med, st.mn, st.mx, st.p5, extra.c_str());
    }
}

// NPU MTE BW runner
static void RunMteBwCase(
    CsvWriter& csv, const std::string& suite, const std::string& cname, uint32_t mode,
    aclrtStream stream, aclrtEvent evS, aclrtEvent evE,
    void* devHostA, void* hbmA, void* devHostB, void* hbmB,
    void* timingDev, void* sinkDev,
    size_t payloadBytes, size_t poolBytes, uint32_t tileBytes, uint32_t aivBlks,
    uint32_t loops, uint32_t flags,
    int devId, int numaId, const std::string& pageType, const std::string& extra = "")
{
    uint32_t effTile = tileBytes;
    if (payloadBytes < effTile) effTile = static_cast<uint32_t>(payloadBytes);
    uint32_t effBlks = aivBlks;
    if (mode == 5U) {
        if (effBlks < 2U) effBlks = 2U;
        uint32_t maxHalf = static_cast<uint32_t>(std::max<size_t>(1, payloadBytes / effTile));
        if (effBlks > maxHalf * 2U) effBlks = maxHalf * 2U;
        if (effBlks < 2U) effBlks = 2U;
    } else {
        uint32_t maxB = static_cast<uint32_t>(std::max<size_t>(1, payloadBytes / effTile));
        if (effBlks > maxB) effBlks = maxB;
    }

    std::vector<uint64_t> tHost(effBlks * 16, 0);
    std::vector<double> bwDevList, bwEvList, hDevList, dDevList;
    double bytesPerDir = static_cast<double>(payloadBytes) * loops;
    bool isBidir = (mode == 5U || mode == 6U || mode == 7U);

    for (int iter = 0; iter < kWarmup + kMeasured; ++iter) {
        double w0 = NowUs();
        aclrtRecordEvent(evS, stream);
        launch_a5_mte_bw(effBlks, stream, devHostA, hbmA, devHostB, hbmB, timingDev, sinkDev,
                         payloadBytes, poolBytes, effTile, loops, mode, flags);
        aclrtRecordEvent(evE, stream);
        aclrtSynchronizeStream(stream);
        double wallUs = NowUs() - w0;
        float evMs = 0.0f;
        aclrtEventElapsedTime(&evMs, evS, evE);
        double evUs = static_cast<double>(evMs) * 1000.0;

        aclrtMemcpy(tHost.data(), effBlks * 16 * sizeof(uint64_t), timingDev, effBlks * 16 * sizeof(uint64_t), ACL_MEMCPY_DEVICE_TO_HOST);
        uint64_t minS = UINT64_MAX, maxE = 0;
        uint64_t minSH = UINT64_MAX, maxEH = 0, minSD = UINT64_MAX, maxED = 0;
        for (uint32_t b = 0; b < effBlks; ++b) {
            uint64_t s = tHost[b * 16 + 0];
            uint64_t e = tHost[b * 16 + 1];
            if (s < minS) minS = s;
            if (e > maxE) maxE = e;
            if (mode == 5U) {
                if ((b & 1U) == 0U) { if (s < minSH) minSH = s; if (e > maxEH) maxEH = e; }
                else { if (s < minSD) minSD = s; if (e > maxED) maxED = e; }
            }
        }
        double devUs = static_cast<double>(maxE - minS) / kCyclesPerUs;

        if (iter >= kWarmup) {
            int si = iter - kWarmup;
            double totalBytes = isBidir ? (2.0 * bytesPerDir) : bytesPerDir;
            double bwDev = totalBytes / (devUs * 1e3);
            double bwEv = totalBytes / (evUs * 1e3);
            double hGbps = 0.0, dGbps = 0.0;
            if (mode == 5U && maxEH > minSH && maxED > minSD) {
                hGbps = bytesPerDir / ((static_cast<double>(maxEH - minSH) / kCyclesPerUs) * 1e3);
                dGbps = bytesPerDir / ((static_cast<double>(maxED - minSD) / kCyclesPerUs) * 1e3);
                hDevList.push_back(hGbps);
                dDevList.push_back(dGbps);
            } else if (isBidir) {
                hGbps = bytesPerDir / (devUs * 1e3);
                dGbps = bytesPerDir / (devUs * 1e3);
                hDevList.push_back(hGbps);
                dDevList.push_back(dGbps);
            }
            bwDevList.push_back(bwDev);
            bwEvList.push_back(bwEv);
            csv.Row(suite, cname, cname, devId, numaId, pageType, payloadBytes, effTile, effBlks,
                    ((flags & 1U) ? 0 : 1), loops, si, devUs, evUs, wallUs, bwDev, bwEv, hGbps, dGbps, extra);
        }
    }
    Stats sd = ComputeStats(bwDevList), se = ComputeStats(bwEvList);
    if (isBidir) {
        Stats sh = ComputeStats(hDevList), sdd = ComputeStats(dDevList);
        std::printf("[%-22s] sz=%9zu aiv=%2u tile=%5u loops=%4u | Dev=%.2f [%.2f,%.2f] Ev=%.2f | H2D=%.2f D2H=%.2f GB/s %s\n",
                    cname.c_str(), payloadBytes, effBlks, effTile, loops, sd.med, sd.mn, sd.mx, se.med, sh.med, sdd.med, extra.c_str());
    } else {
        std::printf("[%-22s] sz=%9zu aiv=%2u tile=%5u loops=%4u | Dev=%.2f [%.2f,%.2f] P5=%.2f Ev=%.2f GB/s %s\n",
                    cname.c_str(), payloadBytes, effBlks, effTile, loops, sd.med, sd.mn, sd.mx, sd.p5, se.med, extra.c_str());
    }
}

// Heterogeneous Full-Duplex: CPU STNP H2D (hostA -> vmmHbmA) + NPU MTE D2H (hbmB -> regHostB) simultaneously
static void RunHeteroBidirCase(
    CsvWriter& csv, const std::string& suite, const std::string& cname, uint32_t mteMode,
    aclrtStream stream, aclrtEvent evS, aclrtEvent evE,
    void* cpuHostA, void* vmmHbmA, void* devHostB, void* hbmB,
    void* timingDev, void* sinkDev,
    size_t payloadBytes, size_t poolBytes, uint32_t tileBytes, uint32_t aivBlks,
    int cpuThr, const std::vector<int>& cpus, uint32_t cpuLoops, uint32_t mteLoops,
    int devId, int numaId, const std::string& pageType, const std::string& extra = "")
{
    uint32_t effTile = (payloadBytes < tileBytes) ? static_cast<uint32_t>(payloadBytes) : tileBytes;
    uint32_t effBlks = std::min<uint32_t>(aivBlks, std::max<uint32_t>(1, payloadBytes / effTile));
    size_t numSlides = (poolBytes >= payloadBytes && payloadBytes > 0) ? (poolBytes / payloadBytes) : 1;

    std::vector<double> totList, hList, dList;
    std::vector<uint64_t> tHost(effBlks * 16, 0);

    for (int iter = 0; iter < kWarmup + kMeasured; ++iter) {
        pthread_barrier_t barStart, barEnd;
        pthread_barrier_init(&barStart, nullptr, cpuThr + 1);
        pthread_barrier_init(&barEnd, nullptr, cpuThr + 1);

        double cpuUs = 0.0, mteDevUs = 0.0, mteEvUs = 0.0, totalWallUs = 0.0;
        std::vector<double> thrUs(cpuThr, 0.0);

        std::vector<std::thread> threads;
        threads.reserve(cpuThr);
        size_t total64 = payloadBytes / 64;
        for (int t = 0; t < cpuThr; ++t) {
            threads.emplace_back([&, t]() {
                PinThreadToCpu(cpus[t % cpus.size()]);
                size_t b64 = total64 / cpuThr, r64 = total64 % cpuThr;
                size_t my64 = b64 + ((size_t)t < r64 ? 1 : 0);
                size_t off = (t * b64 + std::min<size_t>(t, r64)) * 64;
                size_t myB = my64 * 64;
                pthread_barrier_wait(&barStart);
                double t0 = NowUs();
                for (uint32_t lp = 0; lp < cpuLoops; ++lp) {
                    size_t sOff = (numSlides > 1) ? (((size_t)(iter * cpuLoops + lp) % numSlides) * payloadBytes) : 0;
                    if (myB > 0) {
                        CpuWriteStnp(static_cast<uint8_t*>(vmmHbmA) + sOff + off,
                                     static_cast<const uint8_t*>(cpuHostA) + sOff + off, myB);
                    }
                }
                thrUs[t] = NowUs() - t0;
                pthread_barrier_wait(&barEnd);
            });
        }

        // Main thread launches NPU MTE D2H at the exact same barrier release!
        pthread_barrier_wait(&barStart);
        double w0 = NowUs();
        aclrtRecordEvent(evS, stream);
        launch_a5_mte_bw(effBlks, stream, devHostB, hbmB, devHostB, hbmB, timingDev, sinkDev,
                         payloadBytes, poolBytes, effTile, mteLoops, mteMode, 0U);
        aclrtRecordEvent(evE, stream);
        aclrtSynchronizeStream(stream);
        double mteWallUs = NowUs() - w0;
        pthread_barrier_wait(&barEnd);
        totalWallUs = NowUs() - w0;
        for (auto& th : threads) th.join();
        pthread_barrier_destroy(&barStart);
        pthread_barrier_destroy(&barEnd);

        for (double u : thrUs) if (u > cpuUs) cpuUs = u;
        float evMs = 0.0f;
        aclrtEventElapsedTime(&evMs, evS, evE);
        mteEvUs = static_cast<double>(evMs) * 1000.0;
        aclrtMemcpy(tHost.data(), effBlks * 16 * sizeof(uint64_t), timingDev, effBlks * 16 * sizeof(uint64_t), ACL_MEMCPY_DEVICE_TO_HOST);
        uint64_t minS = UINT64_MAX, maxE = 0;
        for (uint32_t b = 0; b < effBlks; ++b) {
            if (tHost[b * 16] < minS) minS = tHost[b * 16];
            if (tHost[b * 16 + 1] > maxE) maxE = tHost[b * 16 + 1];
        }
        mteDevUs = static_cast<double>(maxE - minS) / kCyclesPerUs;

        if (iter >= kWarmup) {
            int si = iter - kWarmup;
            double h2dBytes = static_cast<double>(payloadBytes) * cpuLoops;
            double d2hBytes = static_cast<double>(payloadBytes) * mteLoops;
            double hGbps = h2dBytes / (cpuUs * 1e3);
            double dGbps = d2hBytes / (mteDevUs * 1e3);
            double totGbps = (h2dBytes + d2hBytes) / (totalWallUs * 1e3);
            hList.push_back(hGbps); dList.push_back(dGbps); totList.push_back(totGbps);
            csv.Row(suite, cname, cname, devId, numaId, pageType, payloadBytes, effTile, cpuThr * 1000 + effBlks,
                    1, mteLoops, si, mteDevUs, mteEvUs, totalWallUs, hGbps + dGbps, totGbps, hGbps, dGbps,
                    extra + ";cpuLoops=" + std::to_string(cpuLoops) + ";mteWallUs=" + std::to_string((int)mteWallUs));
        }
    }
    Stats st = ComputeStats(totList), sh = ComputeStats(hList), sd = ComputeStats(dList);
    std::printf("[%-22s] sz=%9zu cpu=%2d aiv=%2u | WallTot=%.2f [%.2f,%.2f] | H2D(CPU)=%.2f D2H(MTE)=%.2f Sum=%.2f GB/s %s\n",
                cname.c_str(), payloadBytes, cpuThr, effBlks, st.med, st.mn, st.mx, sh.med, sd.med, sh.med + sd.med, extra.c_str());
}

// DMA baseline (H2D, D2H, dual-stream BIDIR)
static void RunDmaBwCase(
    CsvWriter& csv, const std::string& suite, const std::string& cname, int dir, // 0=H2D, 1=D2H, 2=BIDIR
    aclrtStream s1, aclrtStream s2, aclrtEvent evS, aclrtEvent evE,
    void* hostA, void* hbmA, void* hostB, void* hbmB,
    size_t payloadBytes, size_t poolBytes, uint32_t loops,
    int devId, int numaId, const std::string& pageType, const std::string& extra = "")
{
    size_t numSlides = (poolBytes >= payloadBytes && payloadBytes > 0) ? (poolBytes / payloadBytes) : 1;
    std::vector<double> bwEvList, bwWallList, hList, dList;
    aclrtEvent evS2 = nullptr, evE2 = nullptr;
    if (dir == 2) { aclrtCreateEvent(&evS2); aclrtCreateEvent(&evE2); }

    for (int iter = 0; iter < kWarmup + kMeasured; ++iter) {
        double w0 = NowUs();
        if (dir == 0) {
            aclrtRecordEvent(evS, s1);
            for (uint32_t lp = 0; lp < loops; ++lp) {
                size_t o = (numSlides > 1) ? (((size_t)(iter * loops + lp) % numSlides) * payloadBytes) : 0;
                aclrtMemcpyAsync(static_cast<uint8_t*>(hbmA) + o, payloadBytes, static_cast<uint8_t*>(hostA) + o, payloadBytes, ACL_MEMCPY_HOST_TO_DEVICE, s1);
            }
            aclrtRecordEvent(evE, s1);
            aclrtSynchronizeStream(s1);
        } else if (dir == 1) {
            aclrtRecordEvent(evS, s1);
            for (uint32_t lp = 0; lp < loops; ++lp) {
                size_t o = (numSlides > 1) ? (((size_t)(iter * loops + lp) % numSlides) * payloadBytes) : 0;
                aclrtMemcpyAsync(static_cast<uint8_t*>(hostA) + o, payloadBytes, static_cast<uint8_t*>(hbmA) + o, payloadBytes, ACL_MEMCPY_DEVICE_TO_HOST, s1);
            }
            aclrtRecordEvent(evE, s1);
            aclrtSynchronizeStream(s1);
        } else {
            aclrtRecordEvent(evS, s1);
            aclrtRecordEvent(evS2, s2);
            for (uint32_t lp = 0; lp < loops; ++lp) {
                size_t o = (numSlides > 1) ? (((size_t)(iter * loops + lp) % numSlides) * payloadBytes) : 0;
                aclrtMemcpyAsync(static_cast<uint8_t*>(hbmA) + o, payloadBytes, static_cast<uint8_t*>(hostA) + o, payloadBytes, ACL_MEMCPY_HOST_TO_DEVICE, s1);
                aclrtMemcpyAsync(static_cast<uint8_t*>(hostB) + o, payloadBytes, static_cast<uint8_t*>(hbmB) + o, payloadBytes, ACL_MEMCPY_DEVICE_TO_HOST, s2);
            }
            aclrtRecordEvent(evE, s1);
            aclrtRecordEvent(evE2, s2);
            aclrtSynchronizeStream(s1);
            aclrtSynchronizeStream(s2);
        }
        double wallUs = NowUs() - w0;
        float ms1 = 0.0f, ms2 = 0.0f;
        aclrtEventElapsedTime(&ms1, evS, evE);
        if (dir == 2) aclrtEventElapsedTime(&ms2, evS2, evE2);

        if (iter >= kWarmup) {
            int si = iter - kWarmup;
            double bDir = static_cast<double>(payloadBytes) * loops;
            double evUs = (dir == 2) ? (std::max(ms1, ms2) * 1000.0) : (ms1 * 1000.0);
            double totB = (dir == 2) ? (2.0 * bDir) : bDir;
            double bwEv = totB / (evUs * 1e3);
            double bwW = totB / (wallUs * 1e3);
            double hG = (dir == 2) ? (bDir / (ms1 * 1e6)) : 0.0;
            double dG = (dir == 2) ? (bDir / (ms2 * 1e6)) : 0.0;
            bwEvList.push_back(bwEv); bwWallList.push_back(bwW);
            if (dir == 2) { hList.push_back(hG); dList.push_back(dG); }
            csv.Row(suite, cname, cname, devId, numaId, pageType, payloadBytes, 0, 0, 0, loops, si,
                    evUs, evUs, wallUs, bwEv, bwW, hG, dG, extra);
        }
    }
    if (dir == 2) { aclrtDestroyEvent(evS2); aclrtDestroyEvent(evE2); }
    Stats se = ComputeStats(bwEvList), sw = ComputeStats(bwWallList);
    if (dir == 2) {
        Stats sh = ComputeStats(hList), sd = ComputeStats(dList);
        std::printf("[%-22s] sz=%9zu loops=%4u | EvTot=%.2f [%.2f,%.2f] Wall=%.2f | H2D=%.2f D2H=%.2f GB/s %s\n",
                    cname.c_str(), payloadBytes, loops, se.med, se.mn, se.mx, sw.med, sh.med, sd.med, extra.c_str());
    } else {
        std::printf("[%-22s] sz=%9zu loops=%4u | Ev=%.2f [%.2f,%.2f] P5=%.2f Wall=%.2f GB/s %s\n",
                    cname.c_str(), payloadBytes, loops, se.med, se.mn, se.mx, se.p5, sw.med, extra.c_str());
    }
}

// =========================================================================
// SUITE 1: P1 Single-Card Bandwidth Curve (4 KiB ~ 512 MiB)
// =========================================================================
static void RunP1Bw(int devId, const std::string& outCsv)
{
    int localNuma = AffinityNumaForNpu(devId);
    auto cpus = BuildCpuList(localNuma, 48);
    PinThreadToCpu(cpus[0]);
    numa_run_on_node(localNuma);

    aclrtSetDevice(devId);
    aclrtStream s1 = nullptr, s2 = nullptr;
    aclrtCreateStream(&s1); aclrtCreateStream(&s2);
    aclrtEvent evS = nullptr, evE = nullptr;
    aclrtCreateEvent(&evS); aclrtCreateEvent(&evE);

    const size_t kPool = 512ULL << 20; // 512 MiB
    void* hostA = AllocNumaHost(kPool, localNuma, true);
    void* hostB = AllocNumaHost(kPool, localNuma, true);
    size_t thpKB = CheckSmapsAnonHugeKB(hostA);
    std::printf("[P1_BW] dev=%d localNuma=%d hostA_AnonHugePages=%zu KB / %zu KB\n", devId, localNuma, thpKB, kPool / 1024);

    void* devHostA = nullptr; void* devHostB = nullptr;
    aclrtHostRegister(hostA, kPool, ACL_HOST_REGISTER_MAPPED, &devHostA);
    aclrtHostRegister(hostB, kPool, ACL_HOST_REGISTER_MAPPED, &devHostB);

    VmmHbmBuf vmmHbmA, vmmHbmB;
    if (!vmmHbmA.Alloc(devId, kPool) || !vmmHbmB.Alloc(devId, kPool)) {
        std::fprintf(stderr, "VMM HBM 512MiB alloc failed\n");
        std::exit(3);
    }
    void* timingDev = nullptr; void* sinkDev = nullptr;
    aclrtMalloc(&timingDev, 65536, ACL_MEM_MALLOC_HUGE_FIRST);
    aclrtMalloc(&sinkDev, 65536, ACL_MEM_MALLOC_HUGE_FIRST);

    CsvWriter csv(outCsv);
    const std::vector<size_t> sizes = {
        4ULL << 10, 16ULL << 10, 64ULL << 10, 256ULL << 10,
        1ULL << 20, 4ULL << 20, 16ULL << 20, 64ULL << 20,
        256ULL << 20, 512ULL << 20
    };

    const int cpuThr = 32;
    const uint32_t mteAiv = 16;
    const uint32_t mteTile = 65536;

    for (size_t sz : sizes) {
        // Choose loops so each measured iteration transfers >= 64 MiB (or >= 16 MiB for tiny sizes)
        uint32_t loops = 1;
        if (sz <= (16ULL << 10)) loops = 512;
        else if (sz <= (64ULL << 10)) loops = 256;
        else if (sz <= (256ULL << 10)) loops = 128;
        else if (sz <= (1ULL << 20)) loops = 64;
        else if (sz <= (4ULL << 20)) loops = 16;
        else if (sz <= (16ULL << 20)) loops = 4;
        else loops = 1;

        // Sliding cold pool >= 256 MiB for all sz < 256 MiB; resident >= 256 MiB uses kPool
        size_t slidePool = (sz < kPool) ? kPool : sz;
        std::string tag = (sz >= (256ULL << 20)) ? "resident" : "cold_slide";

        std::printf("\n--- P1_BW payload=%zu B (loops=%u, %s) ---\n", sz, loops, tag.c_str());

        // 1. CPU Direct MEM (using VMM HBM)
        int effCpuThr = (sz < (64ULL << 10)) ? 4 : (sz < (256ULL << 10) ? 16 : cpuThr);
        RunCpuBwCase(csv, "P1_BW", "CPU_H2D_MEMCPY", CPU_OP_H2D_MEMCPY, hostA, vmmHbmA.ptr, hostB, vmmHbmB.ptr, sz, slidePool, loops, effCpuThr, cpus, devId, localNuma, "THP_2M", tag);
        RunCpuBwCase(csv, "P1_BW", "CPU_H2D_STP", CPU_OP_H2D_STP, hostA, vmmHbmA.ptr, hostB, vmmHbmB.ptr, sz, slidePool, loops, effCpuThr, cpus, devId, localNuma, "THP_2M", tag);
        RunCpuBwCase(csv, "P1_BW", "CPU_H2D_STNP", CPU_OP_H2D_STNP, hostA, vmmHbmA.ptr, hostB, vmmHbmB.ptr, sz, slidePool, loops, effCpuThr, cpus, devId, localNuma, "THP_2M", tag);
        RunCpuBwCase(csv, "P1_BW", "CPU_H2D_STNP_SIMD", CPU_OP_H2D_STNP_SIMD, hostA, vmmHbmA.ptr, hostB, vmmHbmB.ptr, sz, slidePool, loops, effCpuThr, cpus, devId, localNuma, "THP_2M", tag);
        RunCpuBwCase(csv, "P1_BW", "CPU_D2H_MEMCPY", CPU_OP_D2H_MEMCPY, hostA, vmmHbmA.ptr, hostB, vmmHbmB.ptr, sz, slidePool, loops, effCpuThr, cpus, devId, localNuma, "THP_2M", tag);
        RunCpuBwCase(csv, "P1_BW", "CPU_D2H_LDNP", CPU_OP_D2H_LDNP, hostA, vmmHbmA.ptr, hostB, vmmHbmB.ptr, sz, slidePool, loops, effCpuThr, cpus, devId, localNuma, "THP_2M", tag);
        RunCpuBwCase(csv, "P1_BW", "CPU_BIDIR", CPU_OP_BIDIR, hostA, vmmHbmA.ptr, hostB, vmmHbmB.ptr, sz, slidePool, loops, std::max(2, effCpuThr), cpus, devId, localNuma, "THP_2M", tag);

        // 2. NPU MTE Engine MEM
        RunMteBwCase(csv, "P1_BW", "MTE_H2D_MTE2_ONLY", 1U, s1, evS, evE, devHostA, vmmHbmA.ptr, devHostB, vmmHbmB.ptr, timingDev, sinkDev, sz, slidePool, mteTile, mteAiv, loops, 0U, devId, localNuma, "THP_2M", tag);
        RunMteBwCase(csv, "P1_BW", "MTE_H2D_E2E",       2U, s1, evS, evE, devHostA, vmmHbmA.ptr, devHostB, vmmHbmB.ptr, timingDev, sinkDev, sz, slidePool, mteTile, mteAiv, loops, 0U, devId, localNuma, "THP_2M", tag);
        RunMteBwCase(csv, "P1_BW", "MTE_D2H_MTE3_ONLY", 3U, s1, evS, evE, devHostA, vmmHbmA.ptr, devHostB, vmmHbmB.ptr, timingDev, sinkDev, sz, slidePool, mteTile, mteAiv, loops, 0U, devId, localNuma, "THP_2M", tag);
        RunMteBwCase(csv, "P1_BW", "MTE_D2H_E2E",       4U, s1, evS, evE, devHostA, vmmHbmA.ptr, devHostB, vmmHbmB.ptr, timingDev, sinkDev, sz, slidePool, mteTile, mteAiv, loops, 0U, devId, localNuma, "THP_2M", tag);
        RunMteBwCase(csv, "P1_BW", "MTE_BIDIR_SPLIT",   5U, s1, evS, evE, devHostA, vmmHbmA.ptr, devHostB, vmmHbmB.ptr, timingDev, sinkDev, sz, slidePool, mteTile, 32U, loops, 0U, devId, localNuma, "THP_2M", tag);
        uint32_t sameTile = std::min<uint32_t>(32768U, (uint32_t)sz);
        RunMteBwCase(csv, "P1_BW", "MTE_BIDIR_SAME_E2E", 6U, s1, evS, evE, devHostA, vmmHbmA.ptr, devHostB, vmmHbmB.ptr, timingDev, sinkDev, sz, slidePool, sameTile, mteAiv, loops, 0U, devId, localNuma, "THP_2M", tag);
        RunMteBwCase(csv, "P1_BW", "MTE_BIDIR_SAME_RAW", 7U, s1, evS, evE, devHostA, vmmHbmA.ptr, devHostB, vmmHbmB.ptr, timingDev, sinkDev, sz, slidePool, mteTile, mteAiv, loops, 0U, devId, localNuma, "THP_2M", tag);

        // 3. Heterogeneous Full-Duplex (CPU STNP H2D + MTE D2H) for >= 1 MiB (balanced duration)
        if (sz >= (1ULL << 20)) {
            uint32_t mLoops = (sz >= (256ULL << 20)) ? 2 : std::max<uint32_t>(2, loops * 3 / 2);
            RunHeteroBidirCase(csv, "P1_BW", "HETERO_BIDIR_E2E", 4U, s1, evS, evE, hostA, vmmHbmA.ptr, devHostB, vmmHbmB.ptr,
                               timingDev, sinkDev, sz, slidePool, mteTile, mteAiv, cpuThr, cpus, loops, mLoops, devId, localNuma, "THP_2M", tag);
            RunHeteroBidirCase(csv, "P1_BW", "HETERO_BIDIR_MTE3", 3U, s1, evS, evE, hostA, vmmHbmA.ptr, devHostB, vmmHbmB.ptr,
                               timingDev, sinkDev, sz, slidePool, mteTile, mteAiv, cpuThr, cpus, loops, mLoops, devId, localNuma, "THP_2M", tag);
        }

        // 4. DMA Baselines
        uint32_t dmaLoops = (sz <= (64ULL << 10)) ? 64 : ((sz <= (4ULL << 20)) ? 16 : loops);
        RunDmaBwCase(csv, "P1_BW", "DMA_H2D", 0, s1, s2, evS, evE, hostA, vmmHbmA.ptr, hostB, vmmHbmB.ptr, sz, slidePool, dmaLoops, devId, localNuma, "THP_2M", tag);
        RunDmaBwCase(csv, "P1_BW", "DMA_D2H", 1, s1, s2, evS, evE, hostA, vmmHbmA.ptr, hostB, vmmHbmB.ptr, sz, slidePool, dmaLoops, devId, localNuma, "THP_2M", tag);
        RunDmaBwCase(csv, "P1_BW", "DMA_BIDIR", 2, s1, s2, evS, evE, hostA, vmmHbmA.ptr, hostB, vmmHbmB.ptr, sz, slidePool, dmaLoops, devId, localNuma, "THP_2M", tag);

        // Warm reuse contrast at 64 KiB and 1 MiB
        if (sz == (64ULL << 10) || sz == (1ULL << 20)) {
            RunCpuBwCase(csv, "P1_BW_WARM", "CPU_H2D_STNP_WARM", CPU_OP_H2D_STNP, hostA, vmmHbmA.ptr, hostB, vmmHbmB.ptr, sz, sz, loops, effCpuThr, cpus, devId, localNuma, "THP_2M", "warm_reuse");
            RunMteBwCase(csv, "P1_BW_WARM", "MTE_D2H_E2E_WARM", 4U, s1, evS, evE, devHostA, vmmHbmA.ptr, devHostB, vmmHbmB.ptr, timingDev, sinkDev, sz, sz, mteTile, mteAiv, loops, 0U, devId, localNuma, "THP_2M", "warm_reuse");
            RunMteBwCase(csv, "P1_BW_WARM", "MTE_H2D_E2E_WARM", 2U, s1, evS, evE, devHostA, vmmHbmA.ptr, devHostB, vmmHbmB.ptr, timingDev, sinkDev, sz, sz, mteTile, mteAiv, loops, 0U, devId, localNuma, "THP_2M", "warm_reuse");
        }
        csv.Flush();
    }

    aclrtSynchronizeStream(s1); aclrtSynchronizeStream(s2);
    aclrtDestroyEvent(evS); aclrtDestroyEvent(evE);
    aclrtFree(sinkDev); aclrtFree(timingDev);
    aclrtHostUnregister(hostA); aclrtHostUnregister(hostB);
    vmmHbmB.Free(); vmmHbmA.Free();
    FreeNumaHost(hostB, kPool); FreeNumaHost(hostA, kPool);
    aclrtDestroyStream(s2); aclrtDestroyStream(s1);
}

// =========================================================================
// SUITE 2: P1 Single-Thread / Single-AIV Latency Curve (32 B ~ 64 KiB)
// =========================================================================
static void RunP1Lat(int devId, const std::string& outCsv)
{
    int localNuma = AffinityNumaForNpu(devId);
    auto cpus = BuildCpuList(localNuma, 4);
    PinThreadToCpu(cpus[0]);
    numa_run_on_node(localNuma);

    aclrtSetDevice(devId);
    aclrtStream s = nullptr;
    aclrtCreateStream(&s);
    aclrtEvent evS = nullptr, evE = nullptr;
    aclrtCreateEvent(&evS); aclrtCreateEvent(&evE);

    const size_t kPool = 256ULL << 20;
    void* hostPool = AllocNumaHost(kPool, localNuma, true);
    void* devHostPool = nullptr;
    aclrtHostRegister(hostPool, kPool, ACL_HOST_REGISTER_MAPPED, &devHostPool);

    VmmHbmBuf vmmHbm;
    vmmHbm.Alloc(devId, kPool);
    void* plainHbm = nullptr;
    aclrtMalloc(&plainHbm, kPool, ACL_MEM_MALLOC_HUGE_FIRST);
    void* timingDev = nullptr;
    aclrtMalloc(&timingDev, 4096, ACL_MEM_MALLOC_HUGE_FIRST);

    CsvWriter csv(outCsv);
    const std::vector<uint32_t> sizes = {32, 64, 128, 256, 512, 1024, 4096, 14336, 65536};
    constexpr uint32_t kStride = 65536; // 64 KiB stride over 256 MiB = 4096 distinct slots

    std::vector<uint8_t> localScratch(65536, 0x5A);

    // Note: Do NOT issue ARM64 `dc civac` on UB-mapped VMM Device HBM (causes bus stall on A5 POD).
    // Cold latency is enforced by traversing 64 KiB stride across 256 MiB (> LLC) with non-temporal stnp/ldnp.
    std::printf("[P1_LAT] dev=%d localNuma=%d (cold stride=%u over %zu MiB, non-temporal stnp/ldnp)\n",
                devId, localNuma, kStride, kPool >> 20);
    std::fflush(stdout);
    csv.Flush();

    for (uint32_t sz : sizes) {
        uint32_t iters = (sz <= 1024) ? 200 : ((sz <= 16384) ? 100 : 50);
        uint64_t maxSlots = kPool / kStride;
        std::printf("\n--- P1_LAT size=%u B (iters=%u) ---\n", sz, iters);
        std::fflush(stdout);

        // 1. CPU 1-thread serial latency on VMM HBM (Cold across 256 MiB stride vs Warm offset=0)
        auto runCpuLat = [&](const char* name, bool isH2D, bool isCold) {
            std::vector<double> latUs;
            volatile uint64_t sink = 0;
            for (int r = 0; r < kWarmup + kMeasured; ++r) {
                uint64_t dep = 0;
                double t0 = NowUs();
                for (uint32_t i = 0; i < iters; ++i) {
                    uint64_t off = isCold ? (((uint64_t)(r * iters + i) % maxSlots) * kStride + (dep & 0ULL)) : (dep & 0ULL);
                    uint8_t* hbmP = static_cast<uint8_t*>(vmmHbm.ptr) + off;
                    if (isH2D) {
                        localScratch[0] = static_cast<uint8_t>(i ^ dep);
                        CpuWriteStnp(hbmP, localScratch.data(), sz);
                        dep ^= static_cast<uint64_t>(i);
                    } else {
                        CpuReadLdnp(localScratch.data(), hbmP, sz);
                        dep ^= *reinterpret_cast<uint64_t*>(localScratch.data());
                    }
                }
                double perOpUs = (NowUs() - t0) / iters;
                sink ^= dep;
                if (r >= kWarmup) {
                    latUs.push_back(perOpUs);
                    double bw = static_cast<double>(sz) / (perOpUs * 1e3);
                    csv.Row("P1_LAT", name, name, devId, localNuma, "THP_2M", sz, kStride, 1, 0, iters, r - kWarmup,
                            perOpUs, perOpUs, perOpUs, bw, bw, 0, 0, isCold ? "cold" : "warm");
                }
            }
            (void)sink;
            Stats st = ComputeStats(latUs);
            std::printf("[%-20s] sz=%5u B | med=%.3f [%.3f,%.3f] P95=%.3f us\n", name, sz, st.med, st.mn, st.mx, st.p95);
            std::fflush(stdout);
            csv.Flush();
        };

        runCpuLat("CPU_LAT_H2D_COLD", true, true);
        runCpuLat("CPU_LAT_H2D_WARM", true, false);
        runCpuLat("CPU_LAT_D2H_COLD", false, true);
        runCpuLat("CPU_LAT_D2H_WARM", false, false);

        // 2. NPU 1-AIV serial dependent latency (Cold + DCCI vs Warm)
        auto runMteLat = [&](const char* name, uint32_t mode, uint32_t doDcci) {
            std::vector<double> devLat, evLat;
            uint64_t tHost[4]{};
            for (int r = 0; r < kWarmup + kMeasured; ++r) {
                aclrtRecordEvent(evS, s);
                launch_a5_mte_lat(s, devHostPool, timingDev, kPool, sz, kStride, iters, mode, doDcci);
                aclrtRecordEvent(evE, s);
                aclrtSynchronizeStream(s);
                float evMs = 0.0f;
                aclrtEventElapsedTime(&evMs, evS, evE);
                aclrtMemcpy(tHost, sizeof(tHost), timingDev, sizeof(tHost), ACL_MEMCPY_DEVICE_TO_HOST);
                double devPerOpUs = (static_cast<double>(tHost[1] - tHost[0]) / kCyclesPerUs) / iters;
                double evPerOpUs = (static_cast<double>(evMs) * 1000.0) / iters;
                if (r >= kWarmup) {
                    devLat.push_back(devPerOpUs);
                    evLat.push_back(evPerOpUs);
                    double bw = static_cast<double>(sz) / (devPerOpUs * 1e3);
                    csv.Row("P1_LAT", name, name, devId, localNuma, "THP_2M", sz, kStride, 1, 0, iters, r - kWarmup,
                            devPerOpUs, evPerOpUs, evPerOpUs, bw, static_cast<double>(sz) / (evPerOpUs * 1e3), 0, 0,
                            (mode == 0 || mode == 2) ? "cold" : "warm");
                }
            }
            Stats sd = ComputeStats(devLat), se = ComputeStats(evLat);
            std::printf("[%-20s] sz=%5u B | dev=%.3f [%.3f,%.3f] P95=%.3f us (ev=%.3f us)\n",
                        name, sz, sd.med, sd.mn, sd.mx, sd.p95, se.med);
        };

        runMteLat("MTE_LAT_H2D_COLD", 0U, 0U);
        runMteLat("MTE_LAT_H2D_COLD_DCCI", 0U, 1U);
        runMteLat("MTE_LAT_H2D_WARM", 1U, 0U);
        runMteLat("MTE_LAT_D2H_COLD", 2U, 0U);
        runMteLat("MTE_LAT_D2H_WARM", 3U, 0U);

        // 3. DMA small-packet E2E sync latency (1 call + sync)
        auto runDmaLat = [&](const char* name, aclrtMemcpyKind kind) {
            std::vector<double> wallLat, evLat;
            for (int r = 0; r < kWarmup + kMeasured; ++r) {
                uint64_t off = ((uint64_t)r % maxSlots) * kStride;
                void* dst = (kind == ACL_MEMCPY_HOST_TO_DEVICE) ? (static_cast<uint8_t*>(plainHbm) + off) : (static_cast<uint8_t*>(hostPool) + off);
                void* src = (kind == ACL_MEMCPY_HOST_TO_DEVICE) ? (static_cast<uint8_t*>(hostPool) + off) : (static_cast<uint8_t*>(plainHbm) + off);
                double t0 = NowUs();
                aclrtRecordEvent(evS, s);
                aclrtMemcpyAsync(dst, sz, src, sz, kind, s);
                aclrtRecordEvent(evE, s);
                aclrtSynchronizeStream(s);
                double wUs = NowUs() - t0;
                float evMs = 0.0f;
                aclrtEventElapsedTime(&evMs, evS, evE);
                double eUs = static_cast<double>(evMs) * 1000.0;
                if (r >= kWarmup) {
                    wallLat.push_back(wUs);
                    evLat.push_back(eUs);
                    csv.Row("P1_LAT", name, name, devId, localNuma, "THP_2M", sz, kStride, 1, 0, 1, r - kWarmup,
                            eUs, eUs, wUs, static_cast<double>(sz) / (eUs * 1e3), static_cast<double>(sz) / (wUs * 1e3), 0, 0, "e2e_sync");
                }
            }
            Stats sw = ComputeStats(wallLat), se = ComputeStats(evLat);
            std::printf("[%-20s] sz=%5u B | wall=%.3f [%.3f,%.3f] P95=%.3f us (ev=%.3f us)\n",
                        name, sz, sw.med, sw.mn, sw.mx, sw.p95, se.med);
        };
        runDmaLat("DMA_LAT_H2D_E2E", ACL_MEMCPY_HOST_TO_DEVICE);
        runDmaLat("DMA_LAT_D2H_E2E", ACL_MEMCPY_DEVICE_TO_HOST);
        csv.Flush();
    }

    aclrtSynchronizeStream(s);
    aclrtDestroyEvent(evS); aclrtDestroyEvent(evE);
    aclrtFree(timingDev);
    aclrtFree(plainHbm);
    aclrtHostUnregister(hostPool);
    vmmHbm.Free();
    FreeNumaHost(hostPool, kPool);
    aclrtDestroyStream(s);
}

// Fast P2 Part 2: uses plain aclrtMalloc HBM for all MTE/DMA paths (supports granular sub-filters)
static void RunP2Part2(int devId, const std::string& outCsv, const std::string& filter = "all")
{
    CsvWriter csv(outCsv);
    const size_t kSz = 256ULL << 20;

    bool doAiv   = (filter == "all" || filter == "aiv");
    bool doTileA = (filter == "all" || filter == "tile_a");
    bool doTileB = (filter == "all" || filter == "tile_b");
    bool doNuma  = (filter == "all" || filter == "numa");
    bool doPage  = (filter == "all" || filter == "page");
    bool doC03   = (filter == "all" || filter == "cards_03");
    bool doC47   = (filter == "all" || filter == "cards_47");

    if (doAiv || doTileA || doTileB || doNuma || doPage) {
        int localNuma = AffinityNumaForNpu(devId);
        auto cpus64 = BuildCpuList(localNuma, 64);
        PinThreadToCpu(cpus64[0]);
        numa_run_on_node(localNuma);

        aclrtSetDevice(devId);
        aclrtStream s1 = nullptr, s2 = nullptr;
        aclrtCreateStream(&s1); aclrtCreateStream(&s2);
        aclrtEvent evS = nullptr, evE = nullptr;
        aclrtCreateEvent(&evS); aclrtCreateEvent(&evE);

        void* hostLocal = AllocNumaHost(kSz, localNuma, true);
        void* devHostLocal = nullptr;
        aclrtHostRegister(hostLocal, kSz, ACL_HOST_REGISTER_MAPPED, &devHostLocal);
        VmmHbmBuf vmmHbm;
        vmmHbm.Alloc(devId, kSz);
        void* plainHbm = nullptr;
        aclrtMalloc(&plainHbm, kSz, ACL_MEM_MALLOC_HUGE_FIRST);
        void* timingDev = nullptr; void* sinkDev = nullptr;
        aclrtMalloc(&timingDev, 65536, ACL_MEM_MALLOC_HUGE_FIRST);
        aclrtMalloc(&sinkDev, 65536, ACL_MEM_MALLOC_HUGE_FIRST);

        if (doAiv) {
            // 2.2 Complete AIV Core Scaling with plainHbm (1..64 AIV)
            std::printf("\n=== [P2.2] Full AIV Core Scaling (256 MiB, plain HBM, tile=64KiB, Ping-Pong) ===\n");
            for (uint32_t aiv : {1U, 2U, 4U, 8U, 12U, 16U, 24U, 32U, 48U, 64U}) {
                std::string ex = "aiv=" + std::to_string(aiv);
                RunMteBwCase(csv, "P2_AIV_SCALE", "MTE_D2H_E2E", 4U, s1, evS, evE, devHostLocal, plainHbm, devHostLocal, plainHbm, timingDev, sinkDev, kSz, kSz, 65536U, aiv, 1, 0U, devId, localNuma, "THP_2M", ex);
                RunMteBwCase(csv, "P2_AIV_SCALE", "MTE_D2H_MTE3_ONLY", 3U, s1, evS, evE, devHostLocal, plainHbm, devHostLocal, plainHbm, timingDev, sinkDev, kSz, kSz, 65536U, aiv, 1, 0U, devId, localNuma, "THP_2M", ex);
                RunMteBwCase(csv, "P2_AIV_SCALE", "MTE_H2D_E2E", 2U, s1, evS, evE, devHostLocal, plainHbm, devHostLocal, plainHbm, timingDev, sinkDev, kSz, kSz, 65536U, aiv, 1, 0U, devId, localNuma, "THP_2M", ex);
                RunMteBwCase(csv, "P2_AIV_SCALE", "MTE_H2D_MTE2_ONLY", 1U, s1, evS, evE, devHostLocal, plainHbm, devHostLocal, plainHbm, timingDev, sinkDev, kSz, kSz, 65536U, aiv, 1, 0U, devId, localNuma, "THP_2M", ex);
                csv.Flush();
            }
        }

        if (doTileA || doTileB) {
            // 2.3 UB Tile & Single vs Ping-Pong Double Buffer (16 AIV, 256 MiB, plainHbm)
            std::vector<uint32_t> tiles;
            if (doTileA) { tiles.push_back(4096U); tiles.push_back(8192U); tiles.push_back(16384U); }
            if (doTileB) { tiles.push_back(32768U); tiles.push_back(65536U); tiles.push_back(90112U); }
            std::printf("\n=== [P2.3] UB Tile Size & Single vs Double Buffer (256 MiB, 16 AIV, plain HBM) ===\n");
            for (uint32_t tile : tiles) {
                size_t alignedSz = (kSz / (tile * 16ULL)) * (tile * 16ULL);
                for (uint32_t single : {0U, 1U}) {
                    std::string ex = std::string(single ? "single_buf" : "ping_pong") + ";tile=" + std::to_string(tile);
                    RunMteBwCase(csv, "P2_TILE_BUF", "MTE_D2H_E2E", 4U, s1, evS, evE, devHostLocal, plainHbm, devHostLocal, plainHbm, timingDev, sinkDev, alignedSz, alignedSz, tile, 16U, 1, single, devId, localNuma, "THP_2M", ex);
                    RunMteBwCase(csv, "P2_TILE_BUF", "MTE_H2D_E2E", 2U, s1, evS, evE, devHostLocal, plainHbm, devHostLocal, plainHbm, timingDev, sinkDev, alignedSz, alignedSz, tile, 16U, 1, single, devId, localNuma, "THP_2M", ex);
                }
                csv.Flush();
            }
        }

        if (doNuma) {
            // 2.4 Host NUMA Affinity Ablation (dev0: NUMA 3 Local(10), NUMA 2 SameSocket(15), NUMA 1 Remote(20), NUMA 0 Remote(20))
            std::printf("\n=== [P2.4] Host NUMA Affinity Ablation (dev=%d, 256 MiB) ===\n", devId);
            for (int nid : {3, 2, 1, 0}) {
                std::string ntag = (nid == 3) ? "Local_NUMA3_d10" : (nid == 2 ? "SameSock_NUMA2_d15" : (nid == 1 ? "Remote_NUMA1_d20" : "Remote_NUMA0_d20"));
                void* hN = AllocNumaHost(kSz, nid, true);
                void* dHN = nullptr;
                aclrtHostRegister(hN, kSz, ACL_HOST_REGISTER_MAPPED, &dHN);
                auto cN = BuildCpuList(nid, 32);
                RunCpuBwCase(csv, "P2_NUMA", "CPU_H2D_STNP_SIMD", CPU_OP_H2D_STNP_SIMD, hN, vmmHbm.ptr, hN, vmmHbm.ptr, kSz, kSz, 1, 32, cN, devId, nid, "THP_2M", ntag);
                RunCpuBwCase(csv, "P2_NUMA", "CPU_H2D_STNP", CPU_OP_H2D_STNP, hN, vmmHbm.ptr, hN, vmmHbm.ptr, kSz, kSz, 1, 32, cN, devId, nid, "THP_2M", ntag);
                RunCpuBwCase(csv, "P2_NUMA", "CPU_D2H_LDNP", CPU_OP_D2H_LDNP, hN, vmmHbm.ptr, hN, vmmHbm.ptr, kSz, kSz, 1, 32, cN, devId, nid, "THP_2M", ntag);
                RunMteBwCase(csv, "P2_NUMA", "MTE_D2H_E2E", 4U, s1, evS, evE, dHN, plainHbm, dHN, plainHbm, timingDev, sinkDev, kSz, kSz, 65536U, 16U, 1, 0U, devId, nid, "THP_2M", ntag);
                RunMteBwCase(csv, "P2_NUMA", "MTE_H2D_E2E", 2U, s1, evS, evE, dHN, plainHbm, dHN, plainHbm, timingDev, sinkDev, kSz, kSz, 65536U, 16U, 1, 0U, devId, nid, "THP_2M", ntag);
                RunDmaBwCase(csv, "P2_NUMA", "DMA_H2D", 0, s1, s2, evS, evE, hN, plainHbm, hN, plainHbm, kSz, kSz, 1, devId, nid, "THP_2M", ntag);
                RunDmaBwCase(csv, "P2_NUMA", "DMA_D2H", 1, s1, s2, evS, evE, hN, plainHbm, hN, plainHbm, kSz, kSz, 1, devId, nid, "THP_2M", ntag);
                aclrtSynchronizeStream(s1);
                aclrtHostUnregister(hN);
                FreeNumaHost(hN, kSz);
                csv.Flush();
            }
        }

        if (doPage) {
            // 2.5 Page Size & Mapping Path Ablation (true 4KiB vs true 2MiB THP via mmap + VMM_HostNuma)
            std::printf("\n=== [P2.5] Page Size & Mapping Path Ablation (4KiB vs 2MiB THP, 256 MiB) ===\n");
            for (bool useThp : {false, true}) {
                void* hP = AllocNumaHost(kSz, localNuma, useThp);
                size_t hugeKB = CheckSmapsAnonHugeKB(hP);
                std::string ptype = useThp ? "THP_2M" : "PAGE_4K";
                std::string ex = "AnonHugeKB=" + std::to_string(hugeKB);
                std::printf("  [PageCheck %s] AnonHugePages=%zu KB / %zu KB\n", ptype.c_str(), hugeKB, kSz / 1024);
                void* dHP = nullptr;
                aclrtHostRegister(hP, kSz, ACL_HOST_REGISTER_MAPPED, &dHP);
                auto cL = BuildCpuList(localNuma, 32);
                RunCpuBwCase(csv, "P2_PAGE", "CPU_H2D_STNP_SIMD", CPU_OP_H2D_STNP_SIMD, hP, vmmHbm.ptr, hP, vmmHbm.ptr, kSz, kSz, 1, 32, cL, devId, localNuma, ptype, ex);
                RunMteBwCase(csv, "P2_PAGE", "MTE_D2H_E2E", 4U, s1, evS, evE, dHP, plainHbm, dHP, plainHbm, timingDev, sinkDev, kSz, kSz, 65536U, 16U, 1, 0U, devId, localNuma, ptype, ex);
                RunMteBwCase(csv, "P2_PAGE", "MTE_H2D_E2E", 2U, s1, evS, evE, dHP, plainHbm, dHP, plainHbm, timingDev, sinkDev, kSz, kSz, 65536U, 16U, 1, 0U, devId, localNuma, ptype, ex);
                RunDmaBwCase(csv, "P2_PAGE", "DMA_D2H", 1, s1, s2, evS, evE, hP, plainHbm, hP, plainHbm, kSz, kSz, 1, devId, localNuma, ptype, ex);
                aclrtSynchronizeStream(s1);
                aclrtHostUnregister(hP);
                FreeNumaHost(hP, kSz);
                csv.Flush();
            }
            // VMM_HostNuma mapping contrast at 16 MiB (20 samples)
            {
                const size_t kVmmSz = 16ULL << 20;
                aclrtPhysicalMemProp prop{};
                prop.handleType = ACL_MEM_HANDLE_TYPE_NONE;
                prop.allocationType = ACL_MEM_ALLOCATION_TYPE_PINNED;
                prop.memAttr = ACL_MEM_HUGE;
                prop.location = {static_cast<uint32_t>(localNuma), ACL_MEM_LOCATION_TYPE_HOST_NUMA};
                void* vp = nullptr; aclrtDrvMemHandle ph = nullptr;
                if (aclrtReserveMemAddress(&vp, kVmmSz, 0, nullptr, 0) == ACL_SUCCESS &&
                    aclrtMallocPhysical(&ph, kVmmSz, &prop, 0) == ACL_SUCCESS &&
                    aclrtMapMem(vp, kVmmSz, 0, ph, 0) == ACL_SUCCESS) {
                    aclrtMemAccessDesc devDesc{};
                    devDesc.location = {static_cast<uint32_t>(devId), ACL_MEM_LOCATION_TYPE_DEVICE};
                    devDesc.flags = ACL_RT_MEM_ACCESS_FLAGS_READWRITE;
                    if (aclrtMemSetAccess(vp, kVmmSz, &devDesc, 1) == ACL_SUCCESS) {
                        RunMteBwCase(csv, "P2_MAP_PATH", "VMM_HN_MTE_D2H_E2E", 4U, s1, evS, evE, vp, plainHbm, vp, plainHbm, timingDev, sinkDev, kVmmSz, kVmmSz, 65536U, 16U, 1, 0U, devId, localNuma, "VMM_HUGE_2M", "vmm_host_numa");
                        RunMteBwCase(csv, "P2_MAP_PATH", "VMM_HN_MTE_H2D_E2E", 2U, s1, evS, evE, vp, plainHbm, vp, plainHbm, timingDev, sinkDev, kVmmSz, kVmmSz, 65536U, 16U, 1, 0U, devId, localNuma, "VMM_HUGE_2M", "vmm_host_numa");
                    }
                    aclrtSynchronizeStream(s1);
                    aclrtUnmapMem(vp); aclrtFreePhysical(ph); aclrtReleaseMemAddress(vp);
                }
                csv.Flush();
            }
        }

        aclrtSynchronizeStream(s1); aclrtSynchronizeStream(s2);
        aclrtDestroyEvent(evS); aclrtDestroyEvent(evE);
        aclrtFree(sinkDev); aclrtFree(timingDev); aclrtFree(plainHbm);
        aclrtHostUnregister(hostLocal);
        vmmHbm.Free();
        FreeNumaHost(hostLocal, kSz);
        aclrtDestroyStream(s2); aclrtDestroyStream(s1);
        aclrtResetDevice(devId);
    }

    if (doC03 || doC47) {
        int dStart = doC03 ? 0 : 4;
        int dEnd   = doC47 ? 8 : 4;
        std::printf("\n=== [P2.6] Per-Card NPU %d..%d Symmetry Check (256 MiB, Affinity NUMA) ===\n", dStart, dEnd - 1);
        for (int d = dStart; d < dEnd; ++d) {
            int nId = AffinityNumaForNpu(d);
            auto cD = BuildCpuList(nId, 32);
            PinThreadToCpu(cD[0]);
            numa_run_on_node(nId);
            aclrtSetDevice(d);
            aclrtStream sd1 = nullptr, sd2 = nullptr;
            aclrtCreateStream(&sd1); aclrtCreateStream(&sd2);
            aclrtEvent eS = nullptr, eE = nullptr;
            aclrtCreateEvent(&eS); aclrtCreateEvent(&eE);
            void* hD = AllocNumaHost(kSz, nId, true);
            void* dHD = nullptr;
            aclrtHostRegister(hD, kSz, ACL_HOST_REGISTER_MAPPED, &dHD);
            VmmHbmBuf hbmD; hbmD.Alloc(d, kSz);
            void* pHbmD = nullptr; aclrtMalloc(&pHbmD, kSz, ACL_MEM_MALLOC_HUGE_FIRST);
            void* tD = nullptr; void* kD = nullptr;
            aclrtMalloc(&tD, 65536, ACL_MEM_MALLOC_HUGE_FIRST);
            aclrtMalloc(&kD, 65536, ACL_MEM_MALLOC_HUGE_FIRST);
            std::string ex = "card_npu" + std::to_string(d) + "_numa" + std::to_string(nId);
            RunCpuBwCase(csv, "P2_CARDS", "CPU_H2D_STNP_SIMD", CPU_OP_H2D_STNP_SIMD, hD, hbmD.ptr, hD, hbmD.ptr, kSz, kSz, 1, 32, cD, d, nId, "THP_2M", ex);
            RunMteBwCase(csv, "P2_CARDS", "MTE_D2H_E2E", 4U, sd1, eS, eE, dHD, pHbmD, dHD, pHbmD, tD, kD, kSz, kSz, 65536U, 16U, 1, 0U, d, nId, "THP_2M", ex);
            RunMteBwCase(csv, "P2_CARDS", "MTE_H2D_E2E", 2U, sd1, eS, eE, dHD, pHbmD, dHD, pHbmD, tD, kD, kSz, kSz, 65536U, 16U, 1, 0U, d, nId, "THP_2M", ex);
            RunDmaBwCase(csv, "P2_CARDS", "DMA_D2H", 1, sd1, sd2, eS, eE, hD, pHbmD, hD, pHbmD, kSz, kSz, 1, d, nId, "THP_2M", ex);
            aclrtSynchronizeStream(sd1); aclrtSynchronizeStream(sd2);
            aclrtDestroyEvent(eS); aclrtDestroyEvent(eE);
            aclrtFree(kD); aclrtFree(tD); aclrtFree(pHbmD);
            aclrtHostUnregister(hD);
            hbmD.Free();
            FreeNumaHost(hD, kSz);
            aclrtDestroyStream(sd2); aclrtDestroyStream(sd1);
            aclrtResetDevice(d);
            csv.Flush();
        }
    }
}

// =========================================================================
// SUITE 3: P2 Single-Variable Ablations (Threads, AIV, Tile/DoubleBuf, NUMA, PageSize, Per-Card 0..7)
// =========================================================================
static void RunP2Ablation(int devId, const std::string& outCsv)
{
    int localNuma = AffinityNumaForNpu(devId);
    auto cpus64 = BuildCpuList(localNuma, 64);
    PinThreadToCpu(cpus64[0]);
    numa_run_on_node(localNuma);

    aclrtSetDevice(devId);
    aclrtStream s1 = nullptr, s2 = nullptr;
    aclrtCreateStream(&s1); aclrtCreateStream(&s2);
    aclrtEvent evS = nullptr, evE = nullptr;
    aclrtCreateEvent(&evS); aclrtCreateEvent(&evE);

    const size_t kSz = 256ULL << 20;
    void* hostLocal = AllocNumaHost(kSz, localNuma, true);
    void* devHostLocal = nullptr;
    aclrtHostRegister(hostLocal, kSz, ACL_HOST_REGISTER_MAPPED, &devHostLocal);
    VmmHbmBuf vmmHbm;
    vmmHbm.Alloc(devId, kSz);
    void* timingDev = nullptr; void* sinkDev = nullptr;
    aclrtMalloc(&timingDev, 65536, ACL_MEM_MALLOC_HUGE_FIRST);
    aclrtMalloc(&sinkDev, 65536, ACL_MEM_MALLOC_HUGE_FIRST);

    CsvWriter csv(outCsv);

    // 2.1 CPU Thread Scaling: 1,2,4,8,12,16,24,32,48,64
    std::printf("\n=== [P2.1] CPU Thread Scaling (256 MiB, dev=%d, localNuma=%d) ===\n", devId, localNuma);
    for (int nthr : {1, 2, 4, 8, 12, 16, 24, 32, 48, 64}) {
        auto c = BuildCpuList(localNuma, nthr);
        std::string ex = "cpu_thr=" + std::to_string(nthr);
        RunCpuBwCase(csv, "P2_CPU_THR", "CPU_H2D_MEMCPY", CPU_OP_H2D_MEMCPY, hostLocal, vmmHbm.ptr, hostLocal, vmmHbm.ptr, kSz, kSz, 1, nthr, c, devId, localNuma, "THP_2M", ex);
        RunCpuBwCase(csv, "P2_CPU_THR", "CPU_H2D_STP", CPU_OP_H2D_STP, hostLocal, vmmHbm.ptr, hostLocal, vmmHbm.ptr, kSz, kSz, 1, nthr, c, devId, localNuma, "THP_2M", ex);
        RunCpuBwCase(csv, "P2_CPU_THR", "CPU_H2D_STNP", CPU_OP_H2D_STNP, hostLocal, vmmHbm.ptr, hostLocal, vmmHbm.ptr, kSz, kSz, 1, nthr, c, devId, localNuma, "THP_2M", ex);
        RunCpuBwCase(csv, "P2_CPU_THR", "CPU_H2D_STNP_SIMD", CPU_OP_H2D_STNP_SIMD, hostLocal, vmmHbm.ptr, hostLocal, vmmHbm.ptr, kSz, kSz, 1, nthr, c, devId, localNuma, "THP_2M", ex);
        RunCpuBwCase(csv, "P2_CPU_THR", "CPU_D2H_LDNP", CPU_OP_D2H_LDNP, hostLocal, vmmHbm.ptr, hostLocal, vmmHbm.ptr, kSz, kSz, 1, nthr, c, devId, localNuma, "THP_2M", ex);
        csv.Flush();
    }

    // 2.2 AIV Core Scaling: 1,2,4,8,12,16,24,32,48,64
    std::printf("\n=== [P2.2] AIV Core Scaling (256 MiB, tile=64KiB, Ping-Pong) ===\n");
    for (uint32_t aiv : {1U, 2U, 4U, 8U, 12U, 16U, 24U, 32U, 48U, 64U}) {
        std::string ex = "aiv=" + std::to_string(aiv);
        RunMteBwCase(csv, "P2_AIV_SCALE", "MTE_D2H_E2E", 4U, s1, evS, evE, devHostLocal, vmmHbm.ptr, devHostLocal, vmmHbm.ptr, timingDev, sinkDev, kSz, kSz, 65536U, aiv, 1, 0U, devId, localNuma, "THP_2M", ex);
        RunMteBwCase(csv, "P2_AIV_SCALE", "MTE_D2H_MTE3_ONLY", 3U, s1, evS, evE, devHostLocal, vmmHbm.ptr, devHostLocal, vmmHbm.ptr, timingDev, sinkDev, kSz, kSz, 65536U, aiv, 1, 0U, devId, localNuma, "THP_2M", ex);
        RunMteBwCase(csv, "P2_AIV_SCALE", "MTE_H2D_E2E", 2U, s1, evS, evE, devHostLocal, vmmHbm.ptr, devHostLocal, vmmHbm.ptr, timingDev, sinkDev, kSz, kSz, 65536U, aiv, 1, 0U, devId, localNuma, "THP_2M", ex);
        RunMteBwCase(csv, "P2_AIV_SCALE", "MTE_H2D_MTE2_ONLY", 1U, s1, evS, evE, devHostLocal, vmmHbm.ptr, devHostLocal, vmmHbm.ptr, timingDev, sinkDev, kSz, kSz, 65536U, aiv, 1, 0U, devId, localNuma, "THP_2M", ex);
        csv.Flush();
    }

    // 2.3 UB Tile & Single vs Ping-Pong Double Buffer (16 AIV, 256 MiB)
    std::printf("\n=== [P2.3] UB Tile Size & Single vs Double Buffer (256 MiB, 16 AIV) ===\n");
    for (uint32_t tile : {4096U, 8192U, 16384U, 32768U, 65536U, 90112U}) {
        // Align payload to tile * 16
        size_t alignedSz = (kSz / (tile * 16ULL)) * (tile * 16ULL);
        for (uint32_t single : {0U, 1U}) {
            std::string ex = std::string(single ? "single_buf" : "ping_pong") + ";tile=" + std::to_string(tile);
            RunMteBwCase(csv, "P2_TILE_BUF", "MTE_D2H_E2E", 4U, s1, evS, evE, devHostLocal, vmmHbm.ptr, devHostLocal, vmmHbm.ptr, timingDev, sinkDev, alignedSz, alignedSz, tile, 16U, 1, single, devId, localNuma, "THP_2M", ex);
            RunMteBwCase(csv, "P2_TILE_BUF", "MTE_H2D_E2E", 2U, s1, evS, evE, devHostLocal, vmmHbm.ptr, devHostLocal, vmmHbm.ptr, timingDev, sinkDev, alignedSz, alignedSz, tile, 16U, 1, single, devId, localNuma, "THP_2M", ex);
        }
        csv.Flush();
    }

    // 2.4 Host NUMA Affinity Ablation (for dev0: NUMA 3 Local(10), NUMA 2 SameSocket(15), NUMA 1 Remote(20), NUMA 0 Remote(20))
    std::printf("\n=== [P2.4] Host NUMA Affinity Ablation (dev=%d, 256 MiB) ===\n", devId);
    for (int nid : {3, 2, 1, 0}) {
        std::string ntag = (nid == 3) ? "Local_NUMA3_d10" : (nid == 2 ? "SameSock_NUMA2_d15" : (nid == 1 ? "Remote_NUMA1_d20" : "Remote_NUMA0_d20"));
        void* hN = AllocNumaHost(kSz, nid, true);
        void* dHN = nullptr;
        aclrtHostRegister(hN, kSz, ACL_HOST_REGISTER_MAPPED, &dHN);
        auto cN = BuildCpuList(nid, 32);
        RunCpuBwCase(csv, "P2_NUMA", "CPU_H2D_STNP", CPU_OP_H2D_STNP, hN, vmmHbm.ptr, hN, vmmHbm.ptr, kSz, kSz, 1, 32, cN, devId, nid, "THP_2M", ntag);
        RunCpuBwCase(csv, "P2_NUMA", "CPU_D2H_LDNP", CPU_OP_D2H_LDNP, hN, vmmHbm.ptr, hN, vmmHbm.ptr, kSz, kSz, 1, 32, cN, devId, nid, "THP_2M", ntag);
        RunMteBwCase(csv, "P2_NUMA", "MTE_D2H_E2E", 4U, s1, evS, evE, dHN, vmmHbm.ptr, dHN, vmmHbm.ptr, timingDev, sinkDev, kSz, kSz, 65536U, 16U, 1, 0U, devId, nid, "THP_2M", ntag);
        RunMteBwCase(csv, "P2_NUMA", "MTE_H2D_E2E", 2U, s1, evS, evE, dHN, vmmHbm.ptr, dHN, vmmHbm.ptr, timingDev, sinkDev, kSz, kSz, 65536U, 16U, 1, 0U, devId, nid, "THP_2M", ntag);
        RunDmaBwCase(csv, "P2_NUMA", "DMA_H2D", 0, s1, s2, evS, evE, hN, vmmHbm.ptr, hN, vmmHbm.ptr, kSz, kSz, 1, devId, nid, "THP_2M", ntag);
        RunDmaBwCase(csv, "P2_NUMA", "DMA_D2H", 1, s1, s2, evS, evE, hN, vmmHbm.ptr, hN, vmmHbm.ptr, kSz, kSz, 1, devId, nid, "THP_2M", ntag);
        aclrtSynchronizeStream(s1);
        aclrtHostUnregister(hN);
        FreeNumaHost(hN, kSz);
        csv.Flush();
    }

    // 2.5 Page Size & Mapping Path Ablation (4 KiB vs 2 MiB THP vs VMM_HostNuma)
    std::printf("\n=== [P2.5] Page Size & Mapping Path Ablation (4KiB vs 2MiB THP, 256 MiB) ===\n");
    for (bool useThp : {false, true}) {
        void* hP = AllocNumaHost(kSz, localNuma, useThp);
        size_t hugeKB = CheckSmapsAnonHugeKB(hP);
        std::string ptype = useThp ? "THP_2M" : "PAGE_4K";
        std::string ex = "AnonHugeKB=" + std::to_string(hugeKB);
        void* dHP = nullptr;
        aclrtHostRegister(hP, kSz, ACL_HOST_REGISTER_MAPPED, &dHP);
        auto cL = BuildCpuList(localNuma, 32);
        RunCpuBwCase(csv, "P2_PAGE", "CPU_H2D_STNP", CPU_OP_H2D_STNP, hP, vmmHbm.ptr, hP, vmmHbm.ptr, kSz, kSz, 1, 32, cL, devId, localNuma, ptype, ex);
        RunMteBwCase(csv, "P2_PAGE", "MTE_D2H_E2E", 4U, s1, evS, evE, dHP, vmmHbm.ptr, dHP, vmmHbm.ptr, timingDev, sinkDev, kSz, kSz, 65536U, 16U, 1, 0U, devId, localNuma, ptype, ex);
        RunMteBwCase(csv, "P2_PAGE", "MTE_H2D_E2E", 2U, s1, evS, evE, dHP, vmmHbm.ptr, dHP, vmmHbm.ptr, timingDev, sinkDev, kSz, kSz, 65536U, 16U, 1, 0U, devId, localNuma, ptype, ex);
        RunDmaBwCase(csv, "P2_PAGE", "DMA_D2H", 1, s1, s2, evS, evE, hP, vmmHbm.ptr, hP, vmmHbm.ptr, kSz, kSz, 1, devId, localNuma, ptype, ex);
        aclrtSynchronizeStream(s1);
        aclrtHostUnregister(hP);
        FreeNumaHost(hP, kSz);
        csv.Flush();
    }
    // VMM_HostNuma mapping contrast at 16 MiB (20 samples)
    {
        const size_t kVmmSz = 16ULL << 20;
        aclrtPhysicalMemProp prop{};
        prop.handleType = ACL_MEM_HANDLE_TYPE_NONE;
        prop.allocationType = ACL_MEM_ALLOCATION_TYPE_PINNED;
        prop.memAttr = ACL_MEM_HUGE;
        prop.location = {static_cast<uint32_t>(localNuma), ACL_MEM_LOCATION_TYPE_HOST_NUMA};
        void* vp = nullptr; aclrtDrvMemHandle ph = nullptr;
        void* plainHbm = nullptr;
        aclrtMalloc(&plainHbm, kVmmSz, ACL_MEM_MALLOC_HUGE_FIRST);
        if (aclrtReserveMemAddress(&vp, kVmmSz, 0, nullptr, 0) == ACL_SUCCESS &&
            aclrtMallocPhysical(&ph, kVmmSz, &prop, 0) == ACL_SUCCESS &&
            aclrtMapMem(vp, kVmmSz, 0, ph, 0) == ACL_SUCCESS) {
            aclrtMemAccessDesc devDesc{};
            devDesc.location = {static_cast<uint32_t>(devId), ACL_MEM_LOCATION_TYPE_DEVICE};
            devDesc.flags = ACL_RT_MEM_ACCESS_FLAGS_READWRITE;
            if (aclrtMemSetAccess(vp, kVmmSz, &devDesc, 1) == ACL_SUCCESS) {
                RunMteBwCase(csv, "P2_MAP_PATH", "VMM_HN_MTE_D2H_E2E", 4U, s1, evS, evE, vp, plainHbm, vp, plainHbm, timingDev, sinkDev, kVmmSz, kVmmSz, 65536U, 16U, 1, 0U, devId, localNuma, "VMM_HUGE_2M", "vmm_host_numa");
                RunMteBwCase(csv, "P2_MAP_PATH", "VMM_HN_MTE_H2D_E2E", 2U, s1, evS, evE, vp, plainHbm, vp, plainHbm, timingDev, sinkDev, kVmmSz, kVmmSz, 65536U, 16U, 1, 0U, devId, localNuma, "VMM_HUGE_2M", "vmm_host_numa");
            }
            aclrtSynchronizeStream(s1);
            aclrtUnmapMem(vp); aclrtFreePhysical(ph); aclrtReleaseMemAddress(vp);
        }
        aclrtFree(plainHbm);
        csv.Flush();
    }

    aclrtSynchronizeStream(s1); aclrtSynchronizeStream(s2);
    aclrtDestroyEvent(evS); aclrtDestroyEvent(evE);
    aclrtFree(sinkDev); aclrtFree(timingDev);
    aclrtHostUnregister(hostLocal);
    vmmHbm.Free();
    FreeNumaHost(hostLocal, kSz);
    aclrtDestroyStream(s2); aclrtDestroyStream(s1);
    aclrtResetDevice(devId);

    // 2.6 Per-Card NPU 0..7 Symmetry & Slow-Card Check
    std::printf("\n=== [P2.6] Per-Card NPU 0..7 Symmetry Check (256 MiB, Affinity NUMA) ===\n");
    for (int d = 0; d < 8; ++d) {
        int nId = AffinityNumaForNpu(d);
        auto cD = BuildCpuList(nId, 32);
        PinThreadToCpu(cD[0]);
        numa_run_on_node(nId);
        aclrtSetDevice(d);
        aclrtStream sd1 = nullptr, sd2 = nullptr;
        aclrtCreateStream(&sd1); aclrtCreateStream(&sd2);
        aclrtEvent eS = nullptr, eE = nullptr;
        aclrtCreateEvent(&eS); aclrtCreateEvent(&eE);
        void* hD = AllocNumaHost(kSz, nId, true);
        void* dHD = nullptr;
        aclrtHostRegister(hD, kSz, ACL_HOST_REGISTER_MAPPED, &dHD);
        VmmHbmBuf hbmD;
        hbmD.Alloc(d, kSz);
        void* tD = nullptr; void* kD = nullptr;
        aclrtMalloc(&tD, 65536, ACL_MEM_MALLOC_HUGE_FIRST);
        aclrtMalloc(&kD, 65536, ACL_MEM_MALLOC_HUGE_FIRST);
        std::string ex = "card_npu" + std::to_string(d) + "_numa" + std::to_string(nId);
        RunCpuBwCase(csv, "P2_CARDS", "CPU_H2D_STNP", CPU_OP_H2D_STNP, hD, hbmD.ptr, hD, hbmD.ptr, kSz, kSz, 1, 32, cD, d, nId, "THP_2M", ex);
        RunMteBwCase(csv, "P2_CARDS", "MTE_D2H_E2E", 4U, sd1, eS, eE, dHD, hbmD.ptr, dHD, hbmD.ptr, tD, kD, kSz, kSz, 65536U, 16U, 1, 0U, d, nId, "THP_2M", ex);
        RunMteBwCase(csv, "P2_CARDS", "MTE_H2D_E2E", 2U, sd1, eS, eE, dHD, hbmD.ptr, dHD, hbmD.ptr, tD, kD, kSz, kSz, 65536U, 16U, 1, 0U, d, nId, "THP_2M", ex);
        RunDmaBwCase(csv, "P2_CARDS", "DMA_D2H", 1, sd1, sd2, eS, eE, hD, hbmD.ptr, hD, hbmD.ptr, kSz, kSz, 1, d, nId, "THP_2M", ex);
        aclrtSynchronizeStream(sd1); aclrtSynchronizeStream(sd2);
        aclrtDestroyEvent(eS); aclrtDestroyEvent(eE);
        aclrtFree(kD); aclrtFree(tD);
        aclrtHostUnregister(hD);
        hbmD.Free();
        FreeNumaHost(hD, kSz);
        aclrtDestroyStream(sd2); aclrtDestroyStream(sd1);
        aclrtResetDevice(d);
        csv.Flush();
    }
}

// =========================================================================
// SUITE 4: P4 Discrete Random Gather H2D / Scatter D2H (1 GiB Pool)
// =========================================================================
static void RunP4Discrete(int devId, const std::string& outCsv, bool part2Only = false)
{
    int localNuma = AffinityNumaForNpu(devId);
    auto cpus = BuildCpuList(localNuma, 32);
    PinThreadToCpu(cpus[0]);
    numa_run_on_node(localNuma);

    aclrtSetDevice(devId);
    aclrtStream s = nullptr;
    aclrtCreateStream(&s);
    aclrtEvent evS = nullptr, evE = nullptr;
    aclrtCreateEvent(&evS); aclrtCreateEvent(&evE);

    const size_t kPool = 1024ULL << 20;   // 1 GiB Host pool
    const size_t kTransfer = 64ULL << 20; // 64 MiB discrete transfer per iteration
    VmmHbmBuf vmmHbmContig;
    vmmHbmContig.Alloc(devId, kTransfer + (2ULL << 20));
    void* timingDev = nullptr;
    aclrtMalloc(&timingDev, 65536, ACL_MEM_MALLOC_HUGE_FIRST);

    CsvWriter csv(outCsv);
    const std::vector<uint32_t> rowSizes = part2Only ? std::vector<uint32_t>{4096, 14336, 131072}
                                                     : std::vector<uint32_t>{1024, 4096, 14336, 16384, 65536, 131072};

    for (bool useThp : {true, false}) {
        std::string ptype = useThp ? "THP_2M" : "PAGE_4K";
        void* hostPool = AllocNumaHost(kPool, localNuma, useThp);
        void* hostStage = AllocNumaHost(kTransfer + (2ULL << 20), localNuma, useThp);
        size_t hugeKB = CheckSmapsAnonHugeKB(hostPool);
        void* devHostPool = nullptr;
        aclrtHostRegister(hostPool, kPool, ACL_HOST_REGISTER_MAPPED, &devHostPool);
        std::printf("\n=== [P4_DISCRETE] %s (pool=1GiB, AnonHugeKB=%zu) ===\n", ptype.c_str(), hugeKB);

        for (uint32_t rowB : rowSizes) {
            if (!useThp && rowB != 4096 && rowB != 14336) continue;
            if (part2Only && useThp && rowB != 131072) continue;
            uint64_t poolRows = kPool / rowB;
            uint64_t numRows = kTransfer / rowB;
            size_t actualBytes = numRows * rowB;

            // Random unique indices across entire 1 GiB pool
            std::vector<uint32_t> allIdx(poolRows);
            std::iota(allIdx.begin(), allIdx.end(), 0U);
            std::mt19937 rng(20261224U + rowB);
            std::shuffle(allIdx.begin(), allIdx.end(), rng);
            std::vector<uint32_t> idx(allIdx.begin(), allIdx.begin() + numRows);

            void* idxDev = nullptr;
            aclrtMalloc(&idxDev, numRows * sizeof(uint32_t), ACL_MEM_MALLOC_HUGE_FIRST);
            aclrtMemcpy(idxDev, numRows * sizeof(uint32_t), idx.data(), numRows * sizeof(uint32_t), ACL_MEMCPY_HOST_TO_DEVICE);

            std::printf("\n--- P4 row=%u B, numRows=%llu, total=%.2f MiB (%s) ---\n",
                        rowB, (unsigned long long)numRows, actualBytes / (1024.0 * 1024.0), ptype.c_str());

            // 1. MTE Gather H2D & Scatter D2H (16 AIV)
            for (uint32_t dir : {0U, 1U}) {
                const char* cname = (dir == 0U) ? "MTE_GATHER_H2D" : "MTE_SCATTER_D2H";
                uint32_t aiv = 16U;
                std::vector<uint64_t> tHost(aiv * 16, 0);
                std::vector<double> bwDevL, bwEvL;
                for (int it = 0; it < kWarmup + kMeasured; ++it) {
                    double w0 = NowUs();
                    aclrtRecordEvent(evS, s);
                    launch_a5_mte_gather_scatter(aiv, s, devHostPool, vmmHbmContig.ptr, idxDev, timingDev, numRows, rowB, 1, dir);
                    aclrtRecordEvent(evE, s);
                    aclrtSynchronizeStream(s);
                    double wallUs = NowUs() - w0;
                    float evMs = 0.0f; aclrtEventElapsedTime(&evMs, evS, evE);
                    double evUs = evMs * 1000.0;
                    aclrtMemcpy(tHost.data(), aiv * 16 * sizeof(uint64_t), timingDev, aiv * 16 * sizeof(uint64_t), ACL_MEMCPY_DEVICE_TO_HOST);
                    uint64_t minS = UINT64_MAX, maxE = 0;
                    for (uint32_t b = 0; b < aiv; ++b) {
                        if (tHost[b * 16] < minS) minS = tHost[b * 16];
                        if (tHost[b * 16 + 1] > maxE) maxE = tHost[b * 16 + 1];
                    }
                    double devUs = (double)(maxE - minS) / kCyclesPerUs;
                    if (it >= kWarmup) {
                        double bwd = (double)actualBytes / (devUs * 1e3);
                        double bwe = (double)actualBytes / (evUs * 1e3);
                        bwDevL.push_back(bwd); bwEvL.push_back(bwe);
                        csv.Row("P4_DISCRETE", cname, cname, devId, localNuma, ptype, actualBytes, rowB, aiv, 1, 1, it - kWarmup,
                                devUs, evUs, wallUs, bwd, bwe, 0, 0, "rows=" + std::to_string(numRows));
                    }
                }
                Stats sd = ComputeStats(bwDevL), se = ComputeStats(bwEvL);
                std::printf("[%-20s] row=%6u B | Dev=%.2f [%.2f,%.2f] P5=%.2f Ev=%.2f GB/s\n", cname, rowB, sd.med, sd.mn, sd.mx, sd.p5, se.med);
            }

            // 2. CPU Direct MEM Gather H2D (STNP) & Scatter D2H (LDNP) (32 threads)
            for (int dir : {0, 1}) {
                const char* cname = (dir == 0) ? "CPU_GATHER_H2D" : "CPU_SCATTER_D2H";
                int nthr = 32;
                std::vector<double> bwL;
                for (int it = 0; it < kWarmup + kMeasured; ++it) {
                    pthread_barrier_t b1, b2;
                    pthread_barrier_init(&b1, nullptr, nthr);
                    pthread_barrier_init(&b2, nullptr, nthr);
                    double mxUs = 0;
                    std::vector<double> tUs(nthr, 0.0);
                    std::vector<std::thread> ths;
                    for (int t = 0; t < nthr; ++t) {
                        ths.emplace_back([&, t]() {
                            PinThreadToCpu(cpus[t]);
                            uint64_t bR = numRows / nthr, rR = numRows % nthr;
                            uint64_t sR = t * bR + std::min<uint64_t>(t, rR);
                            uint64_t myR = bR + ((uint64_t)t < rR ? 1 : 0);
                            pthread_barrier_wait(&b1);
                            double t0 = NowUs();
                            for (uint64_t k = 0; k < myR; ++k) {
                                uint64_t rId = sR + k;
                                uint64_t pOff = static_cast<uint64_t>(idx[rId]) * rowB;
                                uint64_t cOff = rId * rowB;
                                if (dir == 0) {
                                    CpuWriteStnp(static_cast<uint8_t*>(vmmHbmContig.ptr) + cOff,
                                                 static_cast<const uint8_t*>(hostPool) + pOff, rowB);
                                } else {
                                    CpuReadLdnp(static_cast<uint8_t*>(hostPool) + pOff,
                                                static_cast<const uint8_t*>(vmmHbmContig.ptr) + cOff, rowB);
                                }
                            }
                            tUs[t] = NowUs() - t0;
                            pthread_barrier_wait(&b2);
                        });
                    }
                    for (auto& th : ths) th.join();
                    pthread_barrier_destroy(&b1); pthread_barrier_destroy(&b2);
                    for (double u : tUs) if (u > mxUs) mxUs = u;
                    if (it >= kWarmup) {
                        double bw = (double)actualBytes / (mxUs * 1e3);
                        bwL.push_back(bw);
                        csv.Row("P4_DISCRETE", cname, cname, devId, localNuma, ptype, actualBytes, rowB, nthr, 0, 1, it - kWarmup,
                                mxUs, mxUs, mxUs, bw, bw, 0, 0, "rows=" + std::to_string(numRows));
                    }
                }
                Stats st = ComputeStats(bwL);
                std::printf("[%-20s] row=%6u B | BW=%.2f [%.2f,%.2f] P5=%.2f GB/s\n", cname, rowB, st.med, st.mn, st.mx, st.p5);
            }

            // 3. Multi-call aclrtMemcpyAsync baseline (cap rows to avoid >30s runtime on 1KiB if huge, scale bytes accordingly)
            if (useThp) {
                uint64_t dmaRows = std::min<uint64_t>(numRows, 4096ULL);
                size_t dmaBytes = dmaRows * rowB;
                for (int dir : {0, 1}) {
                    const char* cname = (dir == 0) ? "DMA_MULTI_H2D" : "DMA_MULTI_D2H";
                    auto mk = (dir == 0) ? ACL_MEMCPY_HOST_TO_DEVICE : ACL_MEMCPY_DEVICE_TO_HOST;
                    std::vector<double> bwWL, bwEL;
                    for (int it = 0; it < kWarmup + kMeasured; ++it) {
                        double w0 = NowUs();
                        aclrtRecordEvent(evS, s);
                        for (uint64_t k = 0; k < dmaRows; ++k) {
                            uint64_t pOff = static_cast<uint64_t>(idx[k]) * rowB;
                            uint64_t cOff = k * rowB;
                            if (dir == 0) aclrtMemcpyAsync(static_cast<uint8_t*>(vmmHbmContig.ptr) + cOff, rowB, static_cast<uint8_t*>(hostPool) + pOff, rowB, mk, s);
                            else aclrtMemcpyAsync(static_cast<uint8_t*>(hostPool) + pOff, rowB, static_cast<uint8_t*>(vmmHbmContig.ptr) + cOff, rowB, mk, s);
                        }
                        aclrtRecordEvent(evE, s);
                        aclrtSynchronizeStream(s);
                        double wallUs = NowUs() - w0;
                        float evMs = 0.0f; aclrtEventElapsedTime(&evMs, evS, evE);
                        double evUs = evMs * 1000.0;
                        if (it >= kWarmup) {
                            double bwE = (double)dmaBytes / (evUs * 1e3);
                            double bwW = (double)dmaBytes / (wallUs * 1e3);
                            bwEL.push_back(bwE); bwWL.push_back(bwW);
                            csv.Row("P4_DISCRETE", cname, cname, devId, localNuma, ptype, dmaBytes, rowB, 1, 0, 1, it - kWarmup,
                                    evUs, evUs, wallUs, bwE, bwW, 0, 0, "rows=" + std::to_string(dmaRows));
                        }
                    }
                    Stats sw = ComputeStats(bwWL), se = ComputeStats(bwEL);
                    std::printf("[%-20s] row=%6u B | Wall=%.2f [%.2f,%.2f] Ev=%.2f GB/s (rows=%llu)\n",
                                cname, rowB, sw.med, sw.mn, sw.mx, se.med, (unsigned long long)dmaRows);
                }

                // 4. Host CPU Pack/Unpack + Single Large DMA (realistic engineering baseline)
                for (int dir : {0, 1}) {
                    const char* cname = (dir == 0) ? "DMA_PACK_H2D" : "DMA_UNPACK_D2H";
                    int nthr = 32;
                    std::vector<double> bwL;
                    for (int it = 0; it < kWarmup + kMeasured; ++it) {
                        double w0 = NowUs();
                        if (dir == 0) {
                            std::vector<std::thread> ths;
                            for (int t = 0; t < nthr; ++t) {
                                ths.emplace_back([&, t]() {
                                    PinThreadToCpu(cpus[t]);
                                    uint64_t bR = numRows / nthr, rR = numRows % nthr;
                                    uint64_t sR = t * bR + std::min<uint64_t>(t, rR);
                                    uint64_t myR = bR + ((uint64_t)t < rR ? 1 : 0);
                                    for (uint64_t k = 0; k < myR; ++k) {
                                        uint64_t rId = sR + k;
                                        std::memcpy(static_cast<uint8_t*>(hostStage) + rId * rowB,
                                                    static_cast<const uint8_t*>(hostPool) + static_cast<uint64_t>(idx[rId]) * rowB, rowB);
                                    }
                                });
                            }
                            for (auto& th : ths) th.join();
                            aclrtMemcpyAsync(vmmHbmContig.ptr, actualBytes, hostStage, actualBytes, ACL_MEMCPY_HOST_TO_DEVICE, s);
                            aclrtSynchronizeStream(s);
                        } else {
                            aclrtMemcpyAsync(hostStage, actualBytes, vmmHbmContig.ptr, actualBytes, ACL_MEMCPY_DEVICE_TO_HOST, s);
                            aclrtSynchronizeStream(s);
                            std::vector<std::thread> ths;
                            for (int t = 0; t < nthr; ++t) {
                                ths.emplace_back([&, t]() {
                                    PinThreadToCpu(cpus[t]);
                                    uint64_t bR = numRows / nthr, rR = numRows % nthr;
                                    uint64_t sR = t * bR + std::min<uint64_t>(t, rR);
                                    uint64_t myR = bR + ((uint64_t)t < rR ? 1 : 0);
                                    for (uint64_t k = 0; k < myR; ++k) {
                                        uint64_t rId = sR + k;
                                        std::memcpy(static_cast<uint8_t*>(hostPool) + static_cast<uint64_t>(idx[rId]) * rowB,
                                                    static_cast<const uint8_t*>(hostStage) + rId * rowB, rowB);
                                    }
                                });
                            }
                            for (auto& th : ths) th.join();
                        }
                        double wallUs = NowUs() - w0;
                        if (it >= kWarmup) {
                            double bw = (double)actualBytes / (wallUs * 1e3);
                            bwL.push_back(bw);
                            csv.Row("P4_DISCRETE", cname, cname, devId, localNuma, ptype, actualBytes, rowB, nthr, 0, 1, it - kWarmup,
                                    wallUs, wallUs, wallUs, bw, bw, 0, 0, "rows=" + std::to_string(numRows));
                        }
                    }
                    Stats st = ComputeStats(bwL);
                    std::printf("[%-20s] row=%6u B | Wall=%.2f [%.2f,%.2f] P5=%.2f GB/s\n", cname, rowB, st.med, st.mn, st.mx, st.p5);
                }
            }
            aclrtFree(idxDev);
            csv.Flush();
        }
        aclrtSynchronizeStream(s);
        aclrtHostUnregister(hostPool);
        FreeNumaHost(hostStage, kTransfer + (2ULL << 20));
        FreeNumaHost(hostPool, kPool);
    }

    aclrtDestroyEvent(evS); aclrtDestroyEvent(evE);
    aclrtFree(timingDev);
    vmmHbmContig.Free();
    aclrtDestroyStream(s);
}

// =========================================================================
// SUITE 5: P3 Multi-Card Concurrent Worker (Coordinated via shared mmap barrier)
// =========================================================================
struct ShmBarrier {
    pthread_barrier_t bar;
    std::atomic<int> ready;
};

static void RunP3Worker(int devId, int cpuOffset, int cpuCount, const std::string& mode,
                        const std::string& shmPath, const std::string& outJson)
{
    int localNuma = AffinityNumaForNpu(devId);
    int baseCpu = localNuma * 48 + cpuOffset;
    std::vector<int> cpus;
    for (int i = 0; i < cpuCount; ++i) cpus.push_back(baseCpu + i);
    PinThreadToCpu(cpus[0]);
    numa_run_on_node(localNuma);

    aclrtSetDevice(devId);
    aclrtStream s = nullptr;
    aclrtCreateStream(&s);
    aclrtEvent evS = nullptr, evE = nullptr;
    aclrtCreateEvent(&evS); aclrtCreateEvent(&evE);

    const size_t kSz = 256ULL << 20;
    void* hostA = AllocNumaHost(kSz, localNuma, true);
    void* hostB = AllocNumaHost(kSz, localNuma, true);
    void* devHostA = nullptr; void* devHostB = nullptr;
    aclrtHostRegister(hostA, kSz, ACL_HOST_REGISTER_MAPPED, &devHostA);
    aclrtHostRegister(hostB, kSz, ACL_HOST_REGISTER_MAPPED, &devHostB);

    VmmHbmBuf hbmA;
    hbmA.Alloc(devId, kSz);
    void* plainHbmB = nullptr;
    aclrtMalloc(&plainHbmB, kSz, ACL_MEM_MALLOC_HUGE_FIRST);
    void* timingDev = nullptr; void* sinkDev = nullptr;
    aclrtMalloc(&timingDev, 65536, ACL_MEM_MALLOC_HUGE_FIRST);
    aclrtMalloc(&sinkDev, 65536, ACL_MEM_MALLOC_HUGE_FIRST);

    int fd = open(shmPath.c_str(), O_RDWR);
    auto* shm = reinterpret_cast<ShmBarrier*>(mmap(nullptr, sizeof(ShmBarrier), PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0));
    close(fd);

    std::vector<double> wallUsL, devUsL, h2dGbpsL, d2hGbpsL;
    uint64_t tHost[16 * 16]{};

    for (int it = 0; it < kWarmup + kMeasured; ++it) {
        pthread_barrier_wait(&shm->bar);
        double w0 = NowUs();
        double devUs = 0.0, hG = 0.0, dG = 0.0;

        if (mode == "CPU_H2D_STNP") {
            pthread_barrier_t b1, b2;
            pthread_barrier_init(&b1, nullptr, cpuCount);
            pthread_barrier_init(&b2, nullptr, cpuCount);
            std::vector<std::thread> ths;
            size_t total64 = kSz / 64;
            for (int t = 0; t < cpuCount; ++t) {
                ths.emplace_back([&, t]() {
                    PinThreadToCpu(cpus[t]);
                    size_t b64 = total64 / cpuCount, r64 = total64 % cpuCount;
                    size_t my64 = b64 + ((size_t)t < r64 ? 1 : 0);
                    size_t off = (t * b64 + std::min<size_t>(t, r64)) * 64;
                    pthread_barrier_wait(&b1);
                    CpuWriteStnp(static_cast<uint8_t*>(hbmA.ptr) + off, static_cast<const uint8_t*>(hostA) + off, my64 * 64);
                    pthread_barrier_wait(&b2);
                });
            }
            for (auto& th : ths) th.join();
            pthread_barrier_destroy(&b1); pthread_barrier_destroy(&b2);
            devUs = NowUs() - w0;
            hG = (double)kSz / (devUs * 1e3);
        } else if (mode == "MTE_D2H_E2E" || mode == "MTE_H2D_E2E") {
            uint32_t km = (mode == "MTE_D2H_E2E") ? 4U : 2U;
            aclrtRecordEvent(evS, s);
            launch_a5_mte_bw(16U, s, devHostA, plainHbmB, devHostB, plainHbmB, timingDev, sinkDev, kSz, kSz, 65536U, 1, km, 0U);
            aclrtRecordEvent(evE, s);
            aclrtSynchronizeStream(s);
            aclrtMemcpy(tHost, sizeof(tHost), timingDev, sizeof(tHost), ACL_MEMCPY_DEVICE_TO_HOST);
            uint64_t minS = UINT64_MAX, maxE = 0;
            for (int b = 0; b < 16; ++b) {
                if (tHost[b * 16] < minS) minS = tHost[b * 16];
                if (tHost[b * 16 + 1] > maxE) maxE = tHost[b * 16 + 1];
            }
            devUs = (double)(maxE - minS) / kCyclesPerUs;
            if (km == 4U) dG = (double)kSz / (devUs * 1e3); else hG = (double)kSz / (devUs * 1e3);
        } else if (mode == "HETERO_BIDIR") {
            pthread_barrier_t b1, b2;
            pthread_barrier_init(&b1, nullptr, cpuCount + 1);
            pthread_barrier_init(&b2, nullptr, cpuCount + 1);
            std::vector<double> tUs(cpuCount, 0.0);
            std::vector<std::thread> ths;
            size_t total64 = kSz / 64;
            for (int t = 0; t < cpuCount; ++t) {
                ths.emplace_back([&, t]() {
                    PinThreadToCpu(cpus[t]);
                    size_t b64 = total64 / cpuCount, r64 = total64 % cpuCount;
                    size_t my64 = b64 + ((size_t)t < r64 ? 1 : 0);
                    size_t off = (t * b64 + std::min<size_t>(t, r64)) * 64;
                    pthread_barrier_wait(&b1);
                    double ct0 = NowUs();
                    CpuWriteStnp(static_cast<uint8_t*>(hbmA.ptr) + off, static_cast<const uint8_t*>(hostA) + off, my64 * 64);
                    tUs[t] = NowUs() - ct0;
                    pthread_barrier_wait(&b2);
                });
            }
            pthread_barrier_wait(&b1);
            aclrtRecordEvent(evS, s);
            launch_a5_mte_bw(16U, s, devHostB, plainHbmB, devHostB, plainHbmB, timingDev, sinkDev, kSz, kSz, 65536U, 2, 4U, 0U);
            aclrtRecordEvent(evE, s);
            aclrtSynchronizeStream(s);
            pthread_barrier_wait(&b2);
            for (auto& th : ths) th.join();
            pthread_barrier_destroy(&b1); pthread_barrier_destroy(&b2);
            double cMax = 0; for (double u : tUs) if (u > cMax) cMax = u;
            aclrtMemcpy(tHost, sizeof(tHost), timingDev, sizeof(tHost), ACL_MEMCPY_DEVICE_TO_HOST);
            uint64_t minS = UINT64_MAX, maxE = 0;
            for (int b = 0; b < 16; ++b) {
                if (tHost[b * 16] < minS) minS = tHost[b * 16];
                if (tHost[b * 16 + 1] > maxE) maxE = tHost[b * 16 + 1];
            }
            devUs = (double)(maxE - minS) / kCyclesPerUs;
            hG = (double)kSz / (cMax * 1e3);
            dG = (2.0 * kSz) / (devUs * 1e3);
        } else if (mode == "DMA_H2D" || mode == "DMA_D2H") {
            auto mk = (mode == "DMA_H2D") ? ACL_MEMCPY_HOST_TO_DEVICE : ACL_MEMCPY_DEVICE_TO_HOST;
            void* dst = (mode == "DMA_H2D") ? plainHbmB : hostA;
            void* src = (mode == "DMA_H2D") ? hostA : plainHbmB;
            aclrtRecordEvent(evS, s);
            aclrtMemcpyAsync(dst, kSz, src, kSz, mk, s);
            aclrtRecordEvent(evE, s);
            aclrtSynchronizeStream(s);
            float ms = 0.0f; aclrtEventElapsedTime(&ms, evS, evE);
            devUs = ms * 1000.0;
            if (mode == "DMA_H2D") hG = (double)kSz / (devUs * 1e3); else dG = (double)kSz / (devUs * 1e3);
        }
        double wallUs = NowUs() - w0;
        pthread_barrier_wait(&shm->bar);
        if (it >= kWarmup) {
            wallUsL.push_back(wallUs);
            devUsL.push_back(devUs);
            h2dGbpsL.push_back(hG);
            d2hGbpsL.push_back(dG);
        }
    }

    // Write per-worker JSON
    std::ofstream jf(outJson);
    jf << "{\"dev_id\":" << devId << ",\"numa_id\":" << localNuma << ",\"cpu_count\":" << cpuCount
       << ",\"mode\":\"" << mode << "\",\"payload_bytes\":" << kSz
       << ",\"bytes_per_iter\":" << (mode == "HETERO_BIDIR" ? (3ULL * kSz) : kSz)
       << ",\"wall_us\":[";
    for (size_t i = 0; i < wallUsL.size(); ++i) jf << (i ? "," : "") << wallUsL[i];
    jf << "],\"dev_us\":[";
    for (size_t i = 0; i < devUsL.size(); ++i) jf << (i ? "," : "") << devUsL[i];
    jf << "],\"h2d_gbps\":[";
    for (size_t i = 0; i < h2dGbpsL.size(); ++i) jf << (i ? "," : "") << h2dGbpsL[i];
    jf << "],\"d2h_gbps\":[";
    for (size_t i = 0; i < d2hGbpsL.size(); ++i) jf << (i ? "," : "") << d2hGbpsL[i];
    jf << "]}\n";
    jf.close();

    munmap(shm, sizeof(ShmBarrier));
    aclrtSynchronizeStream(s);
    aclrtDestroyEvent(evS); aclrtDestroyEvent(evE);
    aclrtFree(sinkDev); aclrtFree(timingDev);
    aclrtHostUnregister(hostA); aclrtHostUnregister(hostB);
    aclrtFree(plainHbmB); hbmA.Free();
    FreeNumaHost(hostB, kSz); FreeNumaHost(hostA, kSz);
    aclrtDestroyStream(s);
}

// Re-check 256/512 MiB MTE BIDIR & HETERO_BIDIR using plain aclrtMalloc HBM for MTE (no dual VMM SetAccess overhead)
static void RunP1BidirFix(int devId, const std::string& outCsv)
{
    int localNuma = AffinityNumaForNpu(devId);
    auto cpus = BuildCpuList(localNuma, 32);
    PinThreadToCpu(cpus[0]);
    numa_run_on_node(localNuma);
    aclrtSetDevice(devId);
    aclrtStream s = nullptr; aclrtCreateStream(&s);
    aclrtEvent evS = nullptr, evE = nullptr;
    aclrtCreateEvent(&evS); aclrtCreateEvent(&evE);

    const size_t kMax = 512ULL << 20;
    void* hostA = AllocNumaHost(kMax, localNuma, true);
    void* hostB = AllocNumaHost(kMax, localNuma, true);
    void* devHostA = nullptr; void* devHostB = nullptr;
    aclrtHostRegister(hostA, kMax, ACL_HOST_REGISTER_MAPPED, &devHostA);
    aclrtHostRegister(hostB, kMax, ACL_HOST_REGISTER_MAPPED, &devHostB);

    VmmHbmBuf vmmHbmA; vmmHbmA.Alloc(devId, kMax);
    void* plainHbmA = nullptr; void* plainHbmB = nullptr;
    aclrtMalloc(&plainHbmA, kMax, ACL_MEM_MALLOC_HUGE_FIRST);
    aclrtMalloc(&plainHbmB, kMax, ACL_MEM_MALLOC_HUGE_FIRST);
    void* timingDev = nullptr; void* sinkDev = nullptr;
    aclrtMalloc(&timingDev, 65536, ACL_MEM_MALLOC_HUGE_FIRST);
    aclrtMalloc(&sinkDev, 65536, ACL_MEM_MALLOC_HUGE_FIRST);

    CsvWriter csv(outCsv);
    for (size_t sz : {256ULL << 20, 512ULL << 20}) {
        std::printf("\n--- P1_BIDIR_PLAIN_HBM sz=%zu ---\n", sz);
        RunMteBwCase(csv, "P1_PLAIN", "MTE_D2H_E2E_PLAIN", 4U, s, evS, evE, devHostB, plainHbmB, devHostB, plainHbmB, timingDev, sinkDev, sz, sz, 65536U, 16U, 1, 0U, devId, localNuma, "THP_2M", "plain_hbm");
        RunMteBwCase(csv, "P1_PLAIN", "MTE_H2D_E2E_PLAIN", 2U, s, evS, evE, devHostA, plainHbmA, devHostA, plainHbmA, timingDev, sinkDev, sz, sz, 65536U, 16U, 1, 0U, devId, localNuma, "THP_2M", "plain_hbm");
        RunMteBwCase(csv, "P1_PLAIN", "MTE_BIDIR_SPLIT_PLAIN", 5U, s, evS, evE, devHostA, plainHbmA, devHostB, plainHbmB, timingDev, sinkDev, sz, sz, 65536U, 32U, 1, 0U, devId, localNuma, "THP_2M", "plain_hbm");
        RunMteBwCase(csv, "P1_PLAIN", "MTE_BIDIR_SAME_E2E_PLAIN", 6U, s, evS, evE, devHostA, plainHbmA, devHostB, plainHbmB, timingDev, sinkDev, sz, sz, 32768U, 16U, 1, 0U, devId, localNuma, "THP_2M", "plain_hbm");
        RunHeteroBidirCase(csv, "P1_PLAIN", "HETERO_BIDIR_E2E_PLAIN", 4U, s, evS, evE, hostA, vmmHbmA.ptr, devHostB, plainHbmB, timingDev, sinkDev, sz, sz, 65536U, 16U, 32, cpus, 1, 2, devId, localNuma, "THP_2M", "plain_hbm_d2h");
        csv.Flush();
    }
    aclrtSynchronizeStream(s);
    aclrtDestroyEvent(evS); aclrtDestroyEvent(evE);
    aclrtFree(sinkDev); aclrtFree(timingDev);
    aclrtFree(plainHbmB); aclrtFree(plainHbmA); vmmHbmA.Free();
    aclrtHostUnregister(hostB); aclrtHostUnregister(hostA);
    FreeNumaHost(hostB, kMax); FreeNumaHost(hostA, kMax);
    aclrtDestroyStream(s);
}

int main(int argc, char** argv)
{
    std::string suite = "p1_bw";
    int devId = 0;
    std::string outPath = "/tmp/bench.csv";
    int cpuOffset = 0, cpuCount = 12;
    std::string p3Mode = "MTE_D2H_E2E", shmPath = "";

    for (int i = 1; i < argc; ++i) {
        std::string a = argv[i];
        if (a == "--suite" && i + 1 < argc) suite = argv[++i];
        else if (a == "--dev" && i + 1 < argc) devId = std::atoi(argv[++i]);
        else if (a == "--out" && i + 1 < argc) outPath = argv[++i];
        else if (a == "--cpu-offset" && i + 1 < argc) cpuOffset = std::atoi(argv[++i]);
        else if (a == "--cpu-count" && i + 1 < argc) cpuCount = std::atoi(argv[++i]);
        else if (a == "--p3-mode" && i + 1 < argc) p3Mode = argv[++i];
        else if (a == "--shm" && i + 1 < argc) shmPath = argv[++i];
    }

    aclError ret = aclInit(nullptr);
    if (ret != ACL_SUCCESS) {
        std::fprintf(stderr, "aclInit failed: %d\n", (int)ret);
        return 1;
    }

    if (suite == "p1_bw") {
        RunP1Bw(devId, outPath);
        aclrtResetDevice(devId);
    } else if (suite == "p1_bidir_fix") {
        RunP1BidirFix(devId, outPath);
        aclrtResetDevice(devId);
    } else if (suite == "p1_lat") {
        RunP1Lat(devId, outPath);
        aclrtResetDevice(devId);
    } else if (suite == "p2_ablation") {
        RunP2Ablation(devId, outPath);
    } else if (suite == "p2_part2") {
        RunP2Part2(devId, outPath, "all");
    } else if (suite == "p2_tile_a") {
        RunP2Part2(devId, outPath, "tile_a");
    } else if (suite == "p2_tile_b") {
        RunP2Part2(devId, outPath, "tile_b");
    } else if (suite == "p2_numa") {
        RunP2Part2(devId, outPath, "numa");
    } else if (suite == "p2_page") {
        RunP2Part2(devId, outPath, "page");
    } else if (suite == "p2_cards_03") {
        RunP2Part2(devId, outPath, "cards_03");
    } else if (suite == "p2_cards_47") {
        RunP2Part2(devId, outPath, "cards_47");
    } else if (suite == "p4_discrete") {
        RunP4Discrete(devId, outPath, false);
        aclrtResetDevice(devId);
    } else if (suite == "p4_part2") {
        RunP4Discrete(devId, outPath, true);
        aclrtResetDevice(devId);
    } else if (suite == "p3_worker") {
        RunP3Worker(devId, cpuOffset, cpuCount, p3Mode, shmPath, outPath);
        aclrtResetDevice(devId);
    } else if (suite == "p3_init_shm") {
        int n = devId; // pass count via --dev
        int fd = open(shmPath.c_str(), O_CREAT | O_RDWR | O_TRUNC, 0666);
        ftruncate(fd, sizeof(ShmBarrier));
        auto* shm = reinterpret_cast<ShmBarrier*>(mmap(nullptr, sizeof(ShmBarrier), PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0));
        pthread_barrierattr_t attr;
        pthread_barrierattr_init(&attr);
        pthread_barrierattr_setpshared(&attr, PTHREAD_PROCESS_SHARED);
        pthread_barrier_init(&shm->bar, &attr, n);
        pthread_barrierattr_destroy(&attr);
        shm->ready.store(0);
        munmap(shm, sizeof(ShmBarrier));
        close(fd);
    } else {
        std::fprintf(stderr, "Unknown suite: %s\n", suite.c_str());
        aclFinalize();
        return 2;
    }

    aclFinalize();
    return 0;
}
