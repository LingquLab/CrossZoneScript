"""Diagnostic-only ABI4 P3 stage clock probes. Issue intervals are not DMA execution times."""
FIELDS=('epoch','rank','core','topology','begin','role_begin','role_end','end',
        'setup','cache_read','select_bank','acquire','send0','send1','quiet',
        'aggregate','scan_s0','scan_s1','partial_join','summary_publish',
        'incoming_poll','partial_poll','partial_compute_issue','final_compute_issue',
        'task_read','send_descriptor','send_enqueue','send_publish','prefetch_issue',
        'input_ready_issue','compute_issue','output_slot_wait_issue','store_issue','output_drain',
        'partial_marker','mem_partial_publish','credit_join','credit_publish',
        'send_rows','partial_tasks','final_tasks','input_rows','incoming_checks','partial_checks',
        'scan_s0_checks','scan_s1_checks','join_checks','summary_stores',
        'coordinator_drain','consumer_publish','coordinator_loop','consumer_publish_calls','mem_lane_wait','mem_read_issue','mem_read_wait','mem_write_issue','mem_payload_wait','mem_marker_issue','mem_marker_wait','mem_marker_calls')
RECORD_BYTES=len(FIELDS)*8
assert RECORD_BYTES==480 and 16*56*RECORD_BYTES<=512*1024
TIMES=FIELDS[8:38]+FIELDS[48:51]+FIELDS[52:59]
COUNTS=FIELDS[38:48]+FIELDS[51:52]+FIELDS[59:]

