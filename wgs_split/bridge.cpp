#include "fixture.hpp"
#include <array>
#include <memory>
#include "check.hpp"
namespace {
constexpr unsigned T=1024,H=5120,I=2304,L=6,B=76,N=56,Calls=30;
struct Source { unsigned rank,token,k; };
struct Probe {
    DeviceWgsContext c;
    aclrtBinHandle bin{};
    aclrtFuncHandle fn{};
    aclrtStream stream{};
    std::array<RunConfig,Calls> jobs{};
    std::vector<float> golden;
    void snapshot(unsigned ep) {
        auto& sh=c.host_cfg.shape;
        c.host_cfg.epoch=c.dev_cfg.epoch=ep;
        std::array<std::vector<Source>,L> local;
        for(unsigned r=0;r<64;r++) for(unsigned t=0;t<T;t++) for(unsigned k=0;k<6;k++){
            auto e=route_expert_for(r,t,k,384,6);
            if(e>=0 && e<L) local[e].push_back({r,t,k});
        }
        for(const auto& bucket:local) CHECK(bucket.size()==T);
        std::vector<int64_t> ids;
        std::vector<float> alphas;
        fill_inputs_for_epoch(sh,ep,c.h_input_x,c.h_input_x_sf,ids,alphas);
        std::vector<BlockSpec> specs;
        for(unsigned k=0;k<8;k++) specs.push_back({1,kNone,k*128,128,{}});
        for(unsigned e=0;e<2*L;e++) for(unsigned k=0;k<4;k++)
            specs.push_back({0,e,(e/L*4+k)*128,128,{}});
        CHECK(specs.size()==N);
        c.prepare_dispatch_snapshot(specs);
        const auto base=c.host_cfg.workspace_base;
        const auto& rt=c.host_cfg.regions;
        std::memset(c.h_ws.data()+rt.z.offset,0xff,rt.z.bytes);
        golden.clear();
        std::vector<float> ref;
        for(unsigned b=0;b<N;b++) for(unsigned m=0;m<128;m++){
            unsigned t=specs[b].first+m,e=specs[b].expert;
            bool shared=b<8; if(!shared) e%=L;
            auto row=shared?Source{0,t,0}:local[e][t];
            float alpha=shared?1.f:topk_weight_for(row.rank,row.token,row.k,6);
            if(!shared){
                auto& d=row_desc_ptr(base,rt,b,0)[m];
                d.src_rank=row.rank; d.token=row.token; d.topk_pos=row.k;
                d.return_id=row.token*6+row.k; d.alpha=alpha;
                for(unsigned kb=0;kb<H/256;kb++) {
                    auto code=x_code_for(row.rank,row.token,kb,ep);
                    auto scale=x_sf_for(row.rank,row.token,kb,ep);
                    std::memset(region_ptr<uint8_t>(base,rt.x1,x1_byte_offset(b,m,kb*256,H)),code,256);
                    auto sf=region_ptr<uint16_t>(base,rt.sf1,0)+sf1_elem_offset(b,m,kb*4,H);
                    std::fill_n(sf,4,uint16_t(scale*257u));
                }
            }
            auto origin=sh;origin.rank=row.rank;
            eval_expert_slices(origin,7.f,ep,row.token,shared,shared?0:e,alpha,ref);
            golden.insert(golden.end(),ref.begin(),ref.end());
        }
        CHECK(golden.size()==N*128*10);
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
        check_order(c.host_cfg,8,9,10);
    }
    void compare(const char* label,unsigned n) {
        const auto& rt=c.host_cfg.regions;
        const auto bytes=N*128ull*H*2;
        auto z=region_ptr<uint16_t>(c.host_cfg.workspace_base,rt.z,0);
        ACL_CHECK(aclrtMemcpy(z,bytes,(uint8_t*)c.d_ws+n*rt.total_bytes+rt.z.offset,bytes,ACL_MEMCPY_DEVICE_TO_HOST));
        double max_abs=0,max_rel=0; size_t bad=0, nonzero=0;
        for(size_t i=0;i<bytes/2;i++){
            double got=bf16_to_f32(z[i]),ref=golden[i/512];
            const double diff=std::abs(got-ref),rel=diff/std::max(1e-3,std::abs(ref));
            max_abs=std::max(max_abs,diff);max_rel=std::max(max_rel,rel);
            if(!std::isfinite(got)||!std::isfinite(ref)||(diff>0.12 && rel>0.035)) bad++;
            nonzero+=(got!=0.0);
        }
        std::printf("VERIFY %s checked=%llu max_abs=%.9g max_rel=%.9g bad=%zu nonzero=%zu\n",label,
            (unsigned long long)(bytes/2),max_abs,max_rel,bad,nonzero);std::fflush(stdout);
        CHECK(!bad && nonzero>0);
        auto fp=std::fopen((std::string(label)+".bin").c_str(),"wb");
        CHECK(fp && std::fwrite(z,1,bytes,fp)==bytes);
        CHECK(std::fclose(fp)==0);
    }
    void prepare() {
        c.allocate(L,1,T,T,H,I,B,32,16,16,1,7.f);
        fill_local_weights(c.host_cfg.shape,c.h_w4_l1,c.h_wsf_l1,c.h_w4_l2,c.h_wsf_l2,
            c.h_shared_w1,c.h_shared_wsf1,c.h_shared_w2,c.h_shared_wsf2);
        for(unsigned ep:{1u,2u}){
            snapshot(ep); c.upload_all(stream);launch_kernel(fn,c.dev_cfg,stream);
            ACL_CHECK(aclrtSynchronizeStream(stream));
            signals(0);compare(ep==1?"epoch1":"epoch2",0);
        }
        snapshot(1); c.upload_all(stream);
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
