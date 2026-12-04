// 最小接口诊断：不注册内存、不建通道、不启动计算内核。
#include <acl/acl.h>
#include <hcomm/hcomm_res.h>
#include <cstdio>
#include <vector>

int main() {
    auto acl = aclInit(nullptr);
    if (acl != ACL_SUCCESS) {
        std::printf("{\"stage\":\"aclInit\",\"acl_error\":%d}\n", int(acl));
        return 1;
    }
    acl = aclrtSetDevice(0);
    if (acl != ACL_SUCCESS) {
        std::printf("{\"stage\":\"setDevice\",\"acl_error\":%d}\n", int(acl));
        aclFinalize();
        return 1;
    }
    uint32_t count = 0;
    auto result = HcommEndpointGetDescNum(0, &count);
    if (result != 0 || count == 0 || count > 256) {
        std::printf("{\"stage\":\"getDescNum\",\"hcomm_error\":%d,\"count\":%u}\n", int(result), count);
        aclFinalize();
        return 1;
    }
    std::vector<EndpointDesc> descs(count);
    result = HcommEndpointGetDescs(0, &count, descs.data());
    if (result != 0) {
        std::printf("{\"stage\":\"getDescs\",\"hcomm_error\":%d}\n", int(result));
        aclFinalize();
        return 1;
    }
    for (uint32_t i = 0; i < count; ++i) {
        if (descs[i].protocol != COMM_PROTOCOL_UBC_CTP) continue;
        auto desc = descs[i];
        desc.protocol = COMM_PROTOCOL_UB_MEM;
        EndpointHandle endpoint = nullptr;
        auto create = HcommEndpointCreate(&desc, &endpoint);
        if (create != 0) {
            std::printf("{\"stage\":\"createUbMem\",\"hcomm_error\":%d}\n", int(create));
            aclFinalize();
            return 1;
        }
        uint32_t port = 0;
        auto query = HcommEndpointGetListenPort(endpoint, &port);
        auto destroy = HcommEndpointDestroy(endpoint);
        auto finalize = aclFinalize();
        std::printf("{\"stage\":\"completed\",\"create_result\":%d,\"query_result\":%d,\"port\":%u,\"destroy_result\":%d,\"finalize_result\":%d}\n",
                    int(create), int(query), port, int(destroy), int(finalize));
        return destroy == 0 && finalize == ACL_SUCCESS ? 0 : 1;
    }
    std::printf("{\"stage\":\"noUbCtpDescriptor\"}\n");
    aclFinalize();
    return 1;
}
