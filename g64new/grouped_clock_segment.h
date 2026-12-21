/*
 * Copyright (c) 2026 TileXR Project.
 * 64P 物理环的 MPI 驱动可在两段 AllToAll 之间调用此接口，统一下一段参考起点。
 * 每个进程只驱动一个 rank。调用方持有已校准的模型、原 stream 和独占的设备时间戳槽。
 */
#ifndef TILEXR_GROUPED_CLOCK_SEGMENT_H
#define TILEXR_GROUPED_CLOCK_SEGMENT_H

#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstdint>
#include <mpi.h>
#include <acl/acl_rt.h>
#include <tilexr/collectives.h>
#include <tilexr/diagnostics/timestamp.h>

namespace TileXRGroupedClock {

struct Boundary {
    int64_t latest = 0;       // 全域最后一个段末标记的参考 cycle
    int64_t next = 0;         // 下一段统一参考 cycle
    uint64_t localBase = 0;   // 已写入本进程环境的起点
};

// 所有 rank 按相同的非零标记号调用。planned 是上一段起点加该段轮数乘公共周期。
// guard 为参考 cycle，覆盖标记到下一次提交的预估开销。非零返回时停止整批。
inline int Realign(MPI_Comm world, TileXRCommPtr comm, aclrtStream stream,
    const TileXRClockDriftModel &model, TileXRTimestampRecord *deviceSlot,
    int64_t marker, int64_t planned, int64_t guard, Boundary &out)
{
    out = {};
    int size = 0, rank = 0;
    if (MPI_Comm_size(world, &size) != MPI_SUCCESS || size != 64 ||
        MPI_Comm_rank(world, &rank) != MPI_SUCCESS) return -1;

    // Check 同步同一 stream，也读取整个已提交前缀的锁存错误。失败仍参加全域判定。
    TileXRTimestampRecord stamp {};
    int64_t reference = 0;
    const bool valid = marker > 0 && planned > 0 && guard > 0 && guard <= 1990000000LL &&
        model.rank == rank && model.cyclesPerSecond <= INT64_MAX &&
        deviceSlot && stream && comm;
    const bool posted = valid && TileXRRecordTimestamp(stream, static_cast<uint64_t>(marker),
        deviceSlot) == TileXR::TILEXR_SUCCESS;
    const bool drained = comm && TileXRCheckA5AllToAll(comm) == TileXR::TILEXR_SUCCESS;
    const bool ok = posted && drained &&
        aclrtMemcpy(&stamp, sizeof(stamp), deviceSlot, sizeof(stamp),
            ACL_MEMCPY_DEVICE_TO_HOST) == ACL_SUCCESS &&
        stamp.recordId == static_cast<uint64_t>(marker) &&
        TileXRClockCorrectCycle(&model, stamp.localCycle, &reference) == TileXR::TILEXR_SUCCESS &&
        reference > 0;

    // 同轮交换最大值和取负后的最小值，拒绝段号、参考计划、频率或余量不一致。
    const int64_t hz = valid ? static_cast<int64_t>(model.cyclesPerSecond) : 0;
    int64_t values[] = {ok ? 0 : 1, reference, marker, valid ? -marker : 0,
        planned, valid ? -planned : 0, guard, valid ? -guard : 0, hz, -hz};
    if (MPI_Allreduce(MPI_IN_PLACE, values, 10, MPI_INT64_T, MPI_MAX, world) != MPI_SUCCESS)
        return -2;
    if (values[0]) return -3;
    for (int i = 2; i < 10; i += 2) {
        if (values[i] != -values[i + 1]) return -4;
    }
    out.latest = values[1];
    if (out.latest > INT64_MAX - guard) return -5;
    out.next = out.latest + guard;
    if (out.next < planned) out.next = planned;

    // 对同一参考时刻反解，向上取整避免提前。保留原来的 T0、T1、窗口、magic 和面号。
    const long double anchor = model.anchorCycle;
    const long double local = std::ceil(anchor +
        (static_cast<long double>(out.next) - anchor - model.offsetCycles) /
        (1.0L + model.rateCorrection));
    int failed = 1;
    if (std::isfinite(local) && local > stamp.localCycle && local < std::ldexp(1.0L, 64)) {
        out.localBase = static_cast<uint64_t>(local);
        char text[32];
        std::snprintf(text, sizeof(text), "%llu", static_cast<unsigned long long>(out.localBase));
        failed = ::setenv("TILEXR_A5_BASE_CYCLE", text, 1) != 0;
    }
    // 任何卡设置失败时，其余卡也不得进入下一段。
    if (MPI_Allreduce(MPI_IN_PLACE, &failed, 1, MPI_INT, MPI_MAX, world) != MPI_SUCCESS)
        return -6;
    return failed ? -7 : 0;
}

} // namespace TileXRGroupedClock
#endif
