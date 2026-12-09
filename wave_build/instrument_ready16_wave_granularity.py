"""BS256/w16 and w32 diagnostics only. Completion timestamps are observed upper bounds."""
HEADER=('epoch','rank','core','topology','begin','end','send_cores','fm_owners','payload_wait','marker_submit','marker_wait','marker_calls','final_drain','role_end','credit_join_end','consumer_done_end')
FIELDS=('send0_begin','send0_end','send1_begin','send1_end','partial_issue_end','partial_marker_done','final_issue_end','incoming0_observed','incoming1_observed','join_observed','group0_issue','group1_issue','group2_issue','group0_complete_observed','group1_complete_observed','group2_complete_observed','partial_begin','final_begin','partial_tasks','final_tasks','initial_probe_begin_or_s0_publish_return','ready_seen_or_s1_publish_return','initial_probe_calls','first_probe_end')
WORDS=400;BYTES=3200;EPOCHS=2
assert BYTES==WORDS*8 and EPOCHS*56*BYTES<=512*1024

def instrument_base(source):
 def change(a,b):
  nonlocal source
  assert source.count(a)==1,a[:100]
  source=source.replace(a,b)
 change('        base_=base; expert_=expert; output_=output;','        trace_[4]=uint64_t(GetSystemCycle());\n        base_=base; expert_=expert; output_=output;')
 change('        CacheDescriptors();','''        CacheDescriptors();
        if(c_->bs!=256 || (c_->waveTokens!=16 && c_->waveTokens!=32) || waves_>16) {trap();return;}
        trace_[0]=epoch_;trace_[1]=c_->rank;trace_[2]=core_;trace_[3]=c_->topology;trace_[6]=c_->sendCores;
        trace_[7]=TRACE_FM_OWNERS;'''.replace('TRACE_FM_OWNERS','c_->fmOwnersPerPeer' if 'c_->fmOwnersPerPeer' in source else '1'))
 needle='''            // every peer's credit has reached GM.
            Fence<HardEvent::MTE3_S>();
        }
    }'''
 change(needle,'''            // every peer's credit has reached GM.
            Fence<HardEvent::MTE3_S>();
        }
        trace_[5]=uint64_t(GetSystemCycle());
        auto record=ub_[110*1024].ReinterpretCast<uint64_t>();
        for(uint32_t first=0;first<400;first+=80) {
            for(uint32_t i=0;i<80;++i)record.SetValue(i,trace_[first+i]);
            Fence<HardEvent::S_MTE3>();
            Store(record.ReinterpretCast<uint8_t>(),base_+l_.control+1536*1024+((epoch_%2)*56+core_)*3200+first*8,640);
            Fence<HardEvent::MTE3_S>();
        }
    }''')
 change('    __ubuf__ const Config* c_;','''    uint64_t trace_[400]{};
    uint32_t traceWave_=0;
    uint32_t slotWave_[2]{},slotGroup_[2]{};
    bool slotPartial_[2]{};
    __aicore__ void ObserveSlot(uint32_t slot) {
        if(slotPartial_[slot]) {
            trace_[16+slotWave_[slot]*24+13+slotGroup_[slot]]=uint64_t(GetSystemCycle());
            slotPartial_[slot]=false;
        }
    }
    __ubuf__ const Config* c_;''')
 change('        const auto* range=ranges_+stage*kMaxWaves+wave;','        trace_[16+wave*24+stage*2]=uint64_t(GetSystemCycle());\n        const auto* range=ranges_+stage*kMaxWaves+wave;')
 change('            else m.PublishWave(p->peer,off,epoch_,marker_);\n        }','            else m.PublishWave(p->peer,off,epoch_,marker_);\n        }\n        trace_[16+wave*24+stage*2+1]=uint64_t(GetSystemCycle());')
 # Transport accepts four diagnostic accumulation counters; no added synchronization.
 if 'else m.Init(base_,ub_,outgoing_' in source:
  change('else m.Init(base_,ub_,outgoing_,c_->outgoingCount[0]+c_->outgoingCount[1],core_);','else {m.Init(base_,ub_,outgoing_,c_->outgoingCount[0]+c_->outgoingCount[1],core_);m.TraceCounters(trace_+8);}')
 else:
  change('else m.Init(base_,ub_);','else {m.Init(base_,ub_);m.TraceCounters(trace_+8);}')
 change('                PublishWaveReady(stage,wave);','                trace_[16+wave*24+7+stage]=uint64_t(GetSystemCycle());\n                PublishWaveReady(stage,wave);')
 change('            PublishEpoch(base_+l_.PartialWaveReady(bank_,partialWaves_));','            trace_[16+partialWaves_*24+9]=uint64_t(GetSystemCycle());\n            PublishEpoch(base_+l_.PartialWaveReady(bank_,partialWaves_));')
 change('                ComputeRange(range,false);','                traceWave_=partial;\n                ComputeRange(range,false);\n                trace_[16+partial*24+4]=uint64_t(GetSystemCycle());')
 change('''                if (c_->topology!=uint32_t(Topology::Direct))
                    Marker(marker_,base_+l_.PartialDone(bank_,core_,partial),epoch_);''','''                if (c_->topology!=uint32_t(Topology::Direct)) {
                    Marker(marker_,base_+l_.PartialDone(bank_,core_,partial),epoch_);
                    trace_[16+partial*24+5]=uint64_t(GetSystemCycle());
                    ObserveSlot(0);ObserveSlot(1);
                }''')
 change('                ComputeRange(range,true);','                ComputeRange(range,true);\n                trace_[16+final*24+6]=uint64_t(GetSystemCycle());')
 change('        FinishOutputs();','        FinishOutputs();\n        trace_[12]=uint64_t(GetSystemCycle());')
 change('        WaitFlag<HardEvent::MTE3_MTE2>(completion);','        WaitFlag<HardEvent::MTE3_MTE2>(completion);\n        ObserveSlot(ordinal%kOutputSlots);')
 change('        SetFlag<HardEvent::MTE3_MTE2>(completion);','''        SetFlag<HardEvent::MTE3_MTE2>(completion);
        if(!final && c_->topology==uint32_t(Topology::Group4)) {
            const auto group=uint32_t((t->destination-base_-l_.stage-bank_*l_.stageBank)/(uint64_t(c_->capacity)*kRowBytes));
            if(group>=3){trap();return;}
            trace_[16+traceWave_*24+10+group]=uint64_t(GetSystemCycle());
            slotPartial_[ordinal%kOutputSlots]=true;slotGroup_[ordinal%kOutputSlots]=group;slotWave_[ordinal%kOutputSlots]=traceWave_;
        }''')
 return source

