#include <acl/acl.h>
#include "tilexr_api.h"
#include <cerrno>
#include <cstdlib>
#include <dlfcn.h>
#include <iostream>
#include <stdexcept>
#include <string>

namespace {
constexpr uint64_t MiB=1024U*1024U;
using Reg=int (*)(uint32_t,uint64_t,uint64_t);
using Unreg=int (*)(uint32_t,uint64_t);
void Check(int rc,const char* operation) {
    if(rc) throw std::runtime_error(std::string(operation)+": "+std::to_string(rc));
}
void Record(const char* name,int status) {
    std::cout<<"PROBE "<<name<<' '<<status<<std::endl;
}
void Register(TileXRCommPtr comm,Reg reg,Unreg unreg,int device,const char* name,void* base,uint64_t bytes) {
    errno=0;
    const int hal=reg(device,reinterpret_cast<uint64_t>(base),bytes);
    Record((std::string(name)+"_hal").c_str(),hal);
    if(hal==0) Check(unreg(device,reinterpret_cast<uint64_t>(base)),"unregister HAL probe");
    TileXRRDMAMemHandle handle=0;
    const int status=TileXRRDMARegister(comm,base,bytes,&handle);
    Record(name,status);
    if(!status) Check(TileXRRDMAUnregister(comm,handle),"unregister MR probe");
}
}

int main(int argc,char** argv) {
    if(argc!=4) return 2;
    try {
        const int rank=std::stoi(argv[1]),device=rank==0?0:6,port=std::stoi(argv[2]);
        const std::string nic="hrn5_"+std::to_string(device/2);
        Check(aclInit(nullptr),"acl init");
        Check(aclrtSetDevice(device),"set device");
        setenv("TILEXR_ENABLE_IPC","1",1);
        setenv("TILEXR_ENABLE_RDMA","0",1);
        setenv("TILEXR_ENABLE_UDMA","0",1);
        setenv("TILEXR_ENABLE_SDMA","0",1);
        setenv("TILEXR_ENABLE_CREDIT_IPC","0",1);
        setenv("TILEXR_COMM_ID",("127.0.0.1:"+std::to_string(port)).c_str(),1);
        TileXRCommPtr ipc=nullptr;
        Check(TileXRCommInitRankMemoryDomainWithSize(2,49,2,rank,&ipc),"IPC memory");
        TileXR::CommArgs* memory=nullptr;
        Check(TileXRGetCommArgsHost(ipc,memory),"IPC peer memory");
        const auto ipcBase=memory->peerMems[rank]-rank*1024U;
        const uint64_t ipcBytes=memory->peerMemBytes+MiB;
        void* hal=dlopen("libascend_hal.so",RTLD_NOW|RTLD_LOCAL);
        if(!hal) throw std::runtime_error("open HAL");
        const auto reg=reinterpret_cast<Reg>(dlsym(hal,"halMemRegUbSegment"));
        const auto unreg=reinterpret_cast<Unreg>(dlsym(hal,"halMemUnRegUbSegment"));
        if(!reg || !unreg) throw std::runtime_error("load HAL registration");
        setenv("TILEXR_ENABLE_IPC","0",1);
        setenv("TILEXR_ENABLE_RDMA","1",1);
        setenv("TILEXR_RDMA_MODE","aiv",1);
        setenv("TILEXR_RDMA_DMA_MODE",argv[3],1);
        setenv("TILEXR_RDMA_DB_MODE","hard",1);
        setenv("TILEXR_RDMA_DEVICE",nic.c_str(),1);
        setenv("TILEXR_COMM_ID",("127.0.0.1:"+std::to_string(port+10)).c_str(),1);
        TileXRCommPtr rdma=nullptr;
        Check(TileXRCommInitRankWithDomain(5,2,rank,&rdma),"RDMA pair");
        Check(TileXRRDMAConfigureQps(rdma,2),"RDMA QPs");
        void* ordinary=nullptr;
        Check(aclrtMalloc(&ordinary,2U*MiB,ACL_MEM_MALLOC_HUGE_ONLY),"allocate 2MiB");
        Register(rdma,reg,unreg,device,"ordinary_2m",ordinary,2U*MiB);
        Check(aclrtFree(ordinary),"free 2MiB");
        Check(aclrtMalloc(&ordinary,ipcBytes,ACL_MEM_MALLOC_HUGE_FIRST),"allocate equal sized");
        Register(rdma,reg,unreg,device,"ordinary_equal",ordinary,ipcBytes);
        Check(aclrtFree(ordinary),"free equal sized");
        Register(rdma,reg,unreg,device,"ipc_owner",ipcBase,ipcBytes);
        Check(TileXRCommDestroy(rdma),"destroy RDMA pair");
        Check(TileXRCommDestroy(ipc),"destroy IPC memory");
        Check(aclrtResetDevice(device),"reset device context");
        Check(aclFinalize(),"finalize ACL");
        return 0;
    } catch(const std::exception& error) {
        std::cerr<<error.what()<<'\n';
        return 1;
    }
}
