"""Generate a test-only host adapter; never edits the five device modules."""
from pathlib import Path
import hashlib,json,sys
repo=Path(sys.argv[1]).resolve();out=Path(sys.argv[2]).resolve();out.mkdir(parents=True,exist_ok=True)
source=repo/'tests/megamoe_pooled/full5_distributed_host.cpp'
text=source.read_text()
assert 'constexpr uint64_t kPayloadOffset = TileXR::TILEXR_FLAG_BUFF_BYTES;' in text
# Payload offset is a host-only channel binding parameter, private to this adapter.
text=text.replace('constexpr uint64_t kPayloadOffset = TileXR::TILEXR_FLAG_BUFF_BYTES;', 'uint64_t kPayloadOffset = TileXR::TILEXR_FLAG_BUFF_BYTES;')
# Torch owns ACL initialization/device lifetime. Never reset the selected device.
text=text.replace('acl_check(aclInit(nullptr), "aclInit");','/* ACL context already owned by torch_npu. */')
text=text.replace('acl_check(aclrtResetDevice(static_cast<int>(opt.effective_device_id())), "aclrtResetDevice");','/* No aclrtResetDevice in this test adapter. */')
text=text.replace('acl_check(aclFinalize(), "aclFinalize");','/* No aclFinalize: torch owns process ACL lifetime. */')
# External registration is supported only when communicator-owned peer-memory
# registration is disabled. This is a private host-test binding, not a SDK patch.
assert text.count('{"TILEXR_UDMA_USE_PEER_MEM", "1"}')==1
text=text.replace('{"TILEXR_UDMA_USE_PEER_MEM", "1"}', '{"TILEXR_UDMA_USE_PEER_MEM", "0"}')
assert text.count(' && args->udmaRegistryPtr != nullptr')==1
text=text.replace(' && args->udmaRegistryPtr != nullptr', '')
# TileXR BuildMemInfo saturates its uint32 length.  The authoritative
# registration and per-slot offset checks must always use the full uint64 size.
assert text.count('mem.len >= remote_reg.bytes')==2
assert text.count('rm.len >= kPayloadOffset + sym_total_bytes')==1
text=text.replace('mem.len >= remote_reg.bytes',
                  'remote_reg.bytes == args.peerMemBytes && mem.len == std::min<uint64_t>(remote_reg.bytes, UINT32_MAX)')
text=text.replace('rm.len >= kPayloadOffset + sym_total_bytes',
                  'rm.len == std::min<uint64_t>(args.peerMemBytes, UINT32_MAX) && c::contains(args.peerMemBytes, kPayloadOffset, sym_total_bytes) && remote_ws_base == rm.addr + kPayloadOffset')
