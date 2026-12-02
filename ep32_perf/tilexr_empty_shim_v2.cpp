#include <acl/acl.h>
#include <runtime/kernel.h>
#include <cstdint>
#include <fstream>
#include <vector>
static std::vector<char> bytes;
static void* binary=nullptr;
static char stub;
extern "C" int tilexr_empty_init(const char* path){
 std::ifstream f(path,std::ios::binary);if(!f)return -1;
 bytes.assign(std::istreambuf_iterator<char>(f),{});
 rtDevBinary_t bin{};bin.magic=0x41415246U;bin.version=0;bin.data=bytes.data();bin.length=bytes.size();
 int rc=rtDevBinaryRegister(&bin,&binary);
 return rc?rc:rtFunctionRegister(binary,&stub,"tilexr_ep_ubx_kernel","tilexr_ep_ubx_kernel",0U);
}
extern "C" int tilexr_empty_launch(void* stream,int rank){
 uint64_t args[41]{};args[12]=32;args[13]=3584;args[14]=8;args[15]=384;
 args[26]=16;args[28]=56;args[29]=16;args[30]=16;args[31]=16;
 rtArgsEx_t info{};info.args=args;info.argsSize=sizeof(args);rtTaskCfgInfo_t cfg{};
 return rtKernelLaunchWithFlagV2(&stub,56,&info,nullptr,static_cast<rtStream_t>(stream),0U,&cfg);
}
