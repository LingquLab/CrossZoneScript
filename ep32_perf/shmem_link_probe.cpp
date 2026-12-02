#include <acl/acl.h>
#include "host/init/shmem_host_init.h"
#include "host/shmem_host_def.h"
#include "host_device/shmem_common_types.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>
int main(int argc, char** argv) {
    if (argc != 3) return 2;
    int rank = std::atoi(argv[1]), device = std::atoi(argv[2]);
    int rc = aclInit(nullptr);
    if (!rc) rc = aclrtSetDevice(device);
    if (rc) { std::printf("SHMEM_PROBE stage=acl rank=%d status=%d\n", rank, rc); return 1; }
    aclshmemx_uniqueid_t uid{};
    aclshmemx_init_attr_t attr{};
    attr.my_pe=rank; attr.n_pes=2; attr.local_mem_size=64ULL*1024*1024;
    std::strcpy(attr.ip_port,"tcp://90.90.93.188:19131");
    attr.comm_args=&uid;
    attr.option_attr.data_op_engine_type=static_cast<data_op_engine_type_t>(ACLSHMEM_DATA_OP_MTE|ACLSHMEM_DATA_OP_ROCE);
    attr.option_attr.shm_init_timeout=120; attr.option_attr.shm_create_timeout=120;
    attr.option_attr.control_operation_timeout=120;
    rc=aclshmemx_set_qp_num(ACLSHMEM_DATA_OP_ROCE,56);
    if (!rc) rc=aclshmemx_init_attr(ACLSHMEMX_INIT_WITH_DEFAULT,&attr);
    std::printf("SHMEM_PROBE stage=init rank=%d device=%d status=%d\n",rank,device,rc); std::fflush(stdout);
    if (rc) return 1;
    rc=aclshmem_finalize();
    std::printf("SHMEM_PROBE stage=finalize rank=%d status=%d\n",rank,rc);
    if (rc) return 1;
    std::printf("MATCHED_SAMPLE {\"rank\":%d,\"device\":%d,\"correct\":true,\"completed\":2,\"test\":\"shmem_init_finalize\"}\n",rank,device);
    return 0;
}
