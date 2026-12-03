// Exercise the same 36-QP profile and MR imports, with Host gates and no kernel or payload transfer.
#include "tilexr_api.h"
#include "control.h"
#include <acl/acl.h>
#include <cstdlib>
#include <iostream>
#include <stdexcept>
#include <string>
static void Check(int ret,const char* operation){if(ret)throw std::runtime_error(std::string(operation)+": "+std::to_string(ret));}
int main(int argc,char** argv){try{
 if(argc!=6)throw std::runtime_error("rank device comm_port route control_port required");
 const int rank=std::stoi(argv[1]),device=std::stoi(argv[2]);
 Control control("127.0.0.1",argv[5]);unsigned sequence=0;
 auto gate=[&](const char* phase){control.exchange("{\"run_id\":\""+std::string(argv[5])+"\",\"node\":"+
  std::to_string(rank)+",\"sequence\":"+std::to_string(sequence++)+",\"phase\":\""+phase+"\"}");};
 setenv("TILEXR_COMM_ID",("127.0.0.1:"+std::string(argv[3])).c_str(),1);
 setenv("TILEXR_ENABLE_IPC","1",1);setenv("TILEXR_ENABLE_RDMA","0",1);setenv("TILEXR_ENABLE_UDMA","1",1);
 setenv("TILEXR_ENABLE_SDMA","0",1);setenv("TILEXR_ENABLE_CREDIT_IPC","0",1);setenv("TILEXR_UDMA_USE_PEER_MEM","0",1);
 setenv("TILEXR_UDMA_SHARED_QP_COUNT","36",1);
 std::string routes=argv[4];for(unsigned q=1;q<36;++q)routes+=","+std::string(argv[4]);
 setenv("TILEXR_UDMA_QP_ROUTE_SPEC",routes.c_str(),1);
 Check(aclInit(nullptr),"ACL init");Check(aclrtSetDevice(device),"set device");
 TileXRCommPtr comm=nullptr;Check(TileXRCommInitRankWithSharedQpDomain(2,4,rank,&comm),"comm init");
 uint32_t qps=0;Check(TileXRUDMAGetQpCount(comm,&qps),"QP count");if(qps!=36)throw std::runtime_error("QP count differs from 36");
 void* memory=nullptr;constexpr size_t bytes=2U*1024U*1024U;Check(aclrtMalloc(&memory,bytes,ACL_MEM_MALLOC_HUGE_FIRST),"allocate MR");
 TileXRUDMAMemHandle handle{};Check(TileXRUDMARegister(comm,reinterpret_cast<GM_ADDR>(memory),bytes,&handle),"register MR");
 gate("registered");Check(TileXRUDMAUnregister(comm,handle),"unregister MR");gate("unregistered");
 Check(aclrtFree(memory),"free MR");Check(TileXRCommDestroy(comm),"destroy comm");gate("closed");
 Check(aclrtResetDevice(device),"reset context");Check(aclFinalize(),"ACL finalize");
 std::cout<<"INIT_READY rank="<<rank<<" device="<<device<<" shared_qps="<<qps<<" no_kernel=1 no_payload=1\n";return 0;
 }catch(const std::exception& error){std::cerr<<error.what()<<'\n';return 1;}}
