#include "acl/acl.h"
#include "runtime/rt.h"
#include "ubx/ep16_hybrid.h"
#include <array>
#include <algorithm>
#include <fstream>
#include <iostream>
#include <iterator>
#include <string>
#include <vector>

namespace {
constexpr uint32_t stride=8U+1024U+256U, cores=30U;
using Tasks=std::array<std::vector<uint32_t>,cores>;
void Report(const char* name,int value) {
    if(value) throw std::runtime_error(std::string(name)+": "+std::to_string(value));
}
void Compare(uint32_t bs, uint32_t source, uint32_t percent,const std::vector<uint32_t>& routes,
    Tasks& expected,std::vector<uint32_t>& flags) {
    uint32_t eligible=0U;
    for(uint32_t token=0U;token<bs;++token) {
        std::vector<uint32_t> two;
        auto& direct=expected[token%12U];
        for(uint32_t k=0U;k<8U;++k) {
            const uint32_t slot=token*8U+k,expert=routes[slot],peer=expert/24U;
            if(expert>=384U) continue;
            if(((source^peer)&2U)!=0U && source/4U!=peer/4U) two.push_back(slot);
            else direct.push_back(slot);
        }
        if(two.empty()) continue;
        const bool rdma=(eligible+1U)*percent/100U!=eligible*percent/100U;
        ++eligible;
        flags[token]=rdma;
        if(rdma) {
            for(uint32_t slot:two) {
                uint32_t peer=routes[slot]/24U;
                for(uint32_t pair=0U;pair<6U;++pair)
                    if(ubx::Ep16RdmaPeer(source,pair)==peer) expected[24U+pair].push_back(slot);
            }
        } else {
            direct.push_back(two.front()|0x80000000U);
            auto& relay=expected[12U+token%12U];
            relay.insert(relay.end(),two.begin(),two.end());
        }
    }
    for(uint32_t core=0;core<12U;++core)
        std::sort(expected[core].begin(),expected[core].end(),[](uint32_t a,uint32_t b) {
            return (a&0x7fffffffU)<(b&0x7fffffffU);
        });
}
}
int main(int argc,char** argv) {
    if(argc!=4) return 2;
    try {
        const int device=std::stoi(argv[3]);
        Report("acl init",aclInit(nullptr));Report("device",aclrtSetDevice(device));
        aclrtStream stream=nullptr;
        Report("stream",aclrtCreateStream(&stream));
        std::ifstream file(argv[1],std::ios::binary);
        std::vector<char> image{std::istreambuf_iterator<char>(file),std::istreambuf_iterator<char>()};
        rtDevBinary_t binary{};binary.magic=0x41415246U;binary.data=image.data();binary.length=image.size();
        void* elf=nullptr;uint64_t signature=0U;
        Report("register binary",rtDevBinaryRegister(&binary,&elf));
        Report("register function",rtFunctionRegister(elf,&signature,"ubx_ep16_plan_probe","ubx_ep16_plan_probe",0U));
        void* input=nullptr;void* output=nullptr;
        std::vector<uint32_t> result(cores*stride);
        Report("input",aclrtMalloc(&input,8192U,ACL_MEM_MALLOC_HUGE_FIRST));
        Report("output",aclrtMalloc(&output,result.size()*4U,ACL_MEM_MALLOC_HUGE_FIRST));
        for(uint32_t bs:{32U,64U,128U,256U}) {
            std::ifstream routesFile(std::string(argv[2])+"/bs"+std::to_string(bs)+"/expert_ids.bin",std::ios::binary);
            for(uint32_t source=0U;source<16U;++source) {
                std::vector<uint32_t> routes(bs*8U);
                if(!routesFile.read(reinterpret_cast<char*>(routes.data()),routes.size()*4U))
                    throw std::runtime_error("read fixture");
                Report("upload",aclrtMemcpy(input,8192U,routes.data(),routes.size()*4U,ACL_MEMCPY_HOST_TO_DEVICE));
                for(uint32_t percent:{50U,23U,0U}) {
                    struct Args {void* input;void* output;uint32_t bs,source,percent,pad;} args{input,output,bs,source,percent,0U};
                    rtArgsEx_t launch{};launch.args=&args;launch.argsSize=sizeof(args);
                    rtTaskCfgInfo_t task{};
                    Report("launch",rtKernelLaunchWithFlagV2(&signature,cores,&launch,nullptr,
                        static_cast<rtStream_t>(stream),0U,&task));
                    Report("sync",aclrtSynchronizeStreamWithTimeout(stream,5000U));
                    Report("download",aclrtMemcpy(result.data(),result.size()*4U,output,result.size()*4U,ACL_MEMCPY_DEVICE_TO_HOST));
                    Tasks expected;
                    std::vector<uint32_t> flags(bs);
                    Compare(bs,source,percent,routes,expected,flags);
                    uint32_t counts=0U, lists=0U, bitsets=0U;
                    for(uint32_t core=0;core<cores;++core) {
                        const auto offset=result.begin()+core*stride;
                        if(*offset!=expected[core].size()) ++counts;
                        if(!std::equal(expected[core].begin(),expected[core].end(),offset+8U)) ++lists;
                        if(!std::equal(flags.begin(),flags.end(),offset+8U+1024U)) ++bitsets;
                    }
                    if(counts || lists || bitsets) {
                        uint32_t detail=0U;
                        for(uint32_t core=0U;core<cores && detail<5U;++core) {
                            auto pos=result.begin()+core*stride;
                            if(*pos==expected[core].size() && std::equal(expected[core].begin(),expected[core].end(),pos+8U)) continue;
                            std::cout<<"MISMATCH "<<bs<<' '<<source<<' '<<percent<<' '<<core<<' '<<*pos<<' '<<expected[core].size()<<' '
                                <<*(pos+8U)<<' '<<(expected[core].empty()?0U:expected[core][0])<<std::endl;
                            ++detail;
                        }
                        std::cout<<"SUMMARY "<<bs<<' '<<source<<' '<<percent<<' '<<counts<<' '<<lists<<' '<<bitsets<<std::endl;
                        return 3;
                    }
                }
            }
            std::cout<<"VERIFIED "<<bs<<' '<<16*3*cores<<std::endl;
        }
        Report("free input",aclrtFree(input));Report("free output",aclrtFree(output));
        Report("destroy stream",aclrtDestroyStream(stream));Report("unregister",rtDevBinaryUnRegister(elf));
        Report("reset device",aclrtResetDevice(device));Report("finalize",aclFinalize());
        return 0;
    } catch(const std::exception& error) {
        std::cerr<<error.what()<<'\n';
        return 1;
    }
}
