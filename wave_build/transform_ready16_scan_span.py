"""Single-variable status read spans, preserving epoch checks and DMA fences."""
def instrument(source):
 if MODE in ('incoming','both'):
  old='''        Read(status_,base_+l_.Wave(bank_,stage,0,0,wave),kRanks*kOwnerLanes*kLine);
        const uint32_t begin=stage ? c_->incomingCount[0] : 0;
        for (uint32_t i=0;i<c_->incomingCount[stage];++i) {
            const auto* p=incoming_+begin+i;
            if (status_.GetValue((p->peer*kOwnerLanes+p->lane)*kLine/sizeof(uint64_t))<epoch_) return false;
        }'''
  new='''        const uint32_t begin=stage ? c_->incomingCount[0] : 0;
        const uint32_t first=incomingFirst_[stage],last=incomingLast_[stage];
        Read(status_,base_+l_.Wave(bank_,stage,0,0,wave)+first*kLine,(last-first+1)*kLine);
        for (uint32_t i=0;i<c_->incomingCount[stage];++i) {
            const auto* p=incoming_+begin+i;
            if (status_.GetValue((p->peer*kOwnerLanes+p->lane-first)*kLine/sizeof(uint64_t))<epoch_) return false;
        }'''
  assert source.count(old)==1;source=source.replace(old,new)
  needle='        outgoing_=CacheLinks(outgoing,c_->outgoingCount[0]+c_->outgoingCount[1],kOutgoingUb);'
  init='''
        for(uint32_t stage=0;stage<kStages;++stage) {
            incomingFirst_[stage]=kRanks*kOwnerLanes;incomingLast_[stage]=0;
            const uint32_t begin=stage ? c_->incomingCount[0]:0;
            for(uint32_t i=0;i<c_->incomingCount[stage];++i) {
                const auto* p=incoming_+begin+i;
                const uint32_t slot=p->peer*kOwnerLanes+p->lane;
                if(slot<incomingFirst_[stage])incomingFirst_[stage]=slot;
                if(slot>incomingLast_[stage])incomingLast_[stage]=slot;
            }
        }'''
  assert source.count(needle)==1;source=source.replace(needle,needle+init)
  source=source.replace('private:', 'private:\n    uint32_t incomingFirst_[kStages]{},incomingLast_[kStages]{};',1)
 if MODE in ('cores','both'):
  old='''        Read(status_,address,kCores*kLine);
        for (uint32_t r=first;r<kCores;++r)
            if (status_.GetValue(r*kLine/sizeof(uint64_t))<epoch_) return false;'''
  new='''        Read(status_,address+first*kLine,(kCores-first)*kLine);
        for (uint32_t r=first;r<kCores;++r)
            if (status_.GetValue((r-first)*kLine/sizeof(uint64_t))<epoch_) return false;'''
  assert source.count(old)==1;source=source.replace(old,new)
 return source

def instrument_transport(source):return source
