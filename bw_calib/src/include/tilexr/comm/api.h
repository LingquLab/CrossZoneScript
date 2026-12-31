/*
 * Copyright (c) 2026 TileXR Project.
 */

/*
 * 功能：声明 Host 侧 communicator、CommArgs、magic 轮次及传输资源接口。
 * 调用关系：应用和 collectives/EP Host 代码使用此接口；comm_wrap.cpp 转发到 TileXRComm，RDMA API 由 tilexr/comm/rdma/api.h 提供。
 * 资源与生命周期：TileXRCommPtr 是 opaque handle，由初始化接口返回，交给 TileXRCommDestroy 销毁。
 *
 * Purpose: Declare Host interfaces for communicators, CommArgs, magic rounds and transport resources.
 * Calls: Applications and collectives/EP Host code use comm_wrap.cpp and TileXRComm; tilexr/comm/rdma/api.h supplies RDMA APIs.
 * Lifetime: Initialization returns TileXRCommPtr as an opaque handle; callers destroy it through TileXRCommDestroy.
 */
#ifndef TILEXR_API_H
#define TILEXR_API_H

#include <tilexr/comm/rdma/api.h>

#ifdef __cplusplus
#include <cstddef>
#include <cstdint>
#include <tilexr/comm/args.h>
#include <tilexr/comm/udma/fullmesh.h>
#include <tilexr/comm/udma/registry.h>
#else
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
typedef uint8_t *GM_ADDR;
#endif

#ifdef __cplusplus
extern "C" {
#endif // __cplusplus

typedef void *TileXRCommPtr;
typedef uint32_t TileXRUDMAMemHandle;
typedef uint32_t TileXRUDMAProfileHandle;
#define TILEXRUNIQUE_ID_BYTES 128
typedef struct { char internal[TILEXRUNIQUE_ID_BYTES]; } TileXRUniqueId;

int TileXRGetUniqueId(TileXRUniqueId *uniqueId, int commDomain);

int TileXRCommInitRankLocal(int rankSize, int rank, TileXRCommPtr *comm);

int TileXRCommInitRank(TileXRUniqueId commId, int rankSize, int rank, TileXRCommPtr *comm);

int TileXRCommInitRankWithCustDomainSize(int commDomain, int bufferSize, int rankSize, int rank, TileXRCommPtr *comm);

int TileXRCommInitRankWithDomain(int commDomain, int rankSize, int rank, TileXRCommPtr *comm);

// Use a commDomain distinct from every concurrently active non-shared communicator.
int TileXRCommInitRankWithSharedQpDomain(int commDomain, int rankSize, int rank, TileXRCommPtr *comm);

// Creates an isolated peer-memory domain without Credit, UDMA, Fullmesh, or SDMA resources.
int TileXRCommInitRankMemoryDomain(int commDomain, int rankSize, int rank, TileXRCommPtr *comm);

// bufferSize is the data capacity in MiB (>=1), excluding the 4 MiB flag area.
// All ranks in this domain must use the same size. The default API above stays at 8 MiB.
int TileXRCommInitRankMemoryDomainWithSize(
    int commDomain, int bufferSize, int rankSize, int rank, TileXRCommPtr *comm);

#ifdef __cplusplus
int TileXRGetCommArgsDev(TileXRCommPtr comm, GM_ADDR &commArgsPtr);

int TileXRGetCommArgsHost(TileXRCommPtr comm, TileXR::CommArgs *&commArgsPtr);
#endif

int TileXRCommNextMagic(TileXRCommPtr comm, int64_t *magic);

int TileXRUDMARegister(TileXRCommPtr comm, GM_ADDR localPtr, size_t bytes, TileXRUDMAMemHandle *handle);

int TileXRUDMAUnregister(TileXRCommPtr comm, TileXRUDMAMemHandle handle);

int TileXRUDMAProfileRegister(TileXRCommPtr comm, const TileXR::TileXRUDMAProfileDesc *desc,
    TileXRUDMAProfileHandle *handle);

int TileXRUDMAProfileUnregister(TileXRCommPtr comm, TileXRUDMAProfileHandle handle);

int TileXRUDMAProfileQuery(TileXRCommPtr comm, TileXRUDMAProfileHandle handle,
    TileXR::TileXRUDMAProfileView *view);

int TileXRUDMAGetQpCount(TileXRCommPtr comm, uint32_t *qpCount);

/* 共享网络 QP 按连续的 6 口段与 2 口段编号，计数不包含分组 profile 的同机本地 QP。 */
int TileXRUDMAGetSharedQpPortCounts(TileXRCommPtr comm, uint32_t *sixPortQps, uint32_t *twoPortQps);

int TileXRUDMAFullmeshQuery(TileXRCommPtr comm,
    TileXR::TileXRUDMAFullmeshHostView *view);

#ifdef __cplusplus
int TileXRGetUDMARegistryDev(TileXRCommPtr comm, GM_ADDR &registryPtr);

int TileXRGetUDMARegistryHost(TileXRCommPtr comm, const TileXR::TileXRUDMARegistry **registry);
#endif

int TileXRSDMAAvailable(TileXRCommPtr comm, bool *available);

int TileXRGetSDMAWorkspaceDev(TileXRCommPtr comm, GM_ADDR *workspace);

void TileXRPrintDFX2Log(TileXRCommPtr comm);

int TileXRCommInit(int rank, int rankSize, TileXRCommPtr *comms);

int TileXRCommInitAll(uint32_t ndev, int32_t* devices, TileXRCommPtr *comms);

int TileXRCommInitThread(int rank, int rankSize, const char *uid, TileXRCommPtr *comms);

int TileXRCommDestroy(TileXRCommPtr comm);

#ifdef __cplusplus
}
#endif // __cplusplus
#endif // TILEXR_API_H
