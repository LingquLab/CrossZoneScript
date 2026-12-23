#if SINGLE
#include "base.hpp"
#else
#include "fixture.hpp"
#endif
#include <array>
#include <memory>
#include "check.hpp"
namespace {
constexpr unsigned T=1024,H=5120,I=2304,L=6,B=50,N=48,Calls=30;
struct Probe {
    DeviceWgsContext c;
    aclrtBinHandle bin{};
    aclrtFuncHandle fn{};
    aclrtStream stream{};
    std::array<RunConfig,Calls> jobs{};
    static unsigned expert(unsigned b){return SINGLE ? b/8 : (b/4)%6;}
    static unsigned first(unsigned b){return 128*(SINGLE ? b%8 : (b/24)*4+b%4);}
    void snapshot(unsigned ep) {
        const auto base=c.host_cfg.workspace_base;
        const auto& rt=c.host_cfg.regions;
        c.host_cfg.epoch=c.dev_cfg.epoch=ep;
        std::fill(c.h_ws.begin(),c.h_ws.end(),0);
        std::fill(c.h_w4_l1.begin(),c.h_w4_l1.end(),0);
        std::fill(c.h_w4_l2.begin(),c.h_w4_l2.end(),0);
        auto x=region_ptr<uint8_t>(base,rt.x1,0);
        std::memset(region_ptr<uint8_t>(base,rt.sf1,0),0x7f,rt.sf1.bytes);
        std::memset(c.h_ws.data()+rt.z.offset,0xff,rt.z.bytes);
        // Epoch 7 matches the zero performance fixture. Epochs 1/2 use
        // a different output column per physical expert and opposite halves.
        if(ep!=7) for(unsigned e=0;e<L;e++) {
            auto w1=c.h_w4_l1.data()+w4_l1_expert_byte_offset(e,H,I);
            set_w4_elem(w1,H,0,0,2);
            set_w4_elem(w1,H,0,256,2);
            set_w4_elem(c.h_w4_l2.data()+w4_l2_expert_byte_offset(e,H,I),I,0,e,2);
        }
        std::vector<BlockSpec> specs;
        for(unsigned b=0;b<N;b++){
            specs.push_back({0,SINGLE ? b/8 : b/4,first(b),128,std::vector<float>(128,.5f)});
            if(ep!=7 && ((first(b)<512)==(ep==1)))
                for(unsigned m=0;m<128;m++) x[x1_byte_offset(b,m,0,H)]=0x38;
        }
        c.prepare_dispatch_snapshot(specs);
    }
    void signals(unsigned n) {
        const auto& rt=c.host_cfg.regions;
        auto off=rt.local_signal_zero_begin,len=rt.local_signal_zero_bytes;
        const auto base=c.host_cfg.workspace_base;
        ACL_CHECK(aclrtMemcpy(c.h_ws.data()+off,len,(uint8_t*)c.d_ws+n*rt.total_bytes+off,len,ACL_MEMCPY_DEVICE_TO_HOST));
        for(const auto& reg:{rt.w_end,rt.g_end,rt.s_end}) CHECK(*signal_ptr(base,reg,0)==c.host_cfg.epoch);
        for(unsigned i=0;i<5;i++) CHECK(*signal_ptr(base,rt.abort_slots,i)==0);
        for(unsigned b=0;b<N;b++) {
            CHECK(*signal_ptr(base,rt.g_done,b)==1);
            for(unsigned j=0;j<10;j++) CHECK(*signal_ptr(base,rt.z_ready,z_ready_flat_idx(b,j,10))==1);
        }
        if(!SINGLE) check_order(c.host_cfg,0,9,10);
        else for(unsigned s=0;s<3;s++) for(auto reg:{rt.w1_free,rt.w2_free})
            CHECK(*signal_ptr(base,reg,s)==2);
    }
    void compare(const char* label,unsigned n) {
        const auto& rt=c.host_cfg.regions;
        const auto bytes=N*128ull*H*2;
        auto z=region_ptr<uint16_t>(c.host_cfg.workspace_base,rt.z,0);
        ACL_CHECK(aclrtMemcpy(z,bytes,(uint8_t*)c.d_ws+n*rt.total_bytes+rt.z.offset,bytes,ACL_MEMCPY_DEVICE_TO_HOST));
        double max_abs=0,max_rel=0; size_t bad=0, nonzero=0;
        for(size_t i=0;i<bytes/2;i++){
            unsigned b=i/(128*H), ep=c.host_cfg.epoch;
            double got=bf16_to_f32(z[i]);
            double ref=ep!=7 && ((first(b)<512)==(ep==1)) && i%H==expert(b) ? .375 : 0.;
            const double diff=std::abs(got-ref),rel=diff/std::max(1e-3,std::abs(ref));
            max_abs=std::max(max_abs,diff);max_rel=std::max(max_rel,rel);
            if(!std::isfinite(got)||!std::isfinite(ref)||(diff>0.12 && rel>0.035)) bad++;
            nonzero+=(got!=0.0);
        }
        std::printf("VERIFY %s checked=%llu max_abs=%.9g max_rel=%.9g bad=%zu nonzero=%zu\n",label,
            (unsigned long long)(bytes/2),max_abs,max_rel,bad,nonzero);std::fflush(stdout);
        CHECK(!bad && max_abs==0 && nonzero==(c.host_cfg.epoch==7 ? 0u : 3072u));
        auto fp=std::fopen((std::string(label)+".bin").c_str(),"wb");
        CHECK(fp && std::fwrite(z,1,bytes,fp)==bytes);
        CHECK(std::fclose(fp)==0);
    }
    void prepare() {
        c.allocate(L,0,T,T,H,I,B,32,16,18,1,7.f);
        for(unsigned ep:{1u,2u}){
            snapshot(ep); c.upload_all(stream);launch_kernel(fn,c.dev_cfg,stream);
            ACL_CHECK(aclrtSynchronizeStream(stream));
            signals(0);compare(ep==1?"epoch1":"epoch2",0);
        }
        snapshot(7); c.upload_all(stream);
        const auto stride=c.dev_cfg.regions.total_bytes;
        for(unsigned n=0;n<Calls;n++) {
            if(n) ACL_CHECK(aclrtMemcpyAsync((uint8_t*)c.d_ws+n*stride,stride,c.d_ws,stride,ACL_MEMCPY_DEVICE_TO_DEVICE,stream));
            auto& job=jobs[n];job=c.dev_cfg;job.workspace_base+=n*stride;
            job.regions.total_bytes=job.workspace_bytes=(Calls-n)*stride;
            // Independent signal and scratch storage, identical immutable input and Z addresses.
            for(auto region:{&job.regions.x1,&job.regions.sf1,&job.regions.z})
                region->offset+=(Calls-1-n)*stride;
            validate_run_config(job,false,pool_mask(PoolId::kG)|pool_mask(PoolId::kS)|pool_mask(PoolId::kW));
        }
        ACL_CHECK(aclrtSynchronizeStream(stream));
    }
};
}
extern "C" void* wgs_prepare(const char* path,void* stream) {
    auto q=std::make_unique<Probe>(); q->stream=(aclrtStream)stream;
    ACL_CHECK(aclrtBinaryLoadFromFile(path,nullptr,&q->bin));
    ACL_CHECK(aclrtBinaryGetFunction(q->bin,"megamoe_pooled_wgs_stage2",&q->fn));
    q->prepare(); return q.release();
}
extern "C" void wgs_submit30(void* arg) {
    auto& q=*(Probe*)arg;
    for(const auto& job:q.jobs) launch_kernel(q.fn,job,q.stream);
}
extern "C" int wgs_validate(void* arg){
    std::unique_ptr<Probe> q((Probe*)arg);
    ACL_CHECK(aclrtSynchronizeStream(q->stream));
    for(unsigned n=0;n<Calls;n++) q->signals(n);
    q->compare("capture30",Calls-1);
    q->c.free_all(); ACL_CHECK(aclrtBinaryUnLoad(q->bin)); return 0;
}
