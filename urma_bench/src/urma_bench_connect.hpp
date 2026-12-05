#pragma once

#include <cstdint>
#include <memory>
#include <string>
#include <vector>

#include <acl/acl.h>
#include <hccl/hccl.h>
#include <hccl/hccl_comm.h>
#include <hccl/hccl_rank_graph.h>
#include <hccl/hccl_res.h>
#include <hcomm/hcomm_channel.h>
#include <hcomm/hcomm_res.h>

#include "plane_plan.hpp"
#include "root_info.hpp"

namespace deep_gemm::urma_bench {

struct ManagedEndpoint {
    std::string label;
    std::string mem_tag;
    CommEndpointDesc local_desc{};
    uint32_t eid_index = UINT32_MAX;
    uint32_t port_count = 0;
    uint16_t listen_port = 0;
    EndpointHandle endpoint = nullptr;
    HcommMemHandle memory = nullptr;
    std::vector<std::string> channel_names;
    std::vector<ChannelHandle> channels;
};

struct ConnectSummary {
    uint32_t rank_idx = 0;
    uint32_t num_ranks = 0;
    uint32_t device_id = 0;
    uint32_t local_id = 0;
    uint32_t cores = 0;
    uint32_t six_port_groups = 0;
    uint32_t six_port_owners = 0;
    uint32_t six_port_channels = 0;
    uint32_t two_port_groups = 0;
    uint32_t two_port_owners = 0;
    uint32_t two_port_channels = 0;
    uint32_t fullmesh_endpoints = 0;
    uint32_t fullmesh_channels = 0;
    uint32_t dtype = 0;
    uint32_t hidden = 0;
    uint32_t row_bytes = 0;
    uint32_t slots = 1;
    uint64_t arena_bytes = 0;
    uint32_t device_topology_bytes = 0;
    uint32_t six_port_layer = UINT32_MAX;
    uint32_t two_port_layer = UINT32_MAX;
    uint32_t fullmesh_layer = UINT32_MAX;
    std::string six_port_eid;
    std::string two_port_eid;
    std::vector<std::string> fullmesh_eids;
};

class MultiPlaneUrmaConnection {
public:
    MultiPlaneUrmaConnection() = default;
    ~MultiPlaneUrmaConnection();

    MultiPlaneUrmaConnection(const MultiPlaneUrmaConnection&) = delete;
    MultiPlaneUrmaConnection& operator=(const MultiPlaneUrmaConnection&) = delete;

    // Establishes 6-port CLOS (n*16), optional 2-port CLOS (0 or 16), and optional
    // intra-node FullMesh (7*1-port) Hcomm endpoints, registers the write-only payload
    // arena on every active EID endpoint, connects all symmetric channels, and uploads
    // DeviceTopologyHeader + ChannelHandle tables to HBM.
    void connect(HcclComm comm, aclrtStream stream, const ConnectConfig& cfg);
    void close() noexcept;

    void* arena_ptr() const { return arena_ptr_; }
    const ArenaLayout& arena_layout() const { return arena_layout_; }
    void* device_topology() const { return device_topology_; }
    uint32_t device_topology_bytes() const { return summary_.device_topology_bytes; }
    const ConnectSummary& summary() const { return summary_; }
    const std::vector<uint8_t>& host_topology_blob() const { return host_topology_blob_; }

private:
    ArenaLayout arena_layout_{};
    ConnectSummary summary_{};
    void* arena_ptr_ = nullptr;
    void* device_topology_ = nullptr;
    std::vector<uint8_t> host_topology_blob_;
    std::vector<ManagedEndpoint> endpoints_;
};

// Inspect all layers in HcclRankGraph and classify UBC_CTP/UB_MEM links using RootInfo.
std::string inspect_hccl_urma_links_json(HcclComm comm, uint32_t rank_idx, uint32_t num_ranks,
                                         const std::string& root_info_path = {});

std::string format_connect_summary_json(const ConnectSummary& summary);

} // namespace deep_gemm::urma_bench

extern "C" {

struct UrmaBenchConnectCArgs {
    const char* group_name;
    const char* root_info_path;
    const char* topo_file_path;
    const char* buffer_tag;
    const uint32_t* rank_hosts; // nullable -> single-node CLOS bringup
    uint32_t rank_hosts_len;
    uint32_t rank_idx;
    uint32_t num_ranks;
    uint32_t cores;
    uint32_t six_port_groups;
    uint32_t two_port_groups;
    uint32_t enable_fullmesh;
    uint32_t dtype; // 0 = bf16, 1 = fp8_scale
    uint32_t hidden;
    uint32_t bs;
    uint32_t experts_per_rank;
    uint32_t connect_timeout_sec;
    uint64_t stream;
};

// Returns 0 on success, non-zero on failure; writes JSON result or error into json_buf.
int ds_urma_bench_inspect_links(const char* group_name, uint32_t rank_idx, uint32_t num_ranks,
                                const char* root_info_path, char* json_buf, uint32_t json_buf_len);

int ds_urma_bench_connect_probe(const UrmaBenchConnectCArgs* args, char* json_buf, uint32_t json_buf_len);

} // extern "C"
