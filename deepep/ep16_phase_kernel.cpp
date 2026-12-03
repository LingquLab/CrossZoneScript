// Diagnostic entry reuses the pinned kernel helpers, changing only the selected phase.
#include "dispatch.cpp"
__simt_vf__ __aicore__ LAUNCH_BOUND(64)
inline void ProbeBasicVf(__ubuf__ uint8_t* output) {
    const uint32_t i=uint32_t(threadIdx.x);
    if(i<32U)reinterpret_cast<__ubuf__ uint32_t*>(output)[i]=i+1U;
}
__simt_vf__ __aicore__ LAUNCH_BOUND(64)
inline void ProbeContextVf(__ubuf__ uint8_t* output,__ubuf__ const ubx::FirstHopWqeContext* context) {
    const uint32_t i=uint32_t(threadIdx.x);
    if(i<32U){
        uint32_t value=0U;
        if(i<16U)value=context->words[i];
        if(i==16U)value=context->count;
        if(i==17U)value=context->head;
        if(i==18U)value=uint32_t(context->source);
        if(i==19U)value=uint32_t(context->source>>32U);
        if(i==20U)value=uint32_t(context->destination);
        if(i==21U)value=uint32_t(context->destination>>32U);
        reinterpret_cast<__ubuf__ uint32_t*>(output)[i]=value;
    }
}
extern "C" __global__ __aicore__ void ubx_ep16_phase_probe(GM_ADDR address) {
    AscendC::TPipe pipe;
    AscendC::TBuf<AscendC::QuePosition::VECCALC> arguments,buffer,signals;
    pipe.InitBuffer(arguments,sizeof(ubx::FirstHopExchangeArgs));
    pipe.InitBuffer(buffer,ubx::kFirstHopWqeUbBytes);
    pipe.InitBuffer(signals,ubx::kFirstHopReadyBytes);
    DispatchArguments parameters(arguments.Get<uint8_t>(),pipe);
    parameters.Begin<ubx::FirstHopExchangeArgs>(address);parameters.Finish();
    const auto args=parameters.Load<ubx::FirstHopExchangeArgs>(0U);
    const uint32_t core=AscendC::GetBlockIdx(),phase=args.reserved[0];
    const auto w=buffer.Get<uint8_t>();
    const uint64_t output=args.timings+core*128U;
    AscendC::SyncAll<true>();
    if((phase==1U||phase==3U)&&core==0U)WaitFirstHopPeers(args,signals.Get<uint8_t>());
    AscendC::SyncAll<true>();
    if(phase==2U||phase==5U||phase==6U) {
        auto* base=reinterpret_cast<__ubuf__ uint8_t*>(w.GetPhyAddr());
        auto* context=reinterpret_cast<__ubuf__ ubx::FirstHopWqeContext*>(base+ubx::kFirstHopWqeContextOffset);
        for(uint32_t i=0;i<16U;++i)context->words[i]=phase==6U?i*11U+3U:0U;
        context->source=0x1000U;context->destination=0x4000U;context->head=0U;context->count=2U;
        AscendC::PipeBarrier<PIPE_ALL>();
        if(phase==5U)AscendC::Simt::VF_CALL<ProbeBasicVf>(AscendC::Simt::Dim3{64U,1U,1U},base);
        else if(phase==6U)AscendC::Simt::VF_CALL<ProbeContextVf>(AscendC::Simt::Dim3{64U,1U,1U},base,context);
        else AscendC::Simt::VF_CALL<ubx::BuildFirstHopWqes>(AscendC::Simt::Dim3{64U,1U,1U},base,context);
        AscendC::PipeBarrier<PIPE_ALL>();
        WriteGm(output,w,128U);
    } else if(phase==3U) {
        const uint32_t lane=core%12U,first=lane*args.tokens/12U,end=(lane+1U)*args.tokens/12U;
        MeasureFirstHopUrma(args,(args.rank+core/12U+1U)%4U,core,first*4096U,(end-first)*4096U,output,w);
    } else {
        const auto words=w.ReinterpretCast<uint64_t>();
        words.SetValue(0,core);words.SetValue(1,phase);words.SetValue(2,0x12345678U);words.SetValue(3,36U);
        WriteGm(output,w,32U);
    }
    AscendC::SyncAll<true>();
    if((phase==1U||phase==3U)&&core==0U)WaitFirstHopPeers(args,signals.Get<uint8_t>(),ubx::kFirstHopReadyBytes);
    AscendC::SyncAll<true>();
}

// Same argument DMA and record DMA as phase0, with no cross-core synchronization.
extern "C" __global__ __aicore__ void ubx_ep16_entry_probe(GM_ADDR address) {
    AscendC::TPipe pipe;
    AscendC::TBuf<AscendC::QuePosition::VECCALC> arguments,buffer;
    pipe.InitBuffer(arguments,sizeof(ubx::FirstHopExchangeArgs));pipe.InitBuffer(buffer,ubx::kFirstHopWqeUbBytes);
    DispatchArguments parameters(arguments.Get<uint8_t>(),pipe);
    parameters.Begin<ubx::FirstHopExchangeArgs>(address);parameters.Finish();
    const auto args=parameters.Load<ubx::FirstHopExchangeArgs>(0U);
    const uint32_t core=AscendC::GetBlockIdx();
    const auto w=buffer.Get<uint8_t>();const auto words=w.ReinterpretCast<uint64_t>();
    words.SetValue(0,core);words.SetValue(1,args.reserved[0]);words.SetValue(2,0x12345678U);words.SetValue(3,36U);
    WriteGm(args.timings+core*128U,w,32U);
}
