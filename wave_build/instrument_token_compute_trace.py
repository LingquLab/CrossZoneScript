"""Private diagnostic: extra fences perturb scheduling; no production edits."""
def instrument(source):
 def change(old,new):
  nonlocal source
  assert source.count(old)==1,old[:100]
  source=source.replace(old,new)
 change('  const bool raw=!task->final&&task->count==1;', '''  const bool raw=!task->final&&task->count==1;
  const bool traceThis=core_==27 && task->final && task->token==0;
  const uint64_t traceBase=base_+c_->controlOffset+1536*1024;
  auto traceMeta=ub_[108*1024].ReinterpretCast<uint64_t>();''')
 change('   const auto source=in.local?expert_+in.address*kRowBytes:Address(in.address);', '''   const auto source=in.local?expert_+in.address*kRowBytes:Address(in.address);
   if(traceThis && k==0) {
    // Capture production generic-reference values and direct UB field loads.
    traceMeta.SetValue(0,task->count);traceMeta.SetValue(1,task->destination);
    traceMeta.SetValue(2,in.local);traceMeta.SetValue(3,in.address);
    auto traceWords=traceMeta.ReinterpretCast<uint32_t>();
    auto traceFloats=traceMeta.ReinterpretCast<float>();
    traceFloats.SetValue(8,in.weight);traceWords.SetValue(9,0);
    traceMeta.SetValue(5,source);traceMeta.SetValue(6,expert_);traceMeta.SetValue(7,output_);
    traceMeta.SetValue(8,task->inputs[0].local);traceMeta.SetValue(9,task->inputs[0].address);
    traceFloats.SetValue(20,task->inputs[0].weight);traceWords.SetValue(21,0);
    traceMeta.SetValue(11,base_);traceMeta.SetValue(12,epoch_);traceMeta.SetValue(13,bank_);
    traceMeta.SetValue(14,core_);traceMeta.SetValue(15,task->token);
    Fence<HardEvent::S_MTE3>();
    Store(traceMeta.ReinterpretCast<uint8_t>(),traceBase,128);
    Fence<HardEvent::MTE3_S>();
   }''')
 change('   Fence<HardEvent::MTE2_V>();', '''   Fence<HardEvent::MTE2_V>();
   if(traceThis && k==0) {
    Fence<HardEvent::MTE2_MTE3>();
    Store(input.ReinterpretCast<uint8_t>(),traceBase+128,32);
    Fence<HardEvent::MTE3_S>();
   }''')
 change('    Cast(cast,input,RoundMode::CAST_NONE,kHidden);PipeBarrier<PIPE_V>();', '''    Cast(cast,input,RoundMode::CAST_NONE,kHidden);PipeBarrier<PIPE_V>();
    if(traceThis && k==0) {
     Fence<HardEvent::V_MTE3>();
     Store(cast.ReinterpretCast<uint8_t>(),traceBase+192,64);
     Fence<HardEvent::MTE3_S>();
    }''')
 change('    Fence<HardEvent::V_MTE2>();', '''    Fence<HardEvent::V_MTE2>();
    if(traceThis && k==0) {
     PipeBarrier<PIPE_V>();Fence<HardEvent::V_MTE3>();
     Store(sum.ReinterpretCast<uint8_t>(),traceBase+256,64);
     Fence<HardEvent::MTE3_S>();
    }''')
 change('   Cast(out,sum,RoundMode::CAST_RINT,kHidden);Fence<HardEvent::V_MTE3>();', '''   if(traceThis) {
    Fence<HardEvent::V_MTE3>();
    Store(sum.ReinterpretCast<uint8_t>(),traceBase+320,64);
    Fence<HardEvent::MTE3_S>();
   }
   Cast(out,sum,RoundMode::CAST_RINT,kHidden);Fence<HardEvent::V_MTE3>();
   if(traceThis) {
    Store(out.ReinterpretCast<uint8_t>(),traceBase+384,32);
    Fence<HardEvent::MTE3_S>();
   }''')
 return source
