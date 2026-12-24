// Copyright (c) 2026 TileXR Project.
// Host-only transport for exercising the real batch kernel against a delayed SQ.
#pragma once

#include <cstdint>
#include <cstring>

#define __aicore__
#define __gm__
#define __ubuf__
using event_t = int;
enum { PIPE_ALL, PIPE_MTE2, PIPE_MTE3, PIPE_S, DSB_DDR, EVENT_ID0 };
inline void pipe_barrier(int) {}
inline void dsb(int) {}
inline void set_flag(int, int, event_t) {}
inline void wait_flag(int, int, event_t) {}

void Publish(uint32_t* dst, const uint32_t* src, uint32_t bytes);
void Progress();
inline void copy_ubuf_to_gm_align_v2(uint32_t* dst, uint32_t* src, int, int,
                                    uint32_t bytes, int, int, int)
{
    Publish(dst, src, bytes);
}
inline void copy_gm_to_ubuf_align_v2(uint32_t* dst, uint32_t* src, int, int,
                                    uint32_t bytes, int, int, bool, int, int, int)
{
    Progress();
    std::memcpy(dst, src, bytes);
}

namespace AscendC {
enum class CacheLine { SINGLE_CACHE_LINE };
enum class DcciDst { CACHELINE_OUT };
enum class HardEvent { MTE2_MTE3, MTE3_MTE2 };
template<class T> struct GlobalTensor {
    T* data;
    void SetGlobalBuffer(T* p) { data = p; }
};
template<class T> struct LocalTensor { T* data; };
template<class T> struct DataCopyPadExtParams { bool pad; int a, b, c; };
struct DataCopyExtParams { int count; uint32_t bytes; int a, b, c; };
template<class T, CacheLine, DcciDst> void DataCacheCleanAndInvalid(GlobalTensor<T>) {}
template<HardEvent> void SetFlag(int) {}
template<HardEvent> void WaitFlag(int) {}
template<int> void PipeBarrier() {}
template<class A, class B, class... Rest>
void DataCopyPad(A dst, B src, DataCopyExtParams spec, Rest...)
{
    std::memcpy(dst.data, src.data, spec.bytes);
}
template<class T> T AtomicCas(T* p, T expected, T value)
{
    T old = *p;
    if (old == expected) *p = value;
    return old;
}
inline uint64_t GetSystemCycle()
{
    static uint64_t now = 0;
    return now += 1000000000ULL;
}
} // namespace AscendC
