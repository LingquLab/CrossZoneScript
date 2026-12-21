// Independent diagnostic only. No additional synchronization or launch of AllToAll.
#pragma once
#include <tilexr/diagnostics/device/clock.h>
struct EntryTrace {
    struct Row {
        int deviceMarkers=0;
        int64_t target=0,syncReturn=0,checkReturn=0,allreduceReturn=0,endlReturn=0,t0=0,launchBefore=0,launchAfter=0;
        TileXRClockDriftModel model{};
        TileXR::TileXRClockDeviceModel snapshot{};
    };
    std::vector<Row> rows;
    std::vector<TileXRTimestampRecord> host;
    TileXRTimestampRecord* device=nullptr;
    explicit EntryTrace(size_t batches):rows(batches),host(batches*3) {}
    static int64_t hostNow() {
        return std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::steady_clock::now().time_since_epoch()).count();
    }
    void allocate() {
        OK(aclrtMalloc(reinterpret_cast<void**>(&device),host.size()*sizeof(host[0]),ACL_MEM_MALLOC_NORMAL_ONLY));
        if(reinterpret_cast<uintptr_t>(device)%TILEXR_TIMESTAMP_SLOT_ALIGNMENT) require(1,"entry slots not aligned");
        OK(aclrtMemset(device,host.size()*sizeof(host[0]),0,host.size()*sizeof(host[0])));
    }
    void mark(aclrtStream stream,int batch,int index) {
        if(rows[batch].deviceMarkers) OK(TileXRRecordTimestamp(stream,100000+3*uint64_t(batch)+index,device+3*batch+index));
    }
    void readAndPrint(int batch) {
        const auto& r=rows[batch];
        // The original end-of-batch stream synchronization has already drained D2.
        // One readback for all three exclusive slots, never a per-round readback.
        int64_t corrected[3]={0,0,0};
        if(r.deviceMarkers) {
            OK(aclrtMemcpy(host.data()+3*batch,3*sizeof(host[0]),device+3*batch,3*sizeof(host[0]),ACL_MEMCPY_DEVICE_TO_HOST));
            for(int j=0;j<3;++j) {
                if(host[3*batch+j].recordId!=100000+3*uint64_t(batch)+j) require(1,"entry marker identity mismatch");
                OK(TileXR::TileXRClockCorrectDeviceCycle(r.snapshot,host[3*batch+j].localCycle,corrected[j]));
            }
            if(corrected[0]>corrected[1] || corrected[1]>corrected[2]) require(1,"entry markers out of order");
        }
        if(!(r.syncReturn<=r.checkReturn && r.checkReturn<=r.allreduceReturn && r.allreduceReturn<=r.endlReturn && r.endlReturn<=r.t0 && r.t0<=r.launchBefore && r.launchBefore<=r.launchAfter)) require(1,"entry Host order invalid");
        std::cout<<std::setprecision(17)<<"ENTRY rank="<<rankId<<" batch="<<batch<<" device_markers="<<r.deviceMarkers<<" target_ref="<<r.target
            <<" frequency="<<r.model.cyclesPerSecond<<" model_rms_cycles="<<r.model.fitRmsCycles<<" model_rate_se="<<r.model.rateStandardError
            <<" sync_return_ns="<<r.syncReturn<<" check_return_ns="<<r.checkReturn<<" allreduce_return_ns="<<r.allreduceReturn
            <<" endl_return_ns="<<r.endlReturn<<" t0_ns="<<r.t0<<" launch_before_ns="<<r.launchBefore<<" launch_after_ns="<<r.launchAfter;
        if(r.deviceMarkers) for(int j=0;j<3;++j) std::cout<<" d"<<j<<"_local="<<host[3*batch+j].localCycle<<" d"<<j<<"_ref="<<corrected[j];
        std::cout<<" host_reference_error_bound=unavailable d0_plus_H=estimate_only"<<std::endl;
        std::cout<<"ENTRY_MODEL rank="<<rankId<<" batch="<<batch<<" local_anchor="<<r.snapshot.localAnchor<<" reference_anchor="<<r.snapshot.referenceAnchor<<" rate_q32="<<r.snapshot.rateCorrectionQ32<<" frequency="<<r.snapshot.cyclesPerSecond<<std::endl;
    }
    void release() { OK(aclrtFree(device)); device=nullptr; }
};