(out/'upstream_host_adapter.cpp').write_text(text)
body=text.split('void execute(Runtime& rt, const Full5Options& o) {',1)[1]
body=body.split('    uint32_t next_epoch = 1u;',1)[0]
assert body.count('rt.initialize(o);')==1
body=body.replace('rt.initialize(o);','/* One shared transport initialized by cohort. */')
# Expand only the producer's registered-source extent, permitting all 30 launches
# to reuse the first input tensor while each call retains isolated signal inboxes.
needle='    run.num_comm_channels = static_cast<uint32_t>(h_channels.size());'
body=body.replace(needle,'''    for (auto& ch : h_channels) {
        if (ch.owner_pool == static_cast<uint32_t>(p::PoolId::kD)) {
            ch.local_reg_base = reinterpret_cast<uintptr_t>(rt.args->peerMems[rank]);
            ch.local_reg_bytes = rt.args->peerMemBytes;
            ch.local_src_offset = 0u;
            ch.local_src_bytes = rt.args->peerMemBytes;
        }
    }
    if (!h_channels.empty()) rt.comm_descs.upload(h_channels.data(), h_channels.size()*sizeof(h_channels[0]));
'''+needle)
# The native launch lambda is unused during pre-initialization.
a=body.index('    auto launch_full5_kernel = ');b=body.index('    if (rank == 0u)',a)
body=body[:a]+body[b:]
body+='''
    upload_inputs(epoch);
    reset_workspace_for_epoch(rt, host_run, epoch, c_priv_img, c_stage_img);
    acl_check(aclrtMemsetAsync(rt.output_y.data, rt.output_y.bytes, 0xcc, rt.output_y.bytes, rt.stream), "output guard");
    acl_check(aclrtSynchronizeStream(rt.stream), "prepare slot uploads");
    dev_run.epoch = epoch;
    return dev_run;
'''
# Revalidate actual final bindings against host channels before replacing
# comm_channels_ptr with its device address. Upload private input fixtures first.
body=body.replace('    dev_run.epoch = epoch;', '''    if(shared) {
        run.epoch=epoch;
        run.input_x=shared->input_x;run.input_x_sf=shared->input_x_sf;
        run.topk_idx=shared->topk_idx;run.topk_weights=shared->topk_weights;
        run.w4_l1=shared->w4_l1;run.wsf_l1=shared->wsf_l1;
        run.w4_l2=shared->w4_l2;run.wsf_l2=shared->wsf_l2;
        run.shared_w1=shared->shared_w1;run.shared_wsf1=shared->shared_wsf1;
        run.shared_w2=shared->shared_w2;run.shared_wsf2=shared->shared_wsf2;
        run.output_y=shared->output_y;run.rms_weight=shared->rms_weight;
        p::validate_run_config(run,true,p::kAllPoolsMask);
        d::validate_dispatch_config(run);
        c::validate(run);
        dev_run=run;
        dev_run.comm_channels_ptr=rt.comm_descs.address();
    }
    dev_run.epoch = epoch;''')
