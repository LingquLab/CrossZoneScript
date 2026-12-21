/*
 * Copyright (c) 2026 TileXR Project.
 * 在热路径外训练公共时钟模型，把同一参考起点和间隔反解为本卡 cycles。
 * 使用公共 diagnostics API；训练完成后销毁 detector，仅保留模型快照。
 */
#pragma once
#include <tilexr/diagnostics/straggler.h>
#include <tilexr/diagnostics/timestamp.h>
#include <cmath>
#include <iomanip>
struct ClockPacing {
    TileXRClockDriftModel model{};
    aclrtStream stream=nullptr;
    bool enabled=false,relative=false;
    uint64_t gapUs=0,periodUs=0,firstGapUs=0;
    void initialize(TileXRCommPtr comm, aclrtStream targetStream) {
        const char* gap=std::getenv("VERIFY_CLOCK_GAP_US");
        if(!gap || std::stoull(gap)==0) return;
        if(!comm) require(1,"Clock pacing requires TileXR");
        enabled=true; relative=std::getenv("VERIFY_CLOCK_RELATIVE")!=nullptr; stream=targetStream; gapUs=std::stoull(gap);
        firstGapUs=std::getenv("VERIFY_CLOCK_FIRST_GAP_US")?std::stoull(std::getenv("VERIFY_CLOCK_FIRST_GAP_US")):0;
        periodUs=std::getenv("VERIFY_CLOCK_PERIOD_US")?std::stoull(std::getenv("VERIFY_CLOCK_PERIOD_US")):gapUs*4;
        setenv("TILEXR_CLOCK_DRIFT_WINDOW_US","10000000",1);
        unsetenv("TILEXR_CLOCK_DRIFT_TRACK");
        TileXRStragglerConfig cfg{}; OK(TileXRStragglerConfigDefault(&cfg));
        cfg.clockSyncSamples=32; cfg.clockSyncWarmupSamples=8; cfg.timeoutMs=60000; cfg.maxCalibrationAgeMs=300000;
        cfg.outputDir=std::getenv("VERIFY_CLOCK_DIR");
        TileXRStraggler detector=nullptr; OK(TileXRStragglerCreate(comm,&cfg,&detector));
        bool ready=false;
        for(int i=0;i<160;++i) {
            TileXRClockSyncResult result{}; OK(TileXRClockSynchronize(detector,stream,&result));
            OK(TileXRClockGetDriftModel(detector,rankId,&model));
            int local=model.state==TILEXR_CLOCK_DRIFT_READY,all=0;
            MPI_Allreduce(&local,&all,1,MPI_INT,MPI_MIN,MPI_COMM_WORLD);
            if(rankId==0) std::cout<<"CLOCK_TRAIN round="<<i<<" precision_ns="<<result.precisionNs<<" all_ready="<<all<<std::endl;
            if(all) {ready=true;break;}
            if(model.state==TILEXR_CLOCK_DRIFT_UNSTABLE || model.state==TILEXR_CLOCK_DRIFT_INSUFFICIENT) require(1,"clock model rejected");
            std::this_thread::sleep_for(std::chrono::milliseconds(100));
        }
        if(!ready) require(1,"clock training did not reach READY");
        TileXR::TileXRClockDeviceModel snapshot{}; OK(TileXRClockMakeDeviceModel(&model,&snapshot));
        std::cout<<std::setprecision(17)<<"CLOCK_MODEL rank="<<rankId<<" anchor="<<model.anchorCycle<<" offset="<<model.offsetCycles<<" rate="<<model.rateCorrection<<" frequency="<<model.cyclesPerSecond<<" rms="<<model.fitRmsCycles<<" rate_se="<<model.rateStandardError<<" samples="<<model.sampleCount<<std::endl;
        std::cout<<"CLOCK_DEVICE_MODEL rank="<<rankId<<" version="<<snapshot.version<<" localAnchor="<<snapshot.localAnchor<<" referenceAnchor="<<snapshot.referenceAnchor<<" rateCorrectionQ32="<<snapshot.rateCorrectionQ32<<" cyclesPerSecond="<<snapshot.cyclesPerSecond<<std::endl;
        OK(TileXRStragglerDestroy(detector));
    }
    void clear() {
        for(const char*key:{"TILEXR_A5_BASE_CYCLE","TILEXR_A5_FIRST_GAP_CYCLES","TILEXR_A5_GAP_CYCLES","TILEXR_A5_PERIOD_CYCLES"}) unsetenv(key);
    }
    void schedule() {
        if(!enabled) return;
        if(relative) {
            uint64_t gap=static_cast<uint64_t>(std::ceil(gapUs*static_cast<long double>(model.cyclesPerSecond)/1000000/(1.0L+model.rateCorrection)));
            setenv("TILEXR_A5_BASE_CYCLE","0",1); setenv("TILEXR_A5_PERIOD_CYCLES","0",1); setenv("TILEXR_A5_FIRST_GAP_CYCLES","0",1);
            setenv("TILEXR_A5_GAP_CYCLES",std::to_string(gap).c_str(),1);
            std::cout<<"CLOCK_RELATIVE rank="<<rankId<<" gap="<<gap<<std::endl;return;
        }
        TileXRTimestampRecord* deviceRecord=nullptr; OK(aclrtMalloc(reinterpret_cast<void**>(&deviceRecord),sizeof(TileXRTimestampRecord),ACL_MEM_MALLOC_NORMAL_ONLY));
        OK(TileXRRecordTimestamp(stream,1,deviceRecord)); OK(aclrtSynchronizeStream(stream));
        TileXRTimestampRecord record{}; OK(aclrtMemcpy(&record,sizeof(record),deviceRecord,sizeof(record),ACL_MEMCPY_DEVICE_TO_HOST)); OK(aclrtFree(deviceRecord));
        int64_t now=0; OK(TileXRClockCorrectCycle(&model,record.localCycle,&now)); int64_t latest=0;
        MPI_Allreduce(&now,&latest,1,MPI_INT64_T,MPI_MAX,MPI_COMM_WORLD);
        const long double factor=1.0L+model.rateCorrection;
        if(!std::isfinite(factor) || factor<=0 || !model.cyclesPerSecond) require(1,"invalid clock slope");
        // 给所有 Host 留出设置同一绝对边界的时间，性能初始等待在额外预热中完成。
        const int64_t referenceTarget=latest+model.cyclesPerSecond/10;
        const long double localTarget=model.anchorCycle+(referenceTarget-static_cast<long double>(model.anchorCycle)-model.offsetCycles)/factor;
        if(localTarget<0 || localTarget>static_cast<long double>(INT64_MAX)) require(1,"clock target out of range");
        uint64_t base=static_cast<uint64_t>(std::ceil(localTarget));
        uint64_t gap=static_cast<uint64_t>(std::ceil(gapUs*static_cast<long double>(model.cyclesPerSecond)/1000000/factor));
        uint64_t period=0;
        uint64_t firstGap=firstGapUs?static_cast<uint64_t>(std::ceil(firstGapUs*static_cast<long double>(model.cyclesPerSecond)/1000000/factor)):0;
        period=(firstGap?firstGap:gap)+3*gap;
        setenv("TILEXR_A5_FIRST_GAP_CYCLES",std::to_string(firstGap).c_str(),1);
        setenv("TILEXR_A5_BASE_CYCLE",std::to_string(base).c_str(),1);
        setenv("TILEXR_A5_GAP_CYCLES",std::to_string(gap).c_str(),1);
        unsetenv("TILEXR_A5_PERIOD_CYCLES");
        std::cout<<"CLOCK_SCHEDULE rank="<<rankId<<" reference_target="<<referenceTarget<<" base="<<base<<" gap="<<gap<<" first_gap="<<firstGap<<" period="<<period<<std::endl;
    }
};
