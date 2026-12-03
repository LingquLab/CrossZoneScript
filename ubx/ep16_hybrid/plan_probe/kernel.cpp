#include "kernel_operator.h"
#include "ubx/ep16_vector_plan.h"

extern "C" __global__ __aicore__ void ubx_ep16_plan_probe(GM_ADDR input, GM_ADDR output,
    uint32_t bs, uint32_t source, uint32_t percent) {
    using namespace AscendC;
    using TileXR::RdmaDeviceDetail::Sync;
    constexpr uint32_t stride=32U+4096U+1024U;
    TPipe pipe;
    TBuf<QuePosition::VECCALC> workspace;
    pipe.InitBuffer(workspace,ubx::kLocalWorkspaceBytes);
    const auto w=workspace.Get<uint8_t>();
    GlobalTensor<uint8_t> routes;
    const uint32_t bytes=bs*ubx::kTopK*4U;
    routes.SetGlobalBuffer(input,bytes);
    DataCopy(w,routes,bytes);
    Sync<HardEvent::MTE2_V>();
    const uint32_t core=GetBlockIdx();
    using ubx::Ep16Path;
    uint32_t count;
    if(core<12U) {
        count=ubx::BuildEp16TaskPlan<Ep16Path::MemSource>(w,bs,source,percent,core);
    } else if(core<24U) {
        count=ubx::BuildEp16TaskPlan<Ep16Path::MemRelay>(w,bs,source,percent,core-12U);
    } else {
        count=ubx::BuildEp16TaskPlan<Ep16Path::Rdma>(w,bs,source,percent,ubx::Ep16RdmaPeer(source,core-24U));
    }
    GlobalTensor<uint8_t> result;
    result.SetGlobalBuffer(output+core*stride,stride);
    const auto header=w[ubx::kLocalTokenOffset];
    header.ReinterpretCast<uint32_t>().SetValue(0U,count);
    Sync<HardEvent::S_MTE3>();
    DataCopy(result,header,32U);
    const uint32_t taskBytes=(count*4U+31U)&~31U;
    if(count>0U && taskBytes<=4096U)
        DataCopy(result[32U],w[ubx::kEp16PlanTasks],taskBytes);
    DataCopy(result[32U+4096U],w[ubx::kEp16PlanSelection],bs*4U);
    Sync<HardEvent::MTE3_S>();
}
