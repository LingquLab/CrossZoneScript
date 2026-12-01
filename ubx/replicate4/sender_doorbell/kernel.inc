// Appended to a scratch copy of dispatch.cpp by sender_doorbell.py.
namespace {
struct DoorbellBenchTrace {
    const AscendC::LocalTensor<uint64_t> ticks;
    __aicore__ inline void Mark(uint32_t event, uint32_t = 0U, uint32_t = 0U, uint32_t = 0U) {
        switch (event) {
            case ubx::profile::PlanBegin: ticks.SetValue(1U, AscendC::GetSystemCycle()); break;
            case ubx::profile::PlanEnd: ticks.SetValue(2U, AscendC::GetSystemCycle()); break;
            case ubx::profile::PrepareBegin: ticks.SetValue(3U, AscendC::GetSystemCycle()); break;
            case ubx::profile::PrepareEnd: ticks.SetValue(4U, AscendC::GetSystemCycle()); break;
            case ubx::profile::SubmitBegin: ticks.SetValue(5U, AscendC::GetSystemCycle()); break;
        }
    }
    __aicore__ inline void Mark(TileXR::RdmaWire::TaskPipelineEvent event) {
        if (event == TileXR::RdmaWire::TaskPipelineEvent::DoorbellBegin) {
            ticks.SetValue(6U, AscendC::GetSystemCycle());
        }
    }
};
}

extern "C" __global__ __aicore__ void ubx_sender_doorbell_bench(GM_ADDR address) {
    const uint32_t core = AscendC::GetBlockIdx();
    AscendC::TPipe pipe;
    AscendC::TBuf<AscendC::QuePosition::VECCALC> buffer, arguments;
    pipe.InitBuffer(buffer, kWorkspaceBytes + ubx::kVectorEpochBytes + 64U);
    pipe.InitBuffer(arguments, 96U);
    const auto workspace = buffer.Get<uint8_t>();
    const auto samples = workspace[kWorkspaceBytes + ubx::kVectorEpochBytes];
    const auto ticks = samples.ReinterpretCast<uint64_t>();
    for (uint32_t i = 1U; i < 8U; ++i) ticks.SetValue(i, 0U);
    ticks.SetValue(0U, AscendC::GetSystemCycle());
    const auto args = arguments.Get<uint8_t>();
    ReadGm(reinterpret_cast<uint64_t>(address), args, 96U);
    const auto addresses = args.ReinterpretCast<uint64_t>();
    const uint64_t rankBs = addresses.GetValue(2U);
    const ubx::SenderLaunchArgs input{addresses.GetValue(0U), addresses.GetValue(1U),
        {uint32_t(rankBs), uint32_t(rankBs >> 32U),
        {addresses.GetValue(3U), addresses.GetValue(4U), addresses.GetValue(5U),
         addresses.GetValue(6U), addresses.GetValue(7U), addresses.GetValue(8U)}}};
    ubx::VectorEpoch epoch(workspace[kWorkspaceBytes]);
    epoch.Begin(addresses.GetValue(9U));
    DoorbellBenchTrace trace{ticks};
    const uint32_t status = Send<DoorbellBenchTrace, NoLocalReceive, BenchSenderTaskIO>(
        input, core, workspace, trace, &epoch);
    ticks.SetValue(7U, status);
    epoch.Join();
    WriteGm(addresses.GetValue(10U) + uint64_t(core) * 64U, samples, 64U);
    epoch.Release();
}
