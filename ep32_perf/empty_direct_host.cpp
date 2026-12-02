#include <acl/acl.h>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <thread>
#include <stdexcept>
static void check(int rc){if(rc)throw std::runtime_error("ACL status="+std::to_string(rc));}
static long now(){return std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::steady_clock::now().time_since_epoch()).count();}
struct Args{void* ptr[17]{};int rank=0,tokens=32,local=16,backend=0,blocks=56;long bytes=0,ffts=0;};
static_assert(sizeof(Args)==176);
int main(int argc,char** argv){try{
 if(argc!=4)return 2;int rank=std::atoi(argv[1]);long first=std::atol(argv[3]);
 check(aclInit(nullptr));check(aclrtSetDevice(rank));aclrtStream stream;check(aclrtCreateStream(&stream));
 aclrtBinHandle bin;check(aclrtBinaryLoadFromFile(argv[2],nullptr,&bin));aclrtFuncHandle empty,read,wait;
 check(aclrtBinaryGetFunction(bin,"dispatch_empty",&empty));check(aclrtBinaryGetFunction(bin,"read_clock",&read));check(aclrtBinaryGetFunction(bin,"wait_clock",&wait));
 void* device;check(aclrtMalloc(&device,8,ACL_MEM_MALLOC_HUGE_FIRST));
 auto sample=[&](){long a=now();check(aclrtLaunchKernel(read,1,&device,8,stream));check(aclrtSynchronizeStream(stream));unsigned long value;check(aclrtMemcpy(&value,8,device,8,ACL_MEMCPY_DEVICE_TO_HOST));long b=now();return std::pair<long,unsigned long>((a+b)/2,value);};
 for(int i=0;i<5;i++)sample();auto a=sample();std::this_thread::sleep_for(std::chrono::milliseconds(50));auto b=sample();double rate=double(b.second-a.second)/double(b.first-a.first);if(rate<=0)throw std::runtime_error("invalid clock rate");
 Args args;args.rank=rank;for(int i=0;i<10;i++)check(aclrtLaunchKernel(empty,56,&args,sizeof(args),stream));check(aclrtSynchronizeStream(stream));
 aclrtEvent starts[100],ends[100];for(int i=0;i<100;i++){check(aclrtCreateEvent(&starts[i]));check(aclrtCreateEvent(&ends[i]));}
 if(now()>first-1000000000L)throw std::runtime_error("alignment target missed before enqueue");
 for(int i=0;i<100;i++){unsigned long deadline=b.second+static_cast<unsigned long>((first+i*10000000L-b.first)*rate);check(aclrtLaunchKernel(wait,56,&deadline,8,stream));check(aclrtRecordEvent(starts[i],stream));check(aclrtLaunchKernel(empty,56,&args,sizeof(args),stream));check(aclrtRecordEvent(ends[i],stream));}
 check(aclrtSynchronizeStream(stream));std::printf("EMPTY_DIRECT {\"rank\":%d,\"clock_rate\":%.9f,\"event_us\":[",rank,rate);
 for(int i=50;i<100;i++){float ms;check(aclrtEventElapsedTime(&ms,starts[i],ends[i]));std::printf("%s%.6f",i==50?"":",",ms*1000.0f);}std::puts("]}");
 for(int i=0;i<100;i++){check(aclrtDestroyEvent(starts[i]));check(aclrtDestroyEvent(ends[i]));}check(aclrtFree(device));check(aclrtDestroyStream(stream));check(aclFinalize());return 0;
 }catch(const std::exception& e){std::fprintf(stderr,"EMPTY_DIRECT_FAIL %s\n",e.what());return 1;}}
