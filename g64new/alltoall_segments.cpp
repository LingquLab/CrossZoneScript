/*
 * Copyright (c) 2026 TileXR Project.
 * 功能：独立比较 TileXR Grouped 与 HCCL，校验变化输入并记录相同边界的批计时。
 * 调用关系：由 MPI 启动，每个 rank 使用一个 NPU 和一个 stream。
 * 资源：独立分配输入输出，完成同步后逐元素校验，失败时终止本次 MPI 作业。
 */
#include <mpi.h>
#include <dlfcn.h>
#include <acl/acl.h>
#include <hccl/hccl.h>
#include <tilexr/collectives.h>
#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <iostream>
#include <string>
#include <thread>
#include <vector>
#include <sstream>
int rankId;
void require(int result, const char* operation) {
    if (result) { std::cerr << "FAIL rank=" << rankId << " op=" << operation << " code=" << result << std::endl; MPI_Abort(MPI_COMM_WORLD, 2); std::abort(); }
}
#define OK(x) require((x), #x)
#include "clock_pacing_segments.h"
#include "grouped_clock_segment.h"
uint32_t pattern(int iteration, int source, int destination, size_t index) {
    uint32_t x = uint32_t(index) ^ (uint32_t(iteration + 1) * 0x9e3779b9U);
    x ^= uint32_t(source + 1) * 0x85ebca6bU;
    x ^= uint32_t(destination + 1) * 0xc2b2ae35U;
    x ^= x >> 16; x *= 0x7feb352dU; x ^= x >> 15; x *= 0x846ca68bU; return x ^ (x >> 16);
}
int main(int argc, char** argv) {
    MPI_Init(&argc, &argv); int ranks; MPI_Comm_rank(MPI_COMM_WORLD, &rankId); MPI_Comm_size(MPI_COMM_WORLD, &ranks);
    if (argc < 3) { if (!rankId) std::cerr << "backend(tilexr|hccl) mode(check|perf|profile) [bytes=1073741824] [rounds=20] [window=2] [delay_rank=-1] [delay_ms=20]\n"; MPI_Abort(MPI_COMM_WORLD,2); }
    const std::string backend=argv[1], mode=argv[2];
    if ((backend!="tilexr" && backend!="hccl") || (mode!="check" && mode!="perf" && mode!="profile")) MPI_Abort(MPI_COMM_WORLD,2);
    const size_t bytes=argc>3?std::stoull(argv[3]):1073741824ULL;
    const int rounds=argc>4?std::stoi(argv[4]):20, window=argc>5?std::stoi(argv[5]):2;
    const int delayRank=argc>6?std::stoi(argv[6]):-1, delayMs=argc>7?std::stoi(argv[7]):20;
    if (ranks!=64 || !bytes || bytes % (ranks*4) || rounds<=0 || window<1 || window>4) MPI_Abort(MPI_COMM_WORLD,2);
    MPI_Comm local; MPI_Comm_split_type(MPI_COMM_WORLD,MPI_COMM_TYPE_SHARED,0,MPI_INFO_NULL,&local);
    int device,localRanks; MPI_Comm_rank(local,&device); MPI_Comm_size(local,&localRanks); if(localRanks!=8) MPI_Abort(MPI_COMM_WORLD,2);
    OK(aclInit(nullptr)); OK(aclrtSetDevice(device)); aclrtStream stream; OK(aclrtCreateStream(&stream));
    OK(aclrtSynchronizeStream(stream)); MPI_Barrier(MPI_COMM_WORLD);
    std::cout<<"SETUP rank="<<rankId<<" backend="<<backend<<" stage=runtime-ready"<<std::endl;
    TileXRCommPtr tc=nullptr; HcclComm hc=nullptr;
    if(backend=="tilexr") { OK(TileXRCommInitRankWithSharedQpDomain(61,ranks,rankId,&tc)); }
    else { HcclRootInfo root{}; if(!rankId) OK(HcclGetRootInfo(&root)); MPI_Bcast(&root,sizeof(root),MPI_BYTE,0,MPI_COMM_WORLD); OK(HcclCommInitRootInfo(ranks,&root,rankId,&hc)); }
    std::cout<<"SETUP rank="<<rankId<<" backend="<<backend<<" stage=comm-ready"<<std::endl;
    using CheckA5=int(*)(TileXRCommPtr);
    auto checkA5=reinterpret_cast<CheckA5>(dlsym(RTLD_DEFAULT,"TileXRCheckA5AllToAll"));
    if(tc && std::getenv("VERIFY_REQUIRE_CHECK") && !checkA5) require(1,"required A5 error readback symbol missing");
    auto verifyState=[&]() {
        int local=tc && checkA5?checkA5(tc):0,any=0,failed=local!=0;
        MPI_Allreduce(&failed,&any,1,MPI_INT,MPI_MAX,MPI_COMM_WORLD);
        if(any) { std::cerr<<"FAIL rank="<<rankId<<" A5_STATE code="<<local<<std::endl; if(tc) TileXRCommDestroy(tc); MPI_Abort(MPI_COMM_WORLD,4); std::abort(); }
    };
    const size_t count=bytes/ranks/4;
    auto launch=[&](void* send,void* recv) { if(tc && std::getenv("VERIFY_MAGIC_SKIP")) { int64_t magic=0; OK(TileXRCommNextMagic(tc,&magic)); } if(tc) OK(TileXRAllToAll(send,recv,count,TileXR::TILEXR_DATA_TYPE_INT32,tc,stream)); else OK(HcclAlltoAll(send,count,HCCL_DATA_TYPE_INT32,recv,count,HCCL_DATA_TYPE_INT32,hc,stream)); };
    const int slots=mode=="check"?window:1; std::vector<void*> send(slots),recv(slots),host(slots);
    for(int s=0;s<slots;++s) { OK(aclrtMalloc(&send[s],bytes,ACL_MEM_MALLOC_HUGE_FIRST)); OK(aclrtMalloc(&recv[s],bytes,ACL_MEM_MALLOC_HUGE_FIRST)); OK(aclrtMallocHost(&host[s],bytes)); }
    auto fill=[&](int slot,int iteration) { auto p=static_cast<uint32_t*>(host[slot]); for(int d=0;d<ranks;++d) for(size_t j=0;j<count;++j) p[d*count+j]=pattern(iteration,rankId,d,j); OK(aclrtMemcpy(send[slot],bytes,p,bytes,ACL_MEMCPY_HOST_TO_DEVICE)); OK(aclrtMemset(recv[slot],bytes,0xa5,bytes)); };
    auto validate=[&](int slot,int iteration) { OK(aclrtMemcpy(host[slot],bytes,recv[slot],bytes,ACL_MEMCPY_DEVICE_TO_HOST)); auto p=static_cast<uint32_t*>(host[slot]); uint64_t errors=0; for(int s=0;s<ranks;++s) for(size_t j=0;j<count;++j) if(p[s*count+j]!=pattern(iteration,s,rankId,j)) { if(errors++<4) std::cerr<<"MISMATCH rank="<<rankId<<" iteration="<<iteration<<" source="<<s<<" index="<<j<<" got="<<p[s*count+j]<<" expected="<<pattern(iteration,s,rankId,j)<<std::endl; } if(errors) MPI_Abort(MPI_COMM_WORLD,3); std::cout<<"CHECK rank="<<rankId<<" iteration="<<iteration<<" bytes="<<bytes<<" errors=0"<<std::endl; };
    ClockPacing pacing;
    if(mode=="check") {
        pacing.initialize(tc,stream);
        for(int base=0;base<rounds;base+=slots) {
            const int n=std::min(slots,rounds-base); for(int s=0;s<n;++s) fill(s,base+s);
            MPI_Barrier(MPI_COMM_WORLD); pacing.schedule();
            for(int s=0;s<n;++s) { if(rankId==delayRank) std::this_thread::sleep_for(std::chrono::milliseconds(delayMs)); launch(send[s],recv[s]); }
            OK(aclrtSynchronizeStream(stream)); verifyState(); for(int s=0;s<n;++s) validate(s,base+s);
        }
    } else {
        fill(0,0);
        std::string profileDir; if(const char* p=std::getenv("TILEXR_PROFILING_OUTPUT_DIR")) { profileDir=p; unsetenv("TILEXR_PROFILING_OUTPUT_DIR"); }
        pacing.clear();
        for(int i=0;i<30;++i) launch(send[0],recv[0]); OK(aclrtSynchronizeStream(stream)); verifyState();
        validate(0,0); fill(0,1000000); launch(send[0],recv[0]); OK(aclrtSynchronizeStream(stream)); verifyState(); validate(0,1000000);
        struct ScanConfig { std::string label; int sendWindow; uint64_t firstUs,gapUs; int primary=768; };
        std::vector<ScanConfig> configs;
        if(const char*plan=std::getenv("VERIFY_SCAN_PLAN")) {
            if(!tc || mode!="perf") require(1,"scan requires TileXR perf");
            std::stringstream all(plan);std::string item;
            while(std::getline(all,item,';')) {
                std::replace(item.begin(),item.end(),',',' ');std::stringstream row(item);ScanConfig cfg{};
                if(!(row>>cfg.label>>cfg.sendWindow>>cfg.firstUs>>cfg.gapUs) || cfg.sendWindow<1 || cfg.sendWindow>4 || !cfg.firstUs || !cfg.gapUs) require(1,"invalid scan plan");
                if(row>>cfg.primary) { if(cfg.primary<1 || cfg.primary>1023) require(1,"invalid primary ratio"); std::string extra; if(row>>extra) require(1,"extra scan field"); } else if(!row.eof()) require(1,"invalid primary field");
                configs.push_back(cfg);
            }
            if(configs.empty()) require(1,"empty scan plan");
            setenv("VERIFY_CLOCK_GAP_US",std::to_string(configs[0].gapUs).c_str(),1);
            setenv("VERIFY_CLOCK_FIRST_GAP_US",std::to_string(configs[0].firstUs).c_str(),1);
        } else configs.push_back({"single",0,0,0});
        pacing.initialize(tc,stream);
        int calibrationGeneration=pacing.enabled?1:0;
        auto calibratedAt=std::chrono::steady_clock::now();
        const int batches=mode=="profile"?1:(std::getenv("VERIFY_BATCHES")?std::stoi(std::getenv("VERIFY_BATCHES")):7);
        const int iterations=mode=="profile"?4:(std::getenv("VERIFY_ITERS")?std::stoi(std::getenv("VERIFY_ITERS")):100);
        if(batches<1 || iterations<1) require(1,"invalid measurement counts");
        const int segmentK=std::getenv("VERIFY_SEGMENT_K")?std::stoi(std::getenv("VERIFY_SEGMENT_K")):0;
        const int guardUs=std::getenv("VERIFY_SEGMENT_GUARD_US")?std::stoi(std::getenv("VERIFY_SEGMENT_GUARD_US")):200;
        if(segmentK<0 || guardUs<=0 || guardUs>100000) require(1,"invalid segment parameters");
        TileXRTimestampRecord* segmentSlot=nullptr; OK(aclrtMalloc(reinterpret_cast<void**>(&segmentSlot),sizeof(TileXRTimestampRecord),ACL_MEM_MALLOC_NORMAL_ONLY));
        struct SegmentLog { int end; int64_t planned,latest,next; double wall; };
        aclrtEvent start,stop; OK(aclrtCreateEvent(&start)); OK(aclrtCreateEvent(&stop));
        for(size_t configIndex=0;configIndex<configs.size();++configIndex) {
            const auto&cfg=configs[configIndex];
            if(cfg.sendWindow) {
                setenv("TILEXR_A5_SEND_WINDOW",std::to_string(cfg.sendWindow).c_str(),1);
                setenv("VERIFY_CLOCK_GAP_US",std::to_string(cfg.gapUs).c_str(),1);
                setenv("VERIFY_CLOCK_FIRST_GAP_US",std::to_string(cfg.firstUs).c_str(),1);
                pacing.gapUs=cfg.gapUs;pacing.firstGapUs=cfg.firstUs;
            }
            int ratioMin=0,ratioMax=0;
            int64_t declared[]={int64_t(iterations),segmentK,guardUs,cfg.sendWindow,cfg.primary,int64_t(cfg.firstUs),int64_t(cfg.gapUs)};
            int64_t lowest[7],highest[7];
            MPI_Allreduce(declared,lowest,7,MPI_INT64_T,MPI_MIN,MPI_COMM_WORLD);
            MPI_Allreduce(declared,highest,7,MPI_INT64_T,MPI_MAX,MPI_COMM_WORLD);
            for(int c=0;c<7;++c) if(lowest[c]!=highest[c]) require(1,"segment configuration mismatch");
            MPI_Allreduce(&cfg.primary,&ratioMin,1,MPI_INT,MPI_MIN,MPI_COMM_WORLD);
            MPI_Allreduce(&cfg.primary,&ratioMax,1,MPI_INT,MPI_MAX,MPI_COMM_WORLD);
            if(ratioMin!=ratioMax || ratioMin<1 || ratioMax>1023) require(1,"primary ratio rank disagreement");
            setenv("TILEXR_A5_PRIMARY_1024",std::to_string(cfg.primary).c_str(),1);
            double age=std::chrono::duration<double>(std::chrono::steady_clock::now()-calibratedAt).count(),oldest=0;
            MPI_Allreduce(&age,&oldest,1,MPI_DOUBLE,MPI_MAX,MPI_COMM_WORLD);
            if(pacing.enabled && oldest>240) { pacing.clear();pacing.initialize(tc,stream);calibratedAt=std::chrono::steady_clock::now();++calibrationGeneration;oldest=0; }
            std::cout<<"CONFIG_START rank="<<rankId<<" index="<<configIndex<<" label="<<cfg.label<<" send_window="<<cfg.sendWindow<<" first_us="<<cfg.firstUs<<" gap_us="<<cfg.gapUs<<" primary_1024="<<cfg.primary<<" planned_cross_primary_bytes="<<uint64_t(56)*cfg.primary*16384<<" planned_cross_secondary_bytes="<<uint64_t(56)*(1024-cfg.primary)*16384<<" calibration_generation="<<calibrationGeneration<<" oldest_model_age_s="<<oldest<<std::endl;
        for(int localBatch=0;localBatch<batches;++localBatch) {
            const int b=int(configIndex)*batches+localBatch;
            fill(0,b);
            MPI_Barrier(MPI_COMM_WORLD); pacing.schedule();
            if(pacing.enabled) { auto initial0=std::chrono::steady_clock::now(); launch(send[0],recv[0]); OK(aclrtSynchronizeStream(stream)); verifyState(); auto initial1=std::chrono::steady_clock::now(); std::cout<<"INITIAL_PACING rank="<<rankId<<" batch="<<b<<" wall_us="<<std::chrono::duration<double,std::micro>(initial1-initial0).count()<<std::endl; }
            if(mode=="profile" && !profileDir.empty()) setenv("TILEXR_PROFILING_OUTPUT_DIR",profileDir.c_str(),1);
            if(!pacing.enabled || pacing.relative) require(1,"segments require absolute Clock");
            const int64_t periodRef=static_cast<int64_t>(std::ceil((pacing.firstGapUs+3*pacing.gapUs)*static_cast<long double>(pacing.model.cyclesPerSecond)/1000000));
            const int64_t guardRef=static_cast<int64_t>(std::ceil(guardUs*static_cast<long double>(pacing.model.cyclesPerSecond)/1000000));
            int64_t segmentStart=pacing.referenceTarget+periodRef;
            int segmentBegin=0;int64_t marker=1;
            std::vector<SegmentLog> segmentLogs;
            auto t0=std::chrono::steady_clock::now(); OK(aclrtRecordEvent(start,stream));
            for(int i=0;i<iterations;++i) {
                launch(send[0],recv[0]);
                if(segmentK && (i+1)%segmentK==0 && i+1<iterations) {
                    const int64_t planned=segmentStart+int64_t(i+1-segmentBegin)*periodRef;
                    TileXRGroupedClock::Boundary out{};
                    auto boundary0=std::chrono::steady_clock::now();
                    int rc=TileXRGroupedClock::Realign(MPI_COMM_WORLD,tc,stream,pacing.model,segmentSlot,marker++,planned,guardRef,out);
                    auto boundary1=std::chrono::steady_clock::now();
                    if(rc) { if(tc) TileXRCommDestroy(tc); require(rc,"segment Realign failed"); }
                    segmentLogs.push_back({i+1,planned,out.latest,out.next,std::chrono::duration<double,std::micro>(boundary1-boundary0).count()});
                    segmentStart=out.next;segmentBegin=i+1;
                }
            }
            OK(TileXRRecordTimestamp(stream,static_cast<uint64_t>(marker),segmentSlot));
            OK(aclrtRecordEvent(stop,stream)); OK(aclrtSynchronizeStream(stream)); auto t1=std::chrono::steady_clock::now(); verifyState();
            float ms=0; OK(aclrtEventElapsedTime(&ms,start,stop)); double eventUs=double(ms)*1000/iterations,wallUs=std::chrono::duration<double,std::micro>(t1-t0).count()/iterations;
            double maxEvent,maxWall; MPI_Allreduce(&eventUs,&maxEvent,1,MPI_DOUBLE,MPI_MAX,MPI_COMM_WORLD); MPI_Allreduce(&wallUs,&maxWall,1,MPI_DOUBLE,MPI_MAX,MPI_COMM_WORLD);
            std::cout<<"SAMPLE rank="<<rankId<<" backend="<<backend<<" batch="<<b<<" event_us="<<eventUs<<" wall_us="<<wallUs<<std::endl;
            if(!rankId) std::cout<<"BATCH backend="<<backend<<" batch="<<b<<" bytes="<<bytes<<" iterations="<<iterations<<" max_rank_event_us="<<maxEvent<<" max_rank_wall_us="<<maxWall<<" event_GBps="<<bytes/maxEvent/1000<<" wall_GBps="<<bytes/maxWall/1000<<std::endl;
            TileXRTimestampRecord finalStamp{}; OK(aclrtMemcpy(&finalStamp,sizeof(finalStamp),segmentSlot,sizeof(finalStamp),ACL_MEMCPY_DEVICE_TO_HOST));
            if(finalStamp.recordId!=static_cast<uint64_t>(marker)) require(1,"segment final marker mismatch");
            int64_t finalRef=0; OK(TileXRClockCorrectCycle(&pacing.model,finalStamp.localCycle,&finalRef));
            const int64_t expectedEnd=segmentStart+int64_t(iterations-segmentBegin)*periodRef;
            std::cout<<"SEGMENT_END rank="<<rankId<<" batch="<<b<<" K="<<segmentK<<" guard_us="<<guardUs<<" boundaries="<<segmentLogs.size()<<" period_ref="<<periodRef<<" final_ref="<<finalRef<<" expected_end="<<expectedEnd<<" final_excess_us="<<double(finalRef-expectedEnd)*1e6/pacing.model.cyclesPerSecond<<std::endl;
            for(const auto&entry:segmentLogs) std::cout<<"SEGMENT_BOUNDARY rank="<<rankId<<" batch="<<b<<" end="<<entry.end<<" planned="<<entry.planned<<" latest="<<entry.latest<<" next="<<entry.next<<" shift_us="<<double(entry.next-entry.planned)*1e6/pacing.model.cyclesPerSecond<<" realign_wall_us="<<entry.wall<<std::endl;
            validate(0,b);
            // 用独立变化输入和清零输出验证设备未在批内报错后静默跳过后续调用。
            if(mode=="perf") { pacing.clear(); fill(0,b+1000); launch(send[0],recv[0]); OK(aclrtSynchronizeStream(stream)); verifyState(); validate(0,b+1000); }
        }
            std::cout<<"CONFIG_END rank="<<rankId<<" index="<<configIndex<<" label="<<cfg.label<<std::endl;
        }
        OK(aclrtFree(segmentSlot));
        OK(aclrtDestroyEvent(start)); OK(aclrtDestroyEvent(stop));
    }
    OK(aclrtSynchronizeStream(stream));
    if(tc) OK(TileXRCommDestroy(tc)); else OK(HcclCommDestroy(hc));
    for(int s=0;s<slots;++s) { OK(aclrtFree(send[s])); OK(aclrtFree(recv[s])); OK(aclrtFreeHost(host[s])); }
    OK(aclrtDestroyStream(stream)); OK(aclrtResetDevice(device)); OK(aclFinalize());
    std::cout<<"PASS rank="<<rankId<<" backend="<<backend<<" mode="<<mode<<std::endl; MPI_Comm_free(&local); MPI_Finalize();
}
