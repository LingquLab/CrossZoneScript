"""Add observation-only timestamps to the existing 400-word diagnostic record."""
base_instrument=instrument

def instrument(source):
    source=base_instrument(source)
    def change(a,b):
        nonlocal source
        assert source.count(a)==1,a[:120]
        source=source.replace(a,b)
    change('''        const bool ready=ScanIncomingBody(stage,wave);
        trace_[8+stage]+=uint64_t(GetSystemCycle())-start;
        return ready;''','''        const bool ready=ScanIncomingBody(stage,wave);
        const auto end=uint64_t(GetSystemCycle());
        trace_[8+stage]+=end-start;
        const uint32_t off=16+wave*24+10+stage*5;
        ++trace_[off+3];trace_[off+4]+=end-start;
        if(ready){trace_[off+1]=start;trace_[off+2]=end;}
        else trace_[off]=end;
        return ready;''')
    change('''        const bool ready=CoresReadyBody(address,first);
        trace_[10]+=uint64_t(GetSystemCycle())-start;++trace_[11];
        return ready;''','''        const bool ready=CoresReadyBody(address,first);
        const auto end=uint64_t(GetSystemCycle());
        trace_[10]+=end-start;++trace_[11];
        if(partialWaves_<waves_) {
            if(ready)trace_[16+partialWaves_*24+22]=start;
            else trace_[16+partialWaves_*24+23]=end;
        }
        return ready;''')
    change('''        return Ready(marker_,base_+l_.PartialWaveReady(bank_,wave),epoch_);''','''        const uint32_t off=16+wave*24+10;
        const auto start=uint64_t(GetSystemCycle());
        if(!trace_[off])trace_[off]=start;
        const bool ready=Ready(marker_,base_+l_.PartialWaveReady(bank_,wave),epoch_);
        const auto end=uint64_t(GetSystemCycle());
        ++trace_[off+3];trace_[off+4]+=end-start;
        if(ready && !trace_[off+2])trace_[off+2]=end;
        if(!ready)trace_[off+1]=end;
        return ready;''')
    return source
