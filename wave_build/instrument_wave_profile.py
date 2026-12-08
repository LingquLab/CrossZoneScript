"""Opt-in diagnostic header transformation; production source is unchanged.

One 256B record/core/epoch; last 16 epochs occupy 224KiB in the otherwise unused
last 512KiB of the control area. Inclusive child times must not be added to parents.
"""
FIELDS=('epoch','rank','core','topology','begin','role_begin','role_end','end',
        'acquire','send0','send1','quiet','partial_poll','incoming_poll','reserved',
        'partial_compute','final_compute','task_read','payload_read','math','store',
        'credit_join','credit_publish','send_descriptor','send_enqueue','send_publish',
        'send_rows','partial_tasks','final_tasks','input_rows','incoming_checks','partial_checks')

def instrument(source):
    def change(old,new):
        nonlocal source
        if source.count(old)!=1:raise ValueError('Unexpected profile anchor: '+old[:90])
        source=source.replace(old,new)
    change('constexpr uint32_t kKernelUbBytes=112*1024;',
           'constexpr uint32_t kKernelUbBytes=112*1024;\n__aicore__ inline uint64_t ProfileNow(){return uint64_t(GetSystemCycle());}')
    change('        c_=config; base_=base; expert_=expert; output_=output;',
           '        p_[4]=ProfileNow();\n        c_=config; base_=base; expert_=expert; output_=output;')
    change('        if (core_<c_->sendCores) SendLoop(); else ReduceLoop();',
           '        p_[0]=epoch_;p_[1]=c_->rank;p_[2]=core_;p_[3]=c_->topology;p_[5]=ProfileNow();\n        if (core_<c_->sendCores) SendLoop(); else ReduceLoop();\n        p_[6]=ProfileNow();')
    change('        if (core_==0) {','        if (core_==0) {\n            const auto joinBegin=ProfileNow();')
    change('            // The only credit publisher.',
           '            p_[21]+=ProfileNow()-joinBegin;\n            const auto publishBegin=ProfileNow();\n            // The only credit publisher.')
    change('                Marker(marker_,Remote(base_,p,l_.Credit(c_->rank,bank_)),epoch_);\n        }\n    }',
           '''                Marker(marker_,Remote(base_,p,l_.Credit(c_->rank,bank_)),epoch_);
            p_[22]+=ProfileNow()-publishBegin;
        }
        p_[7]=ProfileNow();
        auto profile=ub_[110*1024].ReinterpretCast<uint64_t>();
        for(uint32_t i=0;i<32;++i) profile.SetValue(i,p_[i]);
        Fence<HardEvent::S_MTE3>();
        Store(profile.ReinterpretCast<uint8_t>(),base_+l_.control+1536*1024+((epoch_%16)*56+core_)*256,256);
        Fence<HardEvent::MTE3_S>();
    }''')
    start=source.index('    __aicore__ bool IncomingReady(')
    end=source.index('    __aicore__ bool PartialReady(',start)
    part=source[start:end].replace('        const uint32_t begin=',
          '        const auto probeBegin=ProfileNow();++p_[30];\n        const uint32_t begin=')
    part=part.replace(')) return false;', ')) {p_[13]+=ProfileNow()-probeBegin;return false;}')
    part=part.replace('        return true;', '        p_[13]+=ProfileNow()-probeBegin;return true;')
    source=source[:start]+part+source[end:]
    start=source.index('    __aicore__ bool PartialReady(')
    end=source.index('    __aicore__ void Acquire(',start)
    part=source[start:end].replace('        for (uint32_t r=',
          '        const auto probeBegin=ProfileNow();++p_[31];\n        for (uint32_t r=')
    part=part.replace(')) return false;', ')) {p_[12]+=ProfileNow()-probeBegin;return false;}')
    part=part.replace('        return true;', '        p_[12]+=ProfileNow()-probeBegin;return true;')
    source=source[:start]+part+source[end:]
    change('        const auto required=CreditThreshold(epoch_);',
           '        const auto acquireBegin=ProfileNow();\n        const auto required=CreditThreshold(epoch_);')
    change('        if (required) while (!Ready(marker_,base_+l_.Credit(peer,bank_),required)) {}',
           '        if (required) while (!Ready(marker_,base_+l_.Credit(peer,bank_),required)) {}\n        p_[8]+=ProfileNow()-acquireBegin;')
    change('            Read(descriptor_,reinterpret_cast<uint64_t>(sends_+range->begin+i),sizeof(Send));',
           '            const auto descriptorBegin=ProfileNow();\n            Read(descriptor_,reinterpret_cast<uint64_t>(sends_+range->begin+i),sizeof(Send));\n            p_[23]+=ProfileNow()-descriptorBegin;++p_[26];')
    change('            if (urma) u.EnqueuePut(s->peer,destination,source,kRowBytes);',
           '            const auto enqueueBegin=ProfileNow();\n            if (urma) u.EnqueuePut(s->peer,destination,source,kRowBytes);')
    change('            else m.EnqueuePut(s->peer,destination,source,kRowBytes);',
           '            else m.EnqueuePut(s->peer,destination,source,kRowBytes);\n            p_[24]+=ProfileNow()-enqueueBegin;')
    change('        const uint32_t begin=stage ? c_->outgoingCount[0] : 0;',
           '        const auto publishBegin=ProfileNow();\n        const uint32_t begin=stage ? c_->outgoingCount[0] : 0;')
    change('            else m.PublishWave(p->peer,off,epoch_,marker_);\n        }',
           '            else m.PublishWave(p->peer,off,epoch_,marker_);\n        }\n        p_[25]+=ProfileNow()-publishBegin;')
    change('if (second<waves_ && PartialReady(second)) { SendWave(1,second++,urma,u,m); continue; }',
           'if (second<waves_ && PartialReady(second)) {const auto t=ProfileNow();SendWave(1,second++,urma,u,m);p_[10]+=ProfileNow()-t;continue;}')
    change('if (first<waves_) { SendWave(0,first++,urma,u,m); continue; }',
           'if (first<waves_) {const auto t=ProfileNow();SendWave(0,first++,urma,u,m);p_[9]+=ProfileNow()-t;continue;}')
    change('        if (urma) u.QuietAll(); else m.QuietAll();',
           '        const auto quietBegin=ProfileNow();\n        if (urma) u.QuietAll(); else m.QuietAll();\n        p_[11]+=ProfileNow()-quietBegin;')
    change('        Read(descriptor_,reinterpret_cast<uint64_t>(tasks_+index),sizeof(Task));',
           '        const auto taskBegin=ProfileNow();\n        Read(descriptor_,reinterpret_cast<uint64_t>(tasks_+index),sizeof(Task));\n        p_[17]+=ProfileNow()-taskBegin;')
    change('            Read(input,source,kRowBytes);',
           '            const auto loadBegin=ProfileNow();\n            Read(input,source,kRowBytes);\n            p_[18]+=ProfileNow()-loadBegin;++p_[29];')
    change('            Fence<HardEvent::MTE2_V>();',
           '            const auto mathBegin=ProfileNow();\n            Fence<HardEvent::MTE2_V>();')
    change('            Fence<HardEvent::V_MTE2>();',
           '            Fence<HardEvent::V_MTE2>();\n            p_[19]+=ProfileNow()-mathBegin;')
    change('        if (!raw) { PipeBarrier<PIPE_V>();',
           '        const auto finalCastBegin=ProfileNow();\n        if (!raw) { PipeBarrier<PIPE_V>();')
    change('        uint64_t destination;',
           '        p_[19]+=ProfileNow()-finalCastBegin;\n        uint64_t destination;')
    change('        Store((raw ? input : out).template ReinterpretCast<uint8_t>(),destination,kRowBytes);',
           '        const auto storeBegin=ProfileNow();\n        Store((raw ? input : out).template ReinterpretCast<uint8_t>(),destination,kRowBytes);')
    change('        Fence<HardEvent::MTE3_S>();\n    }\n    __aicore__ void PublishMemPartial',
           '        Fence<HardEvent::MTE3_S>();\n        p_[20]+=ProfileNow()-storeBegin;\n    }\n    __aicore__ void PublishMemPartial')
    change('for (uint32_t i=0;i<range->count;++i) Compute(range->begin+i,false);',
           'for (uint32_t i=0;i<range->count;++i) {const auto t=ProfileNow();Compute(range->begin+i,false);p_[15]+=ProfileNow()-t;++p_[27];}')
    change('for (uint32_t i=0;i<range->count;++i) Compute(range->begin+i,true);',
           'for (uint32_t i=0;i<range->count;++i) {const auto t=ProfileNow();Compute(range->begin+i,true);p_[16]+=ProfileNow()-t;++p_[28];}')
    change('    __gm__ const Config* c_;', '    uint64_t p_[32]{};\n    __gm__ const Config* c_;')
    return source
