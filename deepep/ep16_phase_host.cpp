// Run one bounded diagnostic phase with the same runtime, queue profile, and launch ABI.
#include "tilexr_api.h"
#include "tilexr_udma_types.h"
#include "ubx/dispatch_profile.h"
#include "ubx/round_barrier.h"
#include "control.h"
#include <acl/acl.h>
#include <runtime/rt.h>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>
static void Check(int rc,const char* operation){if(rc)throw std::runtime_error(std::string(operation)+": "+std::to_string(rc));}
static void Require(bool ok,const char* message){if(!ok)throw std::runtime_error(message);}
int main(int argc,char** argv){try{
 Require(argc==8,"rank device comm_port control_port kernel phase tokens required");
 const unsigned rank=std::stoul(argv[1]),device=std::stoul(argv[2]),phase=std::stoul(argv[6]),tokens=std::stoul(argv[7]);
 Control control("127.0.0.1",argv[4]);unsigned sequence=0;
 auto gate=[&](const char* label){control.exchange("{\"run_id\":\""+std::string(argv[4])+"\",\"node\":"+std::to_string(rank)+",\"sequence\":"+std::to_string(sequence++)+",\"phase\":\""+label+"\"}");};
 setenv("TILEXR_COMM_ID",("127.0.0.1:"+std::string(argv[3])).c_str(),1);
 setenv("TILEXR_ENABLE_IPC","1",1);setenv("TILEXR_ENABLE_RDMA","0",1);setenv("TILEXR_ENABLE_UDMA","1",1);
 setenv("TILEXR_ENABLE_SDMA","0",1);setenv("TILEXR_ENABLE_CREDIT_IPC","0",1);setenv("TILEXR_UDMA_USE_PEER_MEM","0",1);
 setenv("TILEXR_UDMA_SHARED_QP_COUNT","36",1);
 std::string routes="topology";for(unsigned i=1;i<36;++i)routes+=",topology";setenv("TILEXR_UDMA_QP_ROUTE_SPEC",routes.c_str(),1);
 Check(aclInit(nullptr),"ACL init");Check(aclrtSetDevice(device),"set device");
 TileXRCommPtr comm=nullptr;Check(TileXRCommInitRankWithSharedQpDomain(2,4,rank,&comm),"comm init");
 TileXR::CommArgs* memory=nullptr;Check(TileXRGetCommArgsHost(comm,memory),"Host comm args");
 GM_ADDR devComm=nullptr;Check(TileXRGetCommArgsDev(comm,devComm),"device comm args");
 void *mr=nullptr,*records=nullptr,*arguments=nullptr;constexpr size_t mrBytes=2U*1024U*1024U;
 Check(aclrtMalloc(&mr,mrBytes,ACL_MEM_MALLOC_HUGE_FIRST),"allocate MR");
 Check(aclrtMalloc(&records,36U*128U,ACL_MEM_MALLOC_HUGE_FIRST),"allocate records");
 Check(aclrtMalloc(&arguments,sizeof(ubx::FirstHopExchangeArgs),ACL_MEM_MALLOC_HUGE_FIRST),"allocate args");
 TileXRUDMAMemHandle registration{};Check(TileXRUDMARegister(comm,reinterpret_cast<GM_ADDR>(mr),mrBytes,&registration),"register MR");
 ubx::FirstHopExchangeArgs args{};args.rank=rank;args.tokens=tokens;args.forwarders=36U;args.coresPerTarget=12U;
 args.udmaComm=reinterpret_cast<uint64_t>(devComm);args.timings=reinterpret_cast<uint64_t>(records);args.reserved[0]=phase;
 args.source=reinterpret_cast<uint64_t>(mr)+1024U*1024U;args.remoteOffset=rank*tokens*4096U;
 args.readyLocal=reinterpret_cast<uint64_t>(memory->peerMems[rank])+ubx::kBarrierSignalOffset;
 for(unsigned i=0;i<3;++i)args.readyTargets[i]=reinterpret_cast<uint64_t>(memory->peerMems[(rank+i+1U)%4U])+ubx::kBarrierSignalOffset+rank*32U;
 Check(aclrtMemset(reinterpret_cast<void*>(args.readyLocal),256U,0,256U),"clear IPC flags");
 Check(aclrtMemset(mr,mrBytes,0xa5,mrBytes),"clear target");
 Check(aclrtMemset(reinterpret_cast<void*>(args.source),tokens*4096U,rank+1U,tokens*4096U),"fill source");
 Check(aclrtMemset(records,36U*128U,0xff,36U*128U),"clear records");
 Check(aclrtMemcpy(arguments,sizeof(args),&args,sizeof(args),ACL_MEMCPY_HOST_TO_DEVICE),"upload args");
 std::ifstream file(argv[5],std::ios::binary|std::ios::ate);Require(bool(file),"missing ELF");
 std::vector<uint8_t> image(size_t(file.tellg()));file.seekg(0);file.read(reinterpret_cast<char*>(image.data()),image.size());Require(bool(file),"read ELF");
 rtDevBinary_t binary{};binary.magic=0x41415246U;binary.data=image.data();binary.length=image.size();
 void* module=nullptr;Check(rtDevBinaryRegister(&binary,&module),"register ELF");
 const char* entry=phase==4U?"ubx_ep16_entry_probe":"ubx_ep16_phase_probe";
 uint64_t signature=0;Check(rtFunctionRegister(module,&signature,entry,entry,0U),"register entry");
 aclrtStream stream=nullptr;Check(aclrtCreateStream(&stream),"create stream");gate("initialized");
 uint64_t address=reinterpret_cast<uint64_t>(arguments);rtArgsEx_t launch{};launch.args=&address;launch.argsSize=sizeof(address);rtTaskCfgInfo_t task{};
 int64_t ubBytes=0;Check(aclrtGetDeviceInfo(device,ACL_DEV_ATTR_UBUF_PER_VECTOR_CORE,&ubBytes),"query dynamic UB");
 Require(ubBytes>=16384&&ubBytes<=UINT32_MAX,"invalid dynamic UB capacity");task.localMemorySize=uint32_t(ubBytes);
 std::cout<<"LAUNCH_UB rank="<<rank<<" bytes="<<ubBytes<<std::endl;
 std::cout<<"PHASE_START rank="<<rank<<" phase="<<phase<<" tokens="<<tokens<<std::endl;
 Check(rtKernelLaunchWithFlagV2(&signature,36U,&launch,nullptr,static_cast<rtStream_t>(stream),0U,&task),"launch phase");
 Check(aclrtSynchronizeStreamWithTimeout(stream,15000),"finish phase");
 std::vector<uint8_t> output(36U*128U);Check(aclrtMemcpy(output.data(),output.size(),records,output.size(),ACL_MEMCPY_DEVICE_TO_HOST),"read records");
 for(unsigned core=0;core<36;++core){
  const auto* bytes=output.data()+core*128U;
  if(phase==5U||phase==6U){
   const auto* words=reinterpret_cast<const uint32_t*>(bytes);
   for(unsigned i=0;i<32U;++i){
    unsigned expected=phase==5U?i+1U:(i<16U?i*11U+3U:(i==16U?2U:(i==18U?0x1000U:(i==20U?0x4000U:0U))));
    if(words[i]!=expected){std::cerr<<"VF_VALUE rank="<<rank<<" core="<<core<<" word="<<i<<" actual="<<words[i]<<" expected="<<expected<<std::endl;}
    Require(words[i]==expected,"VF argument or constant mismatch");
   }
  }else if(phase==2U){
   const auto* first=reinterpret_cast<const TileXR::UDMASqeCtx*>(bytes);
   const auto* last=reinterpret_cast<const TileXR::UDMASqeCtx*>(bytes+64U);
   const auto* sge0=reinterpret_cast<const TileXR::UDMASgeCtx*>(bytes+sizeof(TileXR::UDMASqeCtx));
   const auto* sge1=reinterpret_cast<const TileXR::UDMASgeCtx*>(bytes+64U+sizeof(TileXR::UDMASqeCtx));
   Require(first->flag==0U&&last->flag==0x22U&&first->sqeBbIdx==0U&&last->sqeBbIdx==1U&&first->owner==1U&&last->owner==1U&&sge0->va==0x1000U&&sge1->va==0x2000U,"VF batch encoding mismatch");
  }else if(phase==3U){
   const auto* timing=reinterpret_cast<const ubx::FirstHopTiming*>(bytes);
   std::cout<<"CQ_STATUS rank="<<rank<<" core="<<core<<" status="<<timing->status<<" begin="<<timing->issueBegin<<" db="<<timing->doorbell<<" end="<<timing->drainEnd<<std::endl;
   Require(timing->status==0U,"URMA phase status");
  }else{
   const auto* words=reinterpret_cast<const uint64_t*>(bytes);Require(words[0]==core&&words[1]==phase&&words[2]==0x12345678U&&words[3]==36U,"barrier phase record mismatch");
  }
 }
 gate("completed");
 if(phase==3U){std::vector<uint8_t> actual(tokens*4096U);for(unsigned peer=0;peer<4;++peer)if(peer!=rank){
  Check(aclrtMemcpy(actual.data(),actual.size(),reinterpret_cast<uint8_t*>(mr)+peer*actual.size(),actual.size(),ACL_MEMCPY_DEVICE_TO_HOST),"read payload");
  for(auto value:actual)Require(value==peer+1U,"URMA payload mismatch");
 }}
 Check(rtDevBinaryUnRegister(module),"unregister ELF");Check(aclrtDestroyStream(stream),"destroy stream");
 Check(TileXRUDMAUnregister(comm,registration),"unregister MR");gate("unregistered");
 Check(aclrtFree(arguments),"free args");Check(aclrtFree(records),"free records");Check(aclrtFree(mr),"free MR");
 Check(TileXRCommDestroy(comm),"destroy comm");gate("closed");Check(aclrtResetDevice(device),"reset own context");Check(aclFinalize(),"ACL finalize");
 std::cout<<"PHASE_READY rank="<<rank<<" phase="<<phase<<" tokens="<<tokens<<std::endl;return 0;
 }catch(const std::exception& error){std::cerr<<error.what()<<std::endl;return 1;}}