def instrument_transport(source):
 a='        FlushBatch(); Marker(marker,mapped_[peer]+off,epoch);'
 if a not in source:a='        FlushBatch(); Marker(marker,Mapped(peer)+off,epoch);'
 assert source.count(a)==1
 dest='mapped_[peer]+off' if 'mapped_' in a else 'Mapped(peer)+off'
 b='''        const auto begin=uint64_t(GetSystemCycle());
        FlushBatch();
        const auto payloadDone=uint64_t(GetSystemCycle());
        for(uint32_t i=0;i<4;++i)marker.SetValue(i,epoch);
        Fence<HardEvent::S_MTE3>();
        DataCopy(Gm<uint64_t>(DEST),marker,4);
        const auto markerIssued=uint64_t(GetSystemCycle());
        Fence<HardEvent::MTE3_S>();
        const auto markerDone=uint64_t(GetSystemCycle());
        traceCounters_[0]+=payloadDone-begin;traceCounters_[1]+=markerIssued-payloadDone;
        traceCounters_[2]+=markerDone-markerIssued;++traceCounters_[3];'''.replace('DEST',dest)
 source=source.replace(a,b)
 source=source.replace('class MemStream {\npublic:','class MemStream {\npublic:\n    __aicore__ void TraceCounters(uint64_t* counters){traceCounters_=counters;}')
 i=source.index('private:',source.index('class MemStream'))
 return source[:i]+source[i:].replace('private:','private:\n    uint64_t* traceCounters_=nullptr;',1)