# Compute identical host layout before allocating the large test-only memory domain.
head=body[body.index('    const uint32_t world'):body.index('    // Cross-rank launch contract')]
layout=body[body.index('    p::RunConfig run{};'):body.index('    require(c::contains(rt.args->peerMemBytes')]
layout+='    return sym_total_bytes;\n'
bridge=r'''
#define main full5_upstream_unused_main
#include "upstream_host_adapter.cpp"
#undef main
#include <memory>
#include <exception>

namespace {
uint64_t cohort_stride(const Full5Options& o) {
__LAYOUT_HEAD__
__LAYOUT_BODY__
}
p::RunConfig prepare_slot(Runtime& rt, const Full5Options& o, uint32_t epoch,const p::RunConfig* shared) {
__PREPARE_BODY__
}
struct Full5Cohort {
    Runtime owner;
    TileXRCommPtr memory_domain = nullptr;
    TileXRUDMAMemHandle registration = 0;
    TileXR::CommArgs mapped_args{};
    std::vector<std::unique_ptr<Runtime>> cases;
    std::vector<p::RunConfig> runs;
    aclrtStream torch_stream = nullptr;
};
void launch_one(Full5Cohort& c, unsigned index) {
    p::RunConfig arg=c.runs.at(index);
    acl_check(aclrtLaunchKernelWithHostArgs(c.owner.full5_kernel,p::kMaxAICores,c.torch_stream,
        nullptr,&arg,sizeof(arg),nullptr,0),"continuous full5 launch");
}
void verify_one(Full5Cohort& c,unsigned index) {
    auto& run=c.runs.at(index);
    check_five_pool_completion(run.workspace_base,run.regions,run.epoch,
                              run.shape.num_ranks,run.shape.rank);
    auto& rt=*c.cases.at(index);
    std::vector<uint8_t> y(rt.output_y.bytes);
    acl_check(aclrtMemcpy(y.data(),y.size(),reinterpret_cast<void*>(run.output_y),
                         y.size(),ACL_MEMCPY_DEVICE_TO_HOST),"verify output");
    const auto metrics=verify_output_y(run,run.epoch,y,rt.opt.fp32,rt.opt.rms);
    for (auto rel:rt.gather(metrics.max_rel)) require(std::isfinite(rel),"nonfinite validation metric");
    if(run.shape.rank==0) std::printf("CONTINUOUS_VERIFY slot=%u epoch=%u checked=%llu max_rel=%.8f\n",
        index,run.epoch,static_cast<unsigned long long>(metrics.checked_elems),metrics.max_rel);
}
}
extern "C" void* full5_prepare(int argc,char** argv,void* stream) {
    try {
        auto c=std::make_unique<Full5Cohort>();
        auto o=parse_args(argc,argv);
        require(o.clock_align==0u && o.profile==0u && o.cold_l2==0u,"continuous capture excludes auxiliary kernels");
        c->torch_stream=reinterpret_cast<aclrtStream>(stream);
        const uint64_t stride=cohort_stride(o);
        constexpr uint64_t align=2ull<<20;
        const uint64_t required=TileXR::TILEXR_FLAG_BUFF_BYTES+32u*stride;
        const uint64_t registered_bytes=(required+align-1u)&~(align-1u);
        const uint64_t capacity=(registered_bytes+align)>>20;
        require(capacity<65536u,"test cohort exceeds 64 GiB registered capacity");
        c->owner.initialize(o);
        tilexr_check(TileXRCommInitRankMemoryDomainWithSize(o.domain+10u,static_cast<int>(capacity),
            static_cast<int>(o.world()),static_cast<int>(o.rank()),&c->memory_domain),"isolated memory-only domain");
        TileXR::CommArgs* mem=nullptr;
        tilexr_check(TileXRGetCommArgsHost(c->memory_domain,mem),"memory-only mapped args");
        require(mem && mem->peerMems[o.rank()],"missing test memory domain");
        // Memory-domain logical addresses carry a rank-dependent skew.
        // Each owner chooses the forward adjustment inside its allocation.
        // All of its IPC aliases must use that owner's adjustment.
        const uintptr_t raw=reinterpret_cast<uintptr_t>(mem->peerMems[o.rank()]);
        const uint64_t delta=(-raw)&(align-1u);
        const uint64_t aligned=raw+delta;
        const auto spans=c->owner.gather(std::array<uint64_t,4>{delta,aligned,registered_bytes,mem->peerMemBytes});
        for(const auto& span:spans) {
            require(span[0]<align && span[1]>=align && span[1]%align==0 &&
                    span[2]==registered_bytes && span[2]>=required && span[2]%align==0 &&
                    c::contains(span[3],span[0],span[2]) && span[1]<=UINT64_MAX-span[2],
                    "invalid owner alignment or registration capacity");
        }
        if(o.rank()==0u) {
            std::printf("FULL5_REG rank_count=%u reg_bytes=%llu alignment=%llu stride=%llu adjusted=%u\n",
                o.world(),static_cast<unsigned long long>(registered_bytes),static_cast<unsigned long long>(align),
                static_cast<unsigned long long>(stride),static_cast<unsigned>(std::count_if(spans.begin(),spans.end(),
                    [](const auto& span){return span[0]!=0;})));
            std::fflush(stdout);
        }
        tilexr_check(TileXRUDMARegister(c->owner.comm,mem->peerMems[o.rank()]+delta,registered_bytes,
                                       &c->registration),"register cohort memory");
        TileXR::CommArgs* network=nullptr;
        tilexr_check(TileXRGetCommArgsHost(c->owner.comm,network),"refresh network args");
        require(network && network->udmaInfoPtr && network->udmaRegistryPtr,"explicit memory registration was not published");
        c->mapped_args=*network;
        c->mapped_args.peerMemBytes=registered_bytes;
        const TileXR::TileXRUDMARegistry* registry=nullptr;
        tilexr_check(TileXRGetUDMARegistryHost(c->owner.comm,&registry),"check aligned registry");
        require(TileXR::UDMARegistryValid(registry,o.world()),"invalid aligned registry");
        for(uint32_t peer=0;peer<o.world();++peer) {
            const auto& entry=registry->regions[peer];
            require(reinterpret_cast<uintptr_t>(entry.base)==spans[peer][1] && entry.bytes==registered_bytes,
                    "owner registration does not match advertised aligned range");
            auto* alias=mem->peerMems[peer];
            c->mapped_args.peerMems[peer]=alias ? alias+spans[peer][0] : nullptr;
        }
        c->owner.args=&c->mapped_args;
        for(unsigned index=0;index<32u;index++) {
            auto rt=std::make_unique<Runtime>();
            rt->opt=o;rt->comm=c->owner.comm;rt->args=&c->mapped_args;
            rt->all_gather=c->owner.all_gather;rt->stream=c->torch_stream;
            rt->binary=c->owner.binary;rt->full5_kernel=c->owner.full5_kernel;
            kPayloadOffset=TileXR::TILEXR_FLAG_BUFF_BYTES+index*stride;
            auto run=prepare_slot(*rt,o,index==31u?2u:1u,(index>0u && index<30u)?&c->runs.front():nullptr);
            c->runs.push_back(run);c->cases.push_back(std::move(rt));
        }
        kPayloadOffset=TileXR::TILEXR_FLAG_BUFF_BYTES;
        c->owner.barrier(0x50100u);
        for(unsigned index=30;index<32;index++) {
            launch_one(*c,index);
            acl_check(aclrtSynchronizeStream(c->torch_stream),"functional warmup");
            verify_one(*c,index);c->owner.barrier(0x50200u+index);
        }
        return c.release();
    } catch(const std::exception& e) {std::fprintf(stderr,"full5_prepare: %s\n",e.what());return nullptr;}
}
extern "C" int full5_submit30(void* ptr) {
    try {auto& c=*static_cast<Full5Cohort*>(ptr);for(unsigned i=0;i<30u;i++)launch_one(c,i);return 0;}
    catch(const std::exception& e){std::fprintf(stderr,"full5_submit: %s\n",e.what());return 1;}
}
extern "C" int full5_validate(void* ptr) {
    try {
        auto& c=*static_cast<Full5Cohort*>(ptr);
        acl_check(aclrtSynchronizeStream(c.torch_stream),"post-window validation");
        for(unsigned i=0;i<30u;i++) {
            const auto& r=c.runs[i];
            check_five_pool_completion(r.workspace_base,r.regions,r.epoch,r.shape.num_ranks,r.shape.rank);
        }
        verify_one(c,29u);c.owner.barrier(0x50300u);return 0;
    }catch(const std::exception& e){std::fprintf(stderr,"full5_validate: %s\n",e.what());return 1;}
}
extern "C" int full5_close(void* ptr) {
    try {
        auto* c=static_cast<Full5Cohort*>(ptr);
        c->cases.clear();
        c->owner.close();
        tilexr_check(TileXRCommDestroy(c->memory_domain),"destroy own memory domain");
        c->memory_domain=nullptr;delete c;return 0;
    }catch(const std::exception& e){std::fprintf(stderr,"full5_close: %s\n",e.what());return 1;}
}
'''
bridge=bridge.replace('__LAYOUT_HEAD__',head).replace('__LAYOUT_BODY__',layout).replace('__PREPARE_BODY__',body)
assert not any(x in bridge for x in ['__LAYOUT','__PREPARE'])
(out/'continuous_bridge.cpp').write_text(bridge)
(out/'host-adapter-identity.json').write_text(json.dumps({'upstream_host_sha256':hashlib.sha256(source.read_bytes()).hexdigest(),'adapter_sha256':hashlib.sha256((out/'upstream_host_adapter.cpp').read_bytes()).hexdigest(),'bridge_sha256':hashlib.sha256(bridge.encode()).hexdigest(),'device_modules_modified':False,'udma_registration_mode':'external 2 MiB aligned registration, peer-specific IPC offsets, saturated device length and full 64-bit registry validation','workspace_mode':'32 preinitialized isolated inbox/signal workspaces; 2 functional + 30 continuous; shared read-only input/weights and shared output in continuous window','module_version':'repository default v2 3+3 K160, unchanged'},indent=2))
print(json.dumps({'status':'GENERATED','out':str(out)}))