def instrument(source):
    def change(old,new):
        nonlocal source
        if source.count(old)!=1:raise ValueError('Unexpected P2 profile anchor: '+old[:100])
        source=source.replace(old,new)
    def wrap(signature,field,extra=''):
        nonlocal source
        start=source.index(signature);brace=source.index('{',start);depth=1;end=brace+1
        while depth:
            depth+=(source[end]=='{')-(source[end]=='}');end+=1
        body=source[brace+1:end-1]
        name='profileStart'+str(field)
        source=source[:brace+1]+'\n        const auto '+name+'=ProfileNow();'+extra+body+'\n        p_['+str(field)+']+=ProfileNow()-'+name+';\n    '+source[end-1:]
    def probe_bool(name,arguments,call,field,count):
        nonlocal source
        signature='    __aicore__ bool '+name+'('
        change(signature,'    __aicore__ bool '+name+'Body(')
        field_expr=str(field)
        source=source.replace('    __aicore__ bool '+name+'Body(',
            '    __aicore__ bool '+name+'('+arguments+') {\n'
            '        const auto start=ProfileNow();++p_['+str(count)+'];\n'
            '        const bool ready='+name+'Body('+call+');\n'
            '        p_['+field_expr+']+=ProfileNow()-start;return ready;\n'
            '    }\n    __aicore__ bool '+name+'Body(',1)
    change('namespace deep_ep::ep16_wave {','namespace deep_ep::ep16_wave {\n__aicore__ inline uint64_t ProfileNow(){return uint64_t(GetSystemCycle());}')
    change('        base_=base; expert_=expert; output_=output;','        p_[4]=ProfileNow();\n        base_=base; expert_=expert; output_=output;')
    change('        CacheDescriptors();','        p_[8]=ProfileNow()-p_[4];\n        CacheDescriptors();')
    change('        if (core_<c_->sendCores) SendLoop();\n        else if (core_==c_->sendCores) CoordinateLoop();\n        else ReduceLoop();','''        p_[0]=epoch_;p_[1]=c_->rank;p_[2]=core_;p_[3]=c_->topology;p_[5]=ProfileNow();
        if (core_<c_->sendCores) SendLoop();
        else if (core_==c_->sendCores) CoordinateLoop();
        else ReduceLoop();
        p_[6]=ProfileNow();''')
    change('        if (core_==0) {','        if (core_==0) {\n            const auto creditBegin=ProfileNow();')
    change('            // The only credit publisher.','            p_[36]+=ProfileNow()-creditBegin;\n            const auto publishBegin=ProfileNow();\n            // The only credit publisher.')
    change('''            // every peer's credit has reached GM.
            Fence<HardEvent::MTE3_S>();
        }
    }''','''            // every peer's credit has reached GM.
            Fence<HardEvent::MTE3_S>();
            p_[37]+=ProfileNow()-publishBegin;
        }
        p_[7]=ProfileNow();
        auto profile=ub_[110*1024].ReinterpretCast<uint64_t>();
        for(uint32_t i=0;i<60;++i) profile.SetValue(i,p_[i]);
        Fence<HardEvent::S_MTE3>();
        Store(profile.ReinterpretCast<uint8_t>(),base_+l_.control+1536*1024+((epoch_%16)*56+core_)*480,480);
        Fence<HardEvent::MTE3_S>();
    }''')
    probe_bool('IncomingReady','uint32_t stage,uint32_t wave','stage,wave',20,42)
    probe_bool('PartialReady','uint32_t wave','wave',21,43)
    # Scan stage is included in aggregate; count and report S0/S1 separately.
    change('    __aicore__ bool ScanIncoming(','''    __aicore__ bool ScanIncoming(uint32_t stage,uint32_t wave) {
        const auto start=ProfileNow();++p_[44+stage];
        const bool ready=ScanIncomingBody(stage,wave);
        p_[16+stage]+=ProfileNow()-start;return ready;
    }
    __aicore__ bool ScanIncomingBody(''')
    change('CoresReady(base_+l_.PartialDone(bank_,0,partialWaves_),c_->sendCores+1)','ProfilePartialJoin(partialWaves_)')
    change('    __aicore__ void ProgressReady()', '''    __aicore__ bool ProfilePartialJoin(uint32_t wave) {
        const auto start=ProfileNow();++p_[46];
        const bool ready=CoresReady(base_+l_.PartialDone(bank_,0,wave),c_->sendCores+1);
        p_[18]+=ProfileNow()-start;return ready;
    }
    __aicore__ void ProfileSummary(uint64_t offset) {
        const auto start=ProfileNow();PublishEpoch(base_+offset);
        p_[19]+=ProfileNow()-start;++p_[47];
    }
    __aicore__ void ProgressReady()''')
    change('PublishEpoch(base_+l_.WaveReady(bank_,stage,wave));','ProfileSummary(l_.WaveReady(bank_,stage,wave));')
    change('PublishEpoch(base_+l_.PartialWaveReady(bank_,partialWaves_));','ProfileSummary(l_.PartialWaveReady(bank_,partialWaves_));')
    wrap('void ProgressReady()',15)
    wrap('void Acquire(',11)
    wrap('void SelectBankDescriptors()',10)
    for kind in ('sends_','tasks_'):
        needle=('            Read('+('descriptor_' if kind=='sends_' else 'taskDescriptor_')+
                ',reinterpret_cast<uint64_t>('+kind+'+descriptorBegin_),count*sizeof('+('Send' if kind=='sends_' else 'Task')+'),false);')
        change(needle,'            const auto cacheBegin=ProfileNow();\n'+needle+'\n            p_[9]+=ProfileNow()-cacheBegin;')
    needle='                Read(descriptor_,reinterpret_cast<uint64_t>(sends_+range->begin+first),count*sizeof(Send),false);'
    change(needle,'                const auto readBegin=ProfileNow();\n'+needle+'\n                p_[25]+=ProfileNow()-readBegin;')
    needle='                Read(taskDescriptor_,reinterpret_cast<uint64_t>(tasks_+range->begin+first),count*sizeof(Task),false);'
    change(needle,'                const auto readBegin=ProfileNow();\n'+needle+'\n                p_[24]+=ProfileNow()-readBegin;')
    change('                if (urma) u.EnqueuePut(s->peer,s->destination,source,kRowBytes);', '                const auto enqueueBegin=ProfileNow();\n                if (urma) u.EnqueuePut(s->peer,s->destination,source,kRowBytes);')
    change('                else m.EnqueuePut(s->peer,s->destination,source,kRowBytes,!s->sourceIsStage);', '                else m.EnqueuePut(s->peer,s->destination,source,kRowBytes,!s->sourceIsStage);\n                p_[26]+=ProfileNow()-enqueueBegin;++p_[38];')
    change('        const uint32_t begin=stage ? c_->outgoingCount[0] : 0;', '        const auto publishBegin=ProfileNow();\n        const uint32_t begin=stage ? c_->outgoingCount[0] : 0;')
    change('            else m.PublishWave(p->peer,off,epoch_,marker_);\n        }','            else m.PublishWave(p->peer,off,epoch_,marker_);\n        }\n        p_[27]+=ProfileNow()-publishBegin;')
    change('if (second<waves_ && PartialReady(second)) { SendWave(1,second++,urma,u,m); continue; }','if (second<waves_ && PartialReady(second)) {const auto t=ProfileNow();SendWave(1,second++,urma,u,m);p_[13]+=ProfileNow()-t;continue;}')
    change('if (first<waves_) { SendWave(0,first++,urma,u,m); continue; }','if (first<waves_) {const auto t=ProfileNow();SendWave(0,first++,urma,u,m);p_[12]+=ProfileNow()-t;continue;}')
    change('        if (urma) u.QuietAll(); else m.QuietAll();','        const auto quietBegin=ProfileNow();\n        if (urma) u.QuietAll(); else m.QuietAll();\n        p_[14]+=ProfileNow()-quietBegin;')
    wrap('void CopyInput(',28,'++p_[41];')
    change('        WaitFlag<HardEvent::MTE3_V>(completion);\n        WaitFlag<HardEvent::MTE3_MTE2>(completion);','        const auto slotBegin=ProfileNow();\n        WaitFlag<HardEvent::MTE3_V>(completion);\n        WaitFlag<HardEvent::MTE3_MTE2>(completion);\n        p_[31]+=ProfileNow()-slotBegin;')
    change('                WaitFlag<HardEvent::MTE2_V>(lane);','                const auto inputBegin=ProfileNow();\n                WaitFlag<HardEvent::MTE2_V>(lane);\n                p_[29]+=ProfileNow()-inputBegin;')
    change('        Store(out.template ReinterpretCast<uint8_t>(),final ? output_+t->destination*kRowBytes : t->destination,kRowBytes);','        const auto storeBegin=ProfileNow();\n        Store(out.template ReinterpretCast<uint8_t>(),final ? output_+t->destination*kRowBytes : t->destination,kRowBytes);\n        p_[32]+=ProfileNow()-storeBegin;')
    wrap('void Compute(',30)
    wrap('void FinishOutputs()',33)
    wrap('void PublishMemPartial(',35)
    change("        // All summary/MEM publications read epochMarker_. Drain them before\n        // releasing this core's ConsumerDone and before the next replay.\n        Fence<HardEvent::MTE3_S>();","        // All summary/MEM publications read epochMarker_. Drain them before\n        // releasing this core's ConsumerDone and before the next replay.\n        const auto coordinatorDrainBegin=ProfileNow();\n        Fence<HardEvent::MTE3_S>();\n        p_[48]+=ProfileNow()-coordinatorDrainBegin;")
    source=source.replace('        Marker(marker_,base_+l_.ConsumerDone(bank_,core_),epoch_);','        const auto consumerPublishBegin=ProfileNow();\n        Marker(marker_,base_+l_.ConsumerDone(bank_,core_),epoch_);\n        p_[49]+=ProfileNow()-consumerPublishBegin;++p_[51];')
    wrap('void CoordinateLoop()',50)
    change('                ComputeRange(range,false);','                const auto partialBegin=ProfileNow();\n                ComputeRange(range,false);\n                p_[22]+=ProfileNow()-partialBegin;p_[39]+=range->count;')
    change('''                if (c_->topology!=uint32_t(Topology::Direct))
                    Marker(marker_,base_+l_.PartialDone(bank_,core_,partial),epoch_);''','''                if (c_->topology!=uint32_t(Topology::Direct)) {
                    const auto markerBegin=ProfileNow();
                    Marker(marker_,base_+l_.PartialDone(bank_,core_,partial),epoch_);
                    p_[34]+=ProfileNow()-markerBegin;
                }''')
    change('                ComputeRange(range,true);','                const auto finalBegin=ProfileNow();\n                ComputeRange(range,true);\n                p_[23]+=ProfileNow()-finalBegin;p_[40]+=range->count;')
    change('    __ubuf__ const Config* c_;','    uint64_t p_[60]{};\n    __ubuf__ const Config* c_;')
    change('else m.Init(base_,ub_);','else {m.Init(base_,ub_);m.TraceCounters(p_+52);}')
    return source

