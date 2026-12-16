/*
 * Copyright (c) 2026 TileXR Project.
 * 在同一进程、设备和stream中重复创建communicator、变化输入传输、销毁，检查通道和所有权复用。
 */
#include <mpi.h>
#include <acl/acl.h>
#include <tilexr/collectives.h>
#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <vector>
#include <unistd.h>
int rankId;
void check(int result,const char*operation) {
 if(result) {std::cerr<<"FAIL rank="<<rankId<<" op="<<operation<<" code="<<result<<std::endl;MPI_Abort(MPI_COMM_WORLD,2);std::abort();}
}
#define OK(x) check((x),#x)
uint32_t pattern(int iteration,int source,int destination,size_t index) {
 uint32_t x=uint32_t(index)^(uint32_t(iteration+1)*0x9e3779b9U);
 x^=uint32_t(source+1)*0x85ebca6bU;x^=uint32_t(destination+1)*0xc2b2ae35U;
 x^=x>>16;x*=0x7feb352dU;x^=x>>15;x*=0x846ca68bU;return x^(x>>16);
}
int main(int argc,char**argv) {
 MPI_Init(&argc,&argv);int size;MPI_Comm_rank(MPI_COMM_WORLD,&rankId);MPI_Comm_size(MPI_COMM_WORLD,&size);
 if(size!=32) MPI_Abort(MPI_COMM_WORLD,2);
 int cycles=argc>1?std::atoi(argv[1]):20;size_t bytes=argc>2?std::stoull(argv[2]):1048576;
 if(cycles<1 || bytes%(32*4)) MPI_Abort(MPI_COMM_WORLD,2);
 MPI_Comm local;MPI_Comm_split_type(MPI_COMM_WORLD,MPI_COMM_TYPE_SHARED,0,MPI_INFO_NULL,&local);int device;MPI_Comm_rank(local,&device);
 OK(aclInit(nullptr));OK(aclrtSetDevice(device));aclrtStream stream;OK(aclrtCreateStream(&stream));MPI_Barrier(MPI_COMM_WORLD);
 void*send=nullptr;void*recv=nullptr;OK(aclrtMalloc(&send,bytes,ACL_MEM_MALLOC_HUGE_FIRST));OK(aclrtMalloc(&recv,bytes,ACL_MEM_MALLOC_HUGE_FIRST));
 std::vector<uint32_t> input(bytes/4),output(bytes/4);size_t count=bytes/32/4;
 std::cout<<"LIFECYCLE_PID rank="<<rankId<<" pid="<<getpid()<<std::endl;
 std::vector<double> initUs,destroyUs;
 for(int cycle=0;cycle<cycles;++cycle) {
  MPI_Barrier(MPI_COMM_WORLD);TileXRCommPtr comm=nullptr;auto begin=std::chrono::steady_clock::now();
  OK(TileXRCommInitRankWithSharedQpDomain(61,size,rankId,&comm));
  initUs.push_back(std::chrono::duration<double,std::micro>(std::chrono::steady_clock::now()-begin).count());
  for(int d=0;d<32;++d)for(size_t i=0;i<count;++i)input[d*count+i]=pattern(cycle,rankId,d,i);
  OK(aclrtMemcpy(send,bytes,input.data(),bytes,ACL_MEMCPY_HOST_TO_DEVICE));OK(aclrtMemset(recv,bytes,0xa5,bytes));
  int64_t skip=0;OK(TileXRCommNextMagic(comm,&skip));
  OK(TileXRAllToAll(send,recv,count,TileXR::TILEXR_DATA_TYPE_INT32,comm,stream));OK(aclrtSynchronizeStream(stream));
  OK(aclrtMemcpy(output.data(),bytes,recv,bytes,ACL_MEMCPY_DEVICE_TO_HOST));
  uint64_t errors=0;
  for(int s=0;s<32;++s)for(size_t i=0;i<count;++i)if(output[s*count+i]!=pattern(cycle,s,rankId,i))++errors;
  if(errors) {std::cerr<<"MISMATCH rank="<<rankId<<" cycle="<<cycle<<" errors="<<errors<<std::endl;MPI_Abort(MPI_COMM_WORLD,3);}
  begin=std::chrono::steady_clock::now();OK(TileXRCommDestroy(comm));
  destroyUs.push_back(std::chrono::duration<double,std::micro>(std::chrono::steady_clock::now()-begin).count());
  std::cout<<"LIFECYCLE rank="<<rankId<<" cycle="<<cycle<<" bytes="<<bytes<<" errors=0 init_us="<<initUs.back()<<" destroy_us="<<destroyUs.back()<<std::endl;
 }
 OK(aclrtFree(send));OK(aclrtFree(recv));OK(aclrtDestroyStream(stream));OK(aclrtResetDevice(device));OK(aclFinalize());
 std::cout<<"PASS rank="<<rankId<<" mode=lifecycle cycles="<<cycles<<std::endl;MPI_Comm_free(&local);MPI_Finalize();
}
