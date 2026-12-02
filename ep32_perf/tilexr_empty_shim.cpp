#include <acl/acl.h>
#include <cstdint>
static aclrtBinHandle binary=nullptr;
static aclrtFuncHandle kernel=nullptr;
extern "C" int tilexr_empty_init(const char* path){
 int rc=aclrtBinaryLoadFromFile(path,nullptr,&binary);
 return rc?rc:aclrtBinaryGetFunction(binary,"tilexr_ep_ubx_kernel",&kernel);
}
extern "C" int tilexr_empty_launch(void* stream,int rank){
 uint64_t args[41]{};
 args[12]=32;args[13]=3584;args[14]=8;args[15]=384;
 args[26]=16;args[28]=56;args[29]=16;args[30]=16;args[31]=16;
 return aclrtLaunchKernel(kernel,56,args,sizeof(args),stream);
}