def instrument_transport(source):
    def change(a,b):
        nonlocal source
        assert source.count(a)==1,a
        source=source.replace(a,b)
    change('class MemStream {\npublic:', 'class MemStream {\npublic:\n    __aicore__ void TraceCounters(uint64_t* counters){traceCounters_=counters;}')
    change('        WaitFlag<HardEvent::MTE3_MTE2>(static_cast<event_t>(lane));', '        const auto slotBegin=uint64_t(GetSystemCycle());\n        WaitFlag<HardEvent::MTE3_MTE2>(static_cast<event_t>(lane));\n        const auto slotDone=uint64_t(GetSystemCycle());\n        traceCounters_[0]+=slotDone-slotBegin;')
    change('        DataCopy(buffer,Gm<uint8_t>(source,!localSource),bytes);','        DataCopy(buffer,Gm<uint8_t>(source,!localSource),bytes);\n        const auto readIssued=uint64_t(GetSystemCycle());\n        traceCounters_[1]+=readIssued-slotDone;')
    change('        Fence<HardEvent::MTE2_MTE3>(static_cast<event_t>(lane));','        Fence<HardEvent::MTE2_MTE3>(static_cast<event_t>(lane));\n        const auto readDone=uint64_t(GetSystemCycle());\n        traceCounters_[2]+=readDone-readIssued;')
    change('        Store(buffer,Mapped(peer)+off,bytes);','        Store(buffer,Mapped(peer)+off,bytes);\n        traceCounters_[3]+=uint64_t(GetSystemCycle())-readDone;')
    change('        FlushBatch(); Marker(marker,Mapped(peer)+off,epoch);', '        const auto begin=uint64_t(GetSystemCycle());\n        FlushBatch();\n        const auto payloadDone=uint64_t(GetSystemCycle());\n        for(uint32_t i=0;i<4;++i)marker.SetValue(i,epoch);\n        Fence<HardEvent::S_MTE3>();\n        DataCopy(Gm<uint64_t>(Mapped(peer)+off),marker,4);\n        const auto markerIssued=uint64_t(GetSystemCycle());\n        Fence<HardEvent::MTE3_S>();\n        const auto markerDone=uint64_t(GetSystemCycle());\n        traceCounters_[4]+=payloadDone-begin;traceCounters_[5]+=markerIssued-payloadDone;\n        traceCounters_[6]+=markerDone-markerIssued;++traceCounters_[7];')
    start=source.index('private:',source.index('class MemStream'))
    source=source[:start]+source[start:].replace('private:','private:\n    uint64_t* traceCounters_=nullptr;',1)
    return source
