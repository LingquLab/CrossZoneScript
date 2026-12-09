"""Keep Ready16 slots and reuse safety; publish their immutable epoch in one DMA."""
def instrument(source):
 old='''        for(uint32_t replica=0;replica<kReadyReplicas;++replica)
            PublishEpoch(WaveReadyAddress(stage,wave,replica));'''
 new='''        DataCopy(Gm<uint64_t>(WaveReadyAddress(stage,wave,0)),
                 epochMarker_,kReadyReplicas*kLine/sizeof(uint64_t));'''
 assert source.count(old)==1;source=source.replace(old,new)
 old='        for (uint32_t i=0;i<4;++i) epochMarker_.SetValue(i,epoch_);'
 new='''        static_assert(111*1024+kReadyReplicas*kLine<=kConfigUb);
        for (uint32_t i=0;i<kReadyReplicas*kLine/sizeof(uint64_t);++i)
            epochMarker_.SetValue(i,epoch_);'''
 assert source.count(old)==1;return source.replace(old,new)
def instrument_transport(source):return source