def instrument_compute(source):
    source=instrument_base(source)
    def change(a,b):
        nonlocal source
        assert source.count(a)==1,a[:100]
        source=source.replace(a,b)
    change('        traceWave_=partial;\n                ComputeRange(range,false);','        traceWave_=partial;\n                trace_[16+partial*24+16]=uint64_t(GetSystemCycle());\n                trace_[16+partial*24+18]=range->count;\n                ComputeRange(range,false);')
    change('                ComputeRange(range,true);', '                trace_[16+final*24+17]=uint64_t(GetSystemCycle());\n                trace_[16+final*24+19]=range->count;\n                ComputeRange(range,true);')
    change('        else ReduceLoop();\n        if (core_==0) {', '        else ReduceLoop();\n        trace_[13]=uint64_t(GetSystemCycle());\n        if (core_==0) {')
    change('            // The only credit publisher.', '            trace_[14]=uint64_t(GetSystemCycle());\n            // The only credit publisher.')
    needle='        Marker(marker_,base_+l_.ConsumerDone(bank_,core_),epoch_);'
    assert source.count(needle)==2
    source=source.replace(needle,needle+'\n        trace_[15]=uint64_t(GetSystemCycle());')
    return source

def instrument_probe(source):
    source=instrument_compute(source)
    def change(a,b):
        nonlocal source
        assert source.count(a)==1,a[:100]
        source=source.replace(a,b)
    change('    uint32_t traceWave_=0;', '    uint32_t traceWave_=0,initialProbeCount_=0;')
    a='        return Ready(marker_,WaveReadyAddress(stage,wave,core_),epoch_);'
    b='        const bool initial=stage==0 && wave==0;\n        const bool first=initial && initialProbeCount_++==0;\n        if(first)trace_[16+20]=uint64_t(GetSystemCycle());\n        const bool ready=Ready(marker_,WaveReadyAddress(stage,wave,core_),epoch_);\n        if(first)trace_[16+23]=uint64_t(GetSystemCycle());\n        if(initial && ready){trace_[16+21]=uint64_t(GetSystemCycle());trace_[16+22]=initialProbeCount_;}\n        return ready;'
    change(a,b)
    a='                PublishWaveReady(stage,wave);'
    change(a,a+'\n                trace_[16+wave*24+20+stage]=uint64_t(GetSystemCycle());')
    return source

def instrument(source):
    source=instrument_probe(source)
    def change(a,b):
        nonlocal source
        assert source.count(a)==1,a[:100]
        source=source.replace(a,b)
    a='    __aicore__ bool ScanIncoming('
    b='    __aicore__ bool ScanIncoming(uint32_t stage,uint32_t wave) {\n        const auto start=uint64_t(GetSystemCycle());\n        const bool ready=ScanIncomingBody(stage,wave);\n        trace_[8+stage]+=uint64_t(GetSystemCycle())-start;\n        return ready;\n    }\n    __aicore__ bool ScanIncomingBody('
    change(a,b)
    a='    __aicore__ bool CoresReady('
    b='    __aicore__ bool CoresReady(uint64_t address,uint32_t first) {\n        if(core_!=c_->sendCores)return CoresReadyBody(address,first);\n        const auto start=uint64_t(GetSystemCycle());\n        const bool ready=CoresReadyBody(address,first);\n        trace_[10]+=uint64_t(GetSystemCycle())-start;++trace_[11];\n        return ready;\n    }\n    __aicore__ bool CoresReadyBody('
    change(a,b)
    return source
