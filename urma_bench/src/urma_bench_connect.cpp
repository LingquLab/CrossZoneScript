#include "urma_bench_connect.hpp"

#include <algorithm>
#include <chrono>
#include <cstdio>
#include <cstring>
#include <exception>
#include <iomanip>
#include <set>
#include <sstream>
#include <stdexcept>
#include <thread>
#include <utility>

namespace deep_gemm::urma_bench {
namespace {

static_assert(sizeof(ChannelHandle) == sizeof(uint64_t), "ChannelHandle must be 64-bit");

struct ScopedAclMem {
    void* ptr = nullptr;
    ScopedAclMem() = default;
    ~ScopedAclMem() { reset(); }
    ScopedAclMem(const ScopedAclMem&) = delete;
    ScopedAclMem& operator=(const ScopedAclMem&) = delete;

    void alloc(size_t bytes, aclrtMemMallocPolicy policy) {
        reset();
        const auto rc = aclrtMalloc(&ptr, bytes, policy);
        if (rc != ACL_SUCCESS || ptr == nullptr) {
            ptr = nullptr;
            throw std::runtime_error("aclrtMalloc failed: code=" + std::to_string(static_cast<int>(rc)) +
                                     " bytes=" + std::to_string(bytes));
        }
    }

    void* release() noexcept {
        void* out = ptr;
        ptr = nullptr;
        return out;
    }

    void reset() noexcept {
        if (ptr != nullptr) {
            aclrtFree(ptr);
            ptr = nullptr;
        }
    }
};

void check_acl(aclError rc, const char* expr) {
    if (rc != ACL_SUCCESS)
        throw std::runtime_error(std::string(expr) + " failed: code=" + std::to_string(static_cast<int>(rc)));
}

void check_hccl(HcclResult rc, const char* expr) {
    if (rc != HCCL_SUCCESS)
        throw std::runtime_error(std::string(expr) + " failed: code=" + std::to_string(static_cast<int>(rc)));
}

template <typename Status>
void check_hcomm(Status rc, const char* expr) {
    if (static_cast<int>(rc) != 0)
        throw std::runtime_error(std::string(expr) + " failed: code=" + std::to_string(static_cast<int>(rc)));
}

bool same_endpoint_desc(const CommEndpointDesc& a, const CommEndpointDesc& b) {
    return a.protocol == b.protocol &&
           a.commAddr.type == b.commAddr.type &&
           std::memcmp(a.commAddr.raws, b.commAddr.raws, sizeof(a.commAddr.raws)) == 0 &&
           a.loc.locType == b.loc.locType &&
           std::memcmp(a.loc.raws, b.loc.raws, sizeof(a.loc.raws)) == 0;
}

template <typename T>
std::vector<T> hccl_allgather_vec(HcclComm comm, aclrtStream stream, uint32_t num_ranks,
                                  const std::vector<T>& local_values, HcclDataType dtype) {
    const size_t send_count = local_values.size();
    const size_t send_bytes = send_count * sizeof(T);
    const size_t recv_bytes = send_bytes * num_ranks;
    ScopedAclMem dev_buf;
    dev_buf.alloc(recv_bytes + send_bytes, ACL_MEM_MALLOC_NORMAL_ONLY);
    auto* recv_ptr = static_cast<uint8_t*>(dev_buf.ptr);
    auto* send_ptr = recv_ptr + recv_bytes;
    check_acl(aclrtMemcpy(send_ptr, send_bytes, local_values.data(), send_bytes, ACL_MEMCPY_HOST_TO_DEVICE),
              "aclrtMemcpy(allgather send)");
    check_hccl(HcclAllGather(send_ptr, recv_ptr, static_cast<uint64_t>(send_count), dtype, comm, stream),
               "HcclAllGather");
    check_acl(aclrtSynchronizeStream(stream), "aclrtSynchronizeStream(allgather)");
    std::vector<T> all_values(send_count * num_ranks);
    check_acl(aclrtMemcpy(all_values.data(), recv_bytes, recv_ptr, recv_bytes, ACL_MEMCPY_DEVICE_TO_HOST),
              "aclrtMemcpy(allgather recv)");
    return all_values;
}

struct DiscoveredLink {
    uint32_t layer_pos = 0;
    uint32_t layer_id = 0;
    uint32_t eid_index = UINT32_MAX;
    uint32_t port_count = 0;
    EidMatchKind match_kind = EidMatchKind::kNone;
    CommLink link{};
};

std::string json_escape(const std::string& input) {
    std::string out;
    out.reserve(input.size() + 8);
    for (char ch : input) {
        switch (ch) {
            case '"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default: out.push_back(ch); break;
        }
    }
    return out;
}

std::string endpoint_eid_display(const RootInfo& root_info, uint32_t local_id,
                                 uint32_t eid_index, const CommEndpointDesc& desc) {
    const auto local_it = root_info.eid_by_local_id.find(local_id);
    if (local_it != root_info.eid_by_local_id.end()) {
        const auto eid_it = local_it->second.find(eid_index);
        if (eid_it != local_it->second.end())
            return format_eid_hex(eid_it->second);
    }
    const auto* raw_ptr = reinterpret_cast<const uint8_t*>(desc.commAddr.raws);
    const size_t n = std::min<size_t>(16, sizeof(desc.commAddr.raws));
    return format_bytes_hex(raw_ptr, n);
}

void write_json_buffer(const std::string& text, char* buf, uint32_t buf_len) {
    if (buf == nullptr || buf_len == 0)
        return;
    const size_t copy_len = std::min<size_t>(text.size(), static_cast<size_t>(buf_len - 1));
    std::memcpy(buf, text.data(), copy_len);
    buf[copy_len] = '\0';
}

void create_and_register_endpoint(ManagedEndpoint& ep, void* arena_ptr, uint64_t arena_bytes) {
    check_hcomm(HcommEndpointCreate(&ep.local_desc, &ep.endpoint), "HcommEndpointCreate");
    CommMem region{};
    region.type = COMM_MEM_TYPE_DEVICE;
    region.addr = arena_ptr;
    region.size = arena_bytes;
    check_hcomm(HcommMemReg(ep.endpoint, ep.mem_tag.c_str(), &region, &ep.memory), "HcommMemReg");
    uint32_t port = 0;
    check_hcomm(HcommEndpointGetListenPort(ep.endpoint, &port), "HcommEndpointGetListenPort");
    if (port == 0 || port > UINT16_MAX)
        throw std::runtime_error("Invalid Hcomm listen port " + std::to_string(port) + " on " + ep.label);
    ep.listen_port = static_cast<uint16_t>(port);
}

void wait_all_channels_ready(const std::vector<ManagedEndpoint>& endpoints, uint32_t timeout_sec) {
    std::vector<ChannelHandle> all_handles;
    for (const auto& ep : endpoints)
        all_handles.insert(all_handles.end(), ep.channels.begin(), ep.channels.end());
    if (all_handles.empty())
        return;

    std::vector<int32_t> statuses(all_handles.size(), 1);
    const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(timeout_sec);
    while (true) {
        const auto rc = HcommChannelGetStatus(all_handles.data(),
                                              static_cast<uint32_t>(all_handles.size()),
                                              statuses.data());
        if (static_cast<int>(rc) != static_cast<int>(HCCL_E_AGAIN))
            check_hcomm(rc, "HcommChannelGetStatus");
        if (static_cast<int>(rc) == 0) {
            bool ready = true;
            for (size_t i = 0; i < statuses.size(); ++i) {
                if (statuses[i] != 0 && statuses[i] != 1) {
                    throw std::runtime_error("Hcomm channel[" + std::to_string(i) +
                                             "] failed with status=" + std::to_string(statuses[i]));
                }
                ready &= (statuses[i] == 0);
            }
            if (ready)
                return;
        }
        if (std::chrono::steady_clock::now() >= deadline)
            throw std::runtime_error("Timed out waiting for URMA channels to become ready");
        std::this_thread::sleep_for(std::chrono::milliseconds(2));
    }
}

uint64_t handle_to_u64(ChannelHandle handle) {
    uint64_t out = 0;
    std::memcpy(&out, &handle, sizeof(out));
    return out;
}

} // namespace

MultiPlaneUrmaConnection::~MultiPlaneUrmaConnection() {
    close();
}

void MultiPlaneUrmaConnection::close() noexcept {
    if (device_topology_ != nullptr) {
        aclrtFree(device_topology_);
        device_topology_ = nullptr;
    }
    for (auto it = endpoints_.rbegin(); it != endpoints_.rend(); ++it) {
        if (!it->channels.empty()) {
            HcommChannelDestroy(it->channels.data(), static_cast<uint32_t>(it->channels.size()));
            it->channels.clear();
        }
        if (it->memory != nullptr && it->endpoint != nullptr) {
            HcommMemUnreg(it->endpoint, it->memory);
            it->memory = nullptr;
        }
        if (it->endpoint != nullptr) {
            HcommEndpointDestroy(it->endpoint);
            it->endpoint = nullptr;
        }
    }
    endpoints_.clear();
    if (arena_ptr_ != nullptr) {
        aclrtFree(arena_ptr_);
        arena_ptr_ = nullptr;
    }
    host_topology_blob_.clear();
}

void MultiPlaneUrmaConnection::connect(HcclComm comm, aclrtStream stream, const ConnectConfig& cfg) {
    close();
    if (comm == nullptr)
        throw std::invalid_argument("HcclComm is null");

    const HostTopology topo = build_host_topology(cfg.rank_idx, cfg.num_ranks, cfg.rank_hosts);
    validate_connect_config(cfg, topo);
    arena_layout_ = compute_write_arena_layout(cfg.dtype, cfg.hidden, cfg.bs, cfg.experts_per_rank);

    int32_t raw_device_id = 0;
    check_acl(aclrtGetDevice(&raw_device_id), "aclrtGetDevice");
    if (raw_device_id < 0)
        throw std::runtime_error("aclrtGetDevice returned negative device ID");
    const uint32_t device_id = static_cast<uint32_t>(raw_device_id);

    RootInfo root_info{};
    std::string root_err;
    if (!load_root_info(root_info, cfg.root_info_path, &root_err))
        throw std::runtime_error("Failed to load RootInfo: " + root_err);

    uint32_t local_id = 0;
    if (!resolve_local_id(root_info, device_id, local_id)) {
        throw std::runtime_error("Failed to resolve local_id for device_id=" + std::to_string(device_id));
    }

    const bool use_six = cfg.six_port_groups > 0;
    const bool use_two = cfg.two_port_groups > 0;
    const bool use_fm = cfg.enable_fullmesh && !topo.single_node_clos_mode && !topo.intra_node_peers.empty();

    uint32_t expected_six_eid_idx = UINT32_MAX;
    Eid16 expected_six_eid{};
    if (use_six && !resolve_port_count_eid(root_info, local_id, 6U, expected_six_eid_idx, expected_six_eid)) {
        throw std::runtime_error("No 6-port EID found in RootInfo for local_id=" + std::to_string(local_id));
    }

    uint32_t expected_two_eid_idx = UINT32_MAX;
    Eid16 expected_two_eid{};
    if (use_two && !resolve_port_count_eid(root_info, local_id, 2U, expected_two_eid_idx, expected_two_eid)) {
        throw std::runtime_error("No 2-port EID found in RootInfo for local_id=" + std::to_string(local_id));
    }

    std::vector<TopologyEdge> topo_edges;
    bool has_topo_edges = false;
    if (use_fm) {
        const std::string topo_path = !cfg.topo_file_path.empty() ? cfg.topo_file_path : root_info.topo_path;
        if (!topo_path.empty()) {
            std::string topo_err;
            has_topo_edges = load_topology_from_path(topo_path, topo_edges, &topo_err);
        }
    }

    // Exchange every rank's RootInfo local_id so intra-node topology lookup works even under
    // non-identity ASCEND_RT_VISIBLE_DEVICES ordering.
    std::vector<uint32_t> all_local_ids;
    if (use_fm && has_topo_edges) {
        all_local_ids = hccl_allgather_vec<uint32_t>(
            comm, stream, cfg.num_ranks, {local_id}, HCCL_DATA_TYPE_UINT32);
    }

    // Discover all UBC_CTP links across every layer exposed by HcclRankGraph.
    uint32_t* layers = nullptr;
    uint32_t num_layers = 0;
    check_hccl(HcclRankGraphGetLayers(comm, &layers, &num_layers), "HcclRankGraphGetLayers");
    if (num_layers == 0 || layers == nullptr)
        throw std::runtime_error("HcclRankGraphGetLayers returned no layers");

    std::vector<std::vector<DiscoveredLink>> ctp_links_by_peer(cfg.num_ranks);
    for (uint32_t peer = 0; peer < cfg.num_ranks; ++peer) {
        if (peer == cfg.rank_idx)
            continue;
        for (uint32_t layer_pos = 0; layer_pos < num_layers; ++layer_pos) {
            CommLink* links = nullptr;
            uint32_t num_links = 0;
            const auto rc = HcclRankGraphGetLinks(comm, layers[layer_pos], cfg.rank_idx, peer, &links, &num_links);
            if (rc != HCCL_SUCCESS)
                continue;
            for (uint32_t i = 0; links != nullptr && i < num_links; ++i) {
                if (links[i].linkAttr.linkProtocol != COMM_PROTOCOL_UBC_CTP)
                    continue;
                DiscoveredLink item{};
                item.layer_pos = layer_pos;
                item.layer_id = layers[layer_pos];
                item.link = links[i];
                const auto* raw_ptr = reinterpret_cast<const uint8_t*>(links[i].srcEndpointDesc.commAddr.raws);
                classify_local_comm_addr(root_info, local_id, raw_ptr, sizeof(links[i].srcEndpointDesc.commAddr.raws),
                                         item.eid_index, item.port_count, &item.match_kind);
                ctp_links_by_peer[peer].push_back(item);
            }
        }
    }

    auto pick_clos_link = [&](uint32_t peer, uint32_t target_eid_idx, uint32_t target_ports,
                              const char* label) -> DiscoveredLink {
        const auto& candidates = ctp_links_by_peer[peer];
        const DiscoveredLink* best = nullptr;
        for (const auto& item : candidates) {
            if (item.eid_index != target_eid_idx || item.port_count != target_ports)
                continue;
            if (best == nullptr || (item.layer_pos == 1U && best->layer_pos != 1U))
                best = &item;
        }
        if (best == nullptr) {
            std::ostringstream oss;
            oss << "Rank " << cfg.rank_idx << " found no " << label << " (" << target_ports
                << "-port, eid_idx=" << target_eid_idx << ") UBC_CTP link to peer " << peer
                << " (seen " << candidates.size() << " UBC_CTP links across " << num_layers << " layers)";
            throw std::runtime_error(oss.str());
        }
        return *best;
    };

    auto pick_fullmesh_link = [&](uint32_t peer) -> DiscoveredLink {
        const auto& candidates = ctp_links_by_peer[peer];
        uint32_t expected_fm_eid_idx = UINT32_MAX;
        Eid16 expected_fm_eid{};
        bool have_exact_edge = false;
        if (has_topo_edges && !all_local_ids.empty()) {
            have_exact_edge = resolve_topology_eid(
                root_info, topo_edges, local_id, all_local_ids[peer], expected_fm_eid_idx, expected_fm_eid);
        }

        const DiscoveredLink* best = nullptr;
        if (have_exact_edge) {
            for (const auto& item : candidates) {
                if (item.eid_index != expected_fm_eid_idx)
                    continue;
                if (best == nullptr || (item.layer_pos == 0U && best->layer_pos != 0U))
                    best = &item;
            }
        }
        if (best == nullptr) {
            for (const auto& item : candidates) {
                if (item.port_count != 1U)
                    continue;
                if (best == nullptr || (item.layer_pos == 0U && best->layer_pos != 0U))
                    best = &item;
            }
        }
        if (best == nullptr) {
            std::ostringstream oss;
            oss << "Rank " << cfg.rank_idx << " found no 1-port FullMesh UBC_CTP link to intra-node peer "
                << peer << " (seen " << candidates.size() << " UBC_CTP links across " << num_layers << " layers)";
            throw std::runtime_error(oss.str());
        }
        return *best;
    };

    // Match links for each active plane before allocating memory or creating endpoints.
    std::vector<CommLink> six_peer_links(cfg.num_ranks);
    CommEndpointDesc six_local_desc{};
    uint32_t six_layer_id = UINT32_MAX;
    if (use_six) {
        bool first = true;
        for (uint32_t peer : topo.cross_node_peers) {
            const auto matched = pick_clos_link(peer, expected_six_eid_idx, 6U, "6-port CLOS");
            if (first) {
                six_local_desc = matched.link.srcEndpointDesc;
                six_layer_id = matched.layer_id;
                first = false;
            } else if (!same_endpoint_desc(matched.link.srcEndpointDesc, six_local_desc)) {
                throw std::runtime_error("Inconsistent local 6-port srcEndpointDesc across cross-node peers");
            }
            six_peer_links[peer] = matched.link;
        }
    }

    std::vector<CommLink> two_peer_links(cfg.num_ranks);
    CommEndpointDesc two_local_desc{};
    uint32_t two_layer_id = UINT32_MAX;
    if (use_two) {
        bool first = true;
        for (uint32_t peer : topo.cross_node_peers) {
            const auto matched = pick_clos_link(peer, expected_two_eid_idx, 2U, "2-port CLOS");
            if (first) {
                two_local_desc = matched.link.srcEndpointDesc;
                two_layer_id = matched.layer_id;
                first = false;
            } else if (!same_endpoint_desc(matched.link.srcEndpointDesc, two_local_desc)) {
                throw std::runtime_error("Inconsistent local 2-port srcEndpointDesc across cross-node peers");
            }
            two_peer_links[peer] = matched.link;
        }
        if (use_six && same_endpoint_desc(six_local_desc, two_local_desc))
            throw std::runtime_error("6-port and 2-port CLOS resolved to the same local endpoint");
    }

    const FullmeshPlanePlan fm_plan = use_fm
        ? build_fullmesh_channel_plan(topo, cfg.rank_idx, cfg.cores, cfg.buffer_tag)
        : FullmeshPlanePlan{};
    std::vector<DiscoveredLink> fm_links(fm_plan.channels.size());
    uint32_t fm_layer_id = UINT32_MAX;
    if (use_fm) {
        for (size_t i = 0; i < fm_plan.channels.size(); ++i) {
            fm_links[i] = pick_fullmesh_link(fm_plan.channels[i].peer_rank);
            if (fm_layer_id == UINT32_MAX)
                fm_layer_id = fm_links[i].layer_id;
            if ((use_six && same_endpoint_desc(fm_links[i].link.srcEndpointDesc, six_local_desc)) ||
                (use_two && same_endpoint_desc(fm_links[i].link.srcEndpointDesc, two_local_desc))) {
                throw std::runtime_error("FullMesh link aliased a CLOS endpoint");
            }
        }
    }

    // Allocate and zero the write-only payload arena (slots = 1).
    ScopedAclMem arena_mem;
    arena_mem.alloc(arena_layout_.total_bytes, ACL_MEM_MALLOC_HUGE_FIRST);
    check_acl(aclrtMemset(arena_mem.ptr, arena_layout_.total_bytes, 0, arena_layout_.total_bytes),
              "aclrtMemset(arena)");
    arena_ptr_ = arena_mem.release();

    // Create endpoints and register the same payload arena on every active EID endpoint.
    int six_ep_idx = -1;
    int two_ep_idx = -1;
    std::vector<int> fm_ep_idx_for_channel(fm_plan.channels.size(), -1);
    std::vector<std::vector<size_t>> fm_channel_indices_by_ep;

    if (use_six) {
        ManagedEndpoint ep{};
        ep.label = "clos_6p";
        ep.mem_tag = cfg.buffer_tag + "/m6";
        ep.local_desc = six_local_desc;
        ep.eid_index = expected_six_eid_idx;
        ep.port_count = 6U;
        create_and_register_endpoint(ep, arena_ptr_, arena_layout_.total_bytes);
        six_ep_idx = static_cast<int>(endpoints_.size());
        endpoints_.push_back(std::move(ep));
    }

    if (use_two) {
        ManagedEndpoint ep{};
        ep.label = "clos_2p";
        ep.mem_tag = cfg.buffer_tag + "/m2";
        ep.local_desc = two_local_desc;
        ep.eid_index = expected_two_eid_idx;
        ep.port_count = 2U;
        create_and_register_endpoint(ep, arena_ptr_, arena_layout_.total_bytes);
        two_ep_idx = static_cast<int>(endpoints_.size());
        endpoints_.push_back(std::move(ep));
    }

    if (use_fm) {
        const size_t fm_ep_base = endpoints_.size();
        for (size_t i = 0; i < fm_plan.channels.size(); ++i) {
            int existing = -1;
            for (size_t ep_idx = fm_ep_base; ep_idx < endpoints_.size(); ++ep_idx) {
                if (same_endpoint_desc(endpoints_[ep_idx].local_desc, fm_links[i].link.srcEndpointDesc)) {
                    existing = static_cast<int>(ep_idx);
                    break;
                }
            }
            if (existing < 0) {
                const size_t local_fm_idx = endpoints_.size() - fm_ep_base;
                ManagedEndpoint ep{};
                ep.label = "fullmesh_" + std::to_string(local_fm_idx);
                ep.mem_tag = cfg.buffer_tag + "/mf" + std::to_string(local_fm_idx);
                ep.local_desc = fm_links[i].link.srcEndpointDesc;
                ep.eid_index = fm_links[i].eid_index;
                ep.port_count = fm_links[i].port_count;
                create_and_register_endpoint(ep, arena_ptr_, arena_layout_.total_bytes);
                existing = static_cast<int>(endpoints_.size());
                endpoints_.push_back(std::move(ep));
                fm_channel_indices_by_ep.emplace_back();
            }
            fm_ep_idx_for_channel[i] = existing;
            fm_channel_indices_by_ep[static_cast<size_t>(existing) - fm_ep_base].push_back(i);
        }
    }

    // Batched listen-port AllGather:
    //   slot 0 -> 6-port CLOS listen port
    //   slot 1 -> 2-port CLOS listen port
    //   slot 2 + peer_local_slot -> listen port of THIS rank's FullMesh endpoint facing peer_local_slot
    const uint32_t port_stride = 2U + topo.ranks_per_host;
    std::vector<uint16_t> local_ports(port_stride, 0);
    if (six_ep_idx >= 0)
        local_ports[0] = endpoints_[static_cast<size_t>(six_ep_idx)].listen_port;
    if (two_ep_idx >= 0)
        local_ports[1] = endpoints_[static_cast<size_t>(two_ep_idx)].listen_port;
    if (use_fm) {
        for (size_t i = 0; i < fm_plan.channels.size(); ++i) {
            const uint32_t peer_rank = fm_plan.channels[i].peer_rank;
            const uint32_t peer_slot = topo.local_slot_of_rank[peer_rank];
            const size_t ep_idx = static_cast<size_t>(fm_ep_idx_for_channel[i]);
            local_ports[2U + peer_slot] = endpoints_[ep_idx].listen_port;
        }
    }
    const std::vector<uint16_t> all_ports = hccl_allgather_vec<uint16_t>(
        comm, stream, cfg.num_ranks, local_ports, HCCL_DATA_TYPE_UINT16);

    // Create CLOS channels on 6-port and optional 2-port endpoints.
    const ClosPlanePlan six_plan = use_six
        ? build_clos_channel_plan(topo, cfg.rank_idx, cfg.six_port_jetties(), '6', cfg.buffer_tag)
        : ClosPlanePlan{};
    const ClosPlanePlan two_plan = use_two
        ? build_clos_channel_plan(topo, cfg.rank_idx, cfg.two_port_jetties(), '2', cfg.buffer_tag)
        : ClosPlanePlan{};

    auto create_clos_channels = [&](int ep_idx, uint32_t port_slot, const ClosPlanePlan& plan,
                                    const std::vector<CommLink>& peer_links) {
        if (ep_idx < 0 || plan.channels.empty())
            return;
        auto& ep = endpoints_[static_cast<size_t>(ep_idx)];
        const uint32_t count = static_cast<uint32_t>(plan.channels.size());
        std::vector<HcommChannelDesc> descs(count);
        check_hcomm(HcommChannelDescInit(descs.data(), count), "HcommChannelDescInit");
        ep.channel_names.resize(count);
        ep.channels.assign(count, ChannelHandle{});
        for (uint32_t i = 0; i < count; ++i) {
            const auto& planned = plan.channels[i];
            ep.channel_names[i] = planned.channel_name;
            if (ep.channel_names[i].size() > HCOMM_CHANNEL_NAME_MAX_LEN)
                throw std::runtime_error("Channel name exceeds HCOMM_CHANNEL_NAME_MAX_LEN");
            auto& desc = descs[i];
            desc.remoteEndpoint = peer_links[planned.peer_rank].dstEndpointDesc;
            desc.notifyNum = 3;
            desc.memHandles = &ep.memory;
            desc.memHandleNum = 1;
            desc.role = planned.is_server ? HCOMM_SOCKET_ROLE_SERVER : HCOMM_SOCKET_ROLE_CLIENT;
            const uint16_t server_port = all_ports[static_cast<size_t>(planned.server_rank) * port_stride + port_slot];
            if (server_port == 0)
                throw std::runtime_error("Missing listen port for server rank " + std::to_string(planned.server_rank));
            desc.port = server_port;
            desc.channelName = ep.channel_names[i].c_str();
        }
        check_hcomm(HcommChannelCreate(ep.endpoint, COMM_ENGINE_AIV, descs.data(), count, ep.channels.data()),
                    "HcommChannelCreate(CLOS)");
    };

    create_clos_channels(six_ep_idx, 0U, six_plan, six_peer_links);
    create_clos_channels(two_ep_idx, 1U, two_plan, two_peer_links);

    // Create FullMesh channels on each intra-node 1-port endpoint.
    std::vector<ChannelHandle> fm_handle_by_plan_idx(fm_plan.channels.size(), ChannelHandle{});
    if (use_fm) {
        const size_t fm_ep_base = static_cast<size_t>((use_six ? 1 : 0) + (use_two ? 1 : 0));
        for (size_t local_fm_idx = 0; local_fm_idx < fm_channel_indices_by_ep.size(); ++local_fm_idx) {
            auto& ep = endpoints_[fm_ep_base + local_fm_idx];
            const auto& plan_indices = fm_channel_indices_by_ep[local_fm_idx];
            const uint32_t count = static_cast<uint32_t>(plan_indices.size());
            std::vector<HcommChannelDesc> descs(count);
            check_hcomm(HcommChannelDescInit(descs.data(), count), "HcommChannelDescInit(FM)");
            ep.channel_names.resize(count);
            ep.channels.assign(count, ChannelHandle{});
            for (uint32_t j = 0; j < count; ++j) {
                const size_t p_idx = plan_indices[j];
                const auto& planned = fm_plan.channels[p_idx];
                ep.channel_names[j] = planned.channel_name;
                if (ep.channel_names[j].size() > HCOMM_CHANNEL_NAME_MAX_LEN)
                    throw std::runtime_error("FullMesh channel name exceeds HCOMM_CHANNEL_NAME_MAX_LEN");
                auto& desc = descs[j];
                desc.remoteEndpoint = fm_links[p_idx].link.dstEndpointDesc;
                desc.notifyNum = 3;
                desc.memHandles = &ep.memory;
                desc.memHandleNum = 1;
                desc.role = planned.is_server ? HCOMM_SOCKET_ROLE_SERVER : HCOMM_SOCKET_ROLE_CLIENT;
                const uint16_t server_port = all_ports[
                    static_cast<size_t>(planned.server_rank) * port_stride + 2U + planned.client_local_slot];
                if (server_port == 0) {
                    throw std::runtime_error("Missing FullMesh listen port for server rank " +
                                             std::to_string(planned.server_rank) + " client_slot " +
                                             std::to_string(planned.client_local_slot));
                }
                desc.port = server_port;
                desc.channelName = ep.channel_names[j].c_str();
            }
            check_hcomm(HcommChannelCreate(ep.endpoint, COMM_ENGINE_AIV, descs.data(), count, ep.channels.data()),
                        "HcommChannelCreate(FM)");
            for (uint32_t j = 0; j < count; ++j)
                fm_handle_by_plan_idx[plan_indices[j]] = ep.channels[j];
        }
    }

    wait_all_channels_ready(endpoints_, cfg.connect_timeout_sec);

    // Build device-side topology tables and validate uniqueness across all planes.
    std::vector<uint64_t> six_owners(cfg.six_port_jetties(), 0);
    std::vector<uint64_t> six_peers(cfg.num_ranks, 0);
    if (six_ep_idx >= 0) {
        const auto& ep = endpoints_[static_cast<size_t>(six_ep_idx)];
        for (size_t i = 0; i < six_plan.owner_channel_indices.size(); ++i)
            six_owners[i] = handle_to_u64(ep.channels[six_plan.owner_channel_indices[i]]);
        for (uint32_t peer = 0; peer < cfg.num_ranks; ++peer) {
            if (six_plan.peer_channel_indices[peer] != UINT32_MAX)
                six_peers[peer] = handle_to_u64(ep.channels[six_plan.peer_channel_indices[peer]]);
        }
    }

    std::vector<uint64_t> two_owners(cfg.two_port_jetties(), 0);
    std::vector<uint64_t> two_peers(cfg.num_ranks, 0);
    if (two_ep_idx >= 0) {
        const auto& ep = endpoints_[static_cast<size_t>(two_ep_idx)];
        for (size_t i = 0; i < two_plan.owner_channel_indices.size(); ++i)
            two_owners[i] = handle_to_u64(ep.channels[two_plan.owner_channel_indices[i]]);
        for (uint32_t peer = 0; peer < cfg.num_ranks; ++peer) {
            if (two_plan.peer_channel_indices[peer] != UINT32_MAX)
                two_peers[peer] = handle_to_u64(ep.channels[two_plan.peer_channel_indices[peer]]);
        }
    }

    std::vector<uint64_t> fm_owners(cfg.cores, 0);
    std::vector<uint64_t> fm_peers(cfg.num_ranks, 0);
    std::vector<uint32_t> fm_peer_ranks(cfg.cores, UINT32_MAX);
    if (use_fm) {
        fm_peer_ranks = fm_plan.peer_rank_of_core;
        for (size_t i = 0; i < fm_plan.channels.size(); ++i) {
            const uint64_t h = handle_to_u64(fm_handle_by_plan_idx[i]);
            if (h == 0)
                throw std::runtime_error("Null FullMesh ChannelHandle for peer " +
                                         std::to_string(fm_plan.channels[i].peer_rank));
            fm_owners[fm_plan.channels[i].fullmesh_core] = h;
            fm_peers[fm_plan.channels[i].peer_rank] = h;
        }
    }

    host_topology_blob_ = pack_device_topology(
        cfg, arena_layout_, reinterpret_cast<uint64_t>(arena_ptr_),
        six_owners, six_peers, two_owners, two_peers,
        fm_owners, fm_peers, fm_peer_ranks, fm_plan.num_peers);

    ScopedAclMem topo_mem;
    topo_mem.alloc(host_topology_blob_.size(), ACL_MEM_MALLOC_HUGE_FIRST);
    check_acl(aclrtMemcpy(topo_mem.ptr, host_topology_blob_.size(),
                          host_topology_blob_.data(), host_topology_blob_.size(),
                          ACL_MEMCPY_HOST_TO_DEVICE),
              "aclrtMemcpy(device_topology)");
    device_topology_ = topo_mem.release();

    // Populate structured connection summary.
    summary_ = {};
    summary_.rank_idx = cfg.rank_idx;
    summary_.num_ranks = cfg.num_ranks;
    summary_.device_id = device_id;
    summary_.local_id = local_id;
    summary_.cores = cfg.cores;
    summary_.six_port_groups = cfg.six_port_groups;
    summary_.six_port_owners = cfg.six_port_jetties();
    summary_.six_port_channels = six_plan.num_channels;
    summary_.two_port_groups = cfg.two_port_groups;
    summary_.two_port_owners = cfg.two_port_jetties();
    summary_.two_port_channels = two_plan.num_channels;
    summary_.fullmesh_endpoints = static_cast<uint32_t>(fm_channel_indices_by_ep.size());
    summary_.fullmesh_channels = fm_plan.num_peers;
    summary_.dtype = static_cast<uint32_t>(cfg.dtype);
    summary_.hidden = cfg.hidden;
    summary_.row_bytes = arena_layout_.row_bytes;
    summary_.slots = arena_layout_.slots;
    summary_.arena_bytes = arena_layout_.total_bytes;
    summary_.device_topology_bytes = static_cast<uint32_t>(host_topology_blob_.size());
    summary_.six_port_layer = six_layer_id;
    summary_.two_port_layer = two_layer_id;
    summary_.fullmesh_layer = fm_layer_id;
    if (six_ep_idx >= 0) {
        const auto& ep = endpoints_[static_cast<size_t>(six_ep_idx)];
        summary_.six_port_eid = endpoint_eid_display(root_info, local_id, ep.eid_index, ep.local_desc);
    }
    if (two_ep_idx >= 0) {
        const auto& ep = endpoints_[static_cast<size_t>(two_ep_idx)];
        summary_.two_port_eid = endpoint_eid_display(root_info, local_id, ep.eid_index, ep.local_desc);
    }
    if (use_fm) {
        const size_t fm_ep_base = static_cast<size_t>((use_six ? 1 : 0) + (use_two ? 1 : 0));
        for (size_t i = fm_ep_base; i < endpoints_.size(); ++i) {
            summary_.fullmesh_eids.push_back(
                endpoint_eid_display(root_info, local_id, endpoints_[i].eid_index, endpoints_[i].local_desc));
        }
    }
}

std::string format_connect_summary_json(const ConnectSummary& s) {
    std::ostringstream oss;
    oss << "{\"ok\":true"
        << ",\"rank\":" << s.rank_idx
        << ",\"world\":" << s.num_ranks
        << ",\"device_id\":" << s.device_id
        << ",\"local_id\":" << s.local_id
        << ",\"cores\":" << s.cores
        << ",\"six_port_groups\":" << s.six_port_groups
        << ",\"six_port_owners\":" << s.six_port_owners
        << ",\"six_port_channels\":" << s.six_port_channels
        << ",\"two_port_groups\":" << s.two_port_groups
        << ",\"two_port_owners\":" << s.two_port_owners
        << ",\"two_port_channels\":" << s.two_port_channels
        << ",\"fullmesh_endpoints\":" << s.fullmesh_endpoints
        << ",\"fullmesh_channels\":" << s.fullmesh_channels
        << ",\"dtype\":\"" << dtype_name(static_cast<WriteDtype>(s.dtype)) << "\""
        << ",\"hidden\":" << s.hidden
        << ",\"row_bytes\":" << s.row_bytes
        << ",\"slots\":" << s.slots
        << ",\"arena_bytes\":" << s.arena_bytes
        << ",\"device_topology_bytes\":" << s.device_topology_bytes
        << ",\"six_port_eid\":\"" << json_escape(s.six_port_eid) << "\""
        << ",\"two_port_eid\":\"" << json_escape(s.two_port_eid) << "\""
        << ",\"fullmesh_eids\":[";
    for (size_t i = 0; i < s.fullmesh_eids.size(); ++i) {
        if (i != 0) oss << ',';
        oss << '"' << json_escape(s.fullmesh_eids[i]) << '"';
    }
    oss << "]}";
    return oss.str();
}

std::string inspect_hccl_urma_links_json(HcclComm comm, uint32_t rank_idx, uint32_t num_ranks,
                                         const std::string& root_info_path) {
    if (comm == nullptr)
        throw std::invalid_argument("HcclComm is null");

    int32_t raw_device_id = 0;
    check_acl(aclrtGetDevice(&raw_device_id), "aclrtGetDevice");
    const uint32_t device_id = raw_device_id >= 0 ? static_cast<uint32_t>(raw_device_id) : 0U;

    RootInfo root_info{};
    std::string root_err;
    const bool has_root = load_root_info(root_info, root_info_path, &root_err);
    uint32_t local_id = 0;
    const bool has_local_id = has_root && resolve_local_id(root_info, device_id, local_id);

    uint32_t* layers = nullptr;
    uint32_t num_layers = 0;
    check_hccl(HcclRankGraphGetLayers(comm, &layers, &num_layers), "HcclRankGraphGetLayers");

    std::ostringstream oss;
    oss << "{\"ok\":true"
        << ",\"rank\":" << rank_idx
        << ",\"world\":" << num_ranks
        << ",\"device_id\":" << device_id
        << ",\"root_info_loaded\":" << (has_root ? "true" : "false")
        << ",\"local_id\":" << (has_local_id ? std::to_string(local_id) : "null")
        << ",\"layers\":[";

    for (uint32_t lp = 0; lp < num_layers; ++lp) {
        if (lp != 0) oss << ',';
        const uint32_t layer = layers[lp];
        uint32_t total_ctp = 0, total_ubmem = 0;
        uint32_t ctp_6p = 0, ctp_2p = 0, ctp_1p = 0, ctp_unknown = 0;
        std::set<std::string> unique_local_ctp_eids;

        for (uint32_t peer = 0; peer < num_ranks; ++peer) {
            if (peer == rank_idx)
                continue;
            CommLink* links = nullptr;
            uint32_t num_links = 0;
            if (HcclRankGraphGetLinks(comm, layer, rank_idx, peer, &links, &num_links) != HCCL_SUCCESS)
                continue;
            for (uint32_t i = 0; links != nullptr && i < num_links; ++i) {
                const auto proto = links[i].linkAttr.linkProtocol;
                if (proto == COMM_PROTOCOL_UB_MEM) {
                    ++total_ubmem;
                } else if (proto == COMM_PROTOCOL_UBC_CTP) {
                    ++total_ctp;
                    const auto* raws = reinterpret_cast<const uint8_t*>(links[i].srcEndpointDesc.commAddr.raws);
                    const size_t raw_size = sizeof(links[i].srcEndpointDesc.commAddr.raws);
                    uint32_t eid_idx = UINT32_MAX;
                    uint32_t port_count = 0;
                    if (has_local_id &&
                        classify_local_comm_addr(root_info, local_id, raws, raw_size, eid_idx, port_count)) {
                        if (port_count == 6U) ++ctp_6p;
                        else if (port_count == 2U) ++ctp_2p;
                        else if (port_count == 1U) ++ctp_1p;
                        else ++ctp_unknown;
                        unique_local_ctp_eids.insert(
                            "eid" + std::to_string(eid_idx) + ":" + std::to_string(port_count) + "p:" +
                            endpoint_eid_display(root_info, local_id, eid_idx, links[i].srcEndpointDesc));
                    } else {
                        ++ctp_unknown;
                        unique_local_ctp_eids.insert(
                            "raw:" + format_bytes_hex(raws, std::min<size_t>(16, raw_size)));
                    }
                }
            }
        }

        oss << "{\"layer_pos\":" << lp
            << ",\"layer_id\":" << layer
            << ",\"ctp_links\":" << total_ctp
            << ",\"ubmem_links\":" << total_ubmem
            << ",\"ctp_6p\":" << ctp_6p
            << ",\"ctp_2p\":" << ctp_2p
            << ",\"ctp_1p\":" << ctp_1p
            << ",\"ctp_unknown\":" << ctp_unknown
            << ",\"local_ctp_eids\":[";
        size_t idx = 0;
        for (const auto& entry : unique_local_ctp_eids) {
            if (idx++ != 0) oss << ',';
            oss << '"' << json_escape(entry) << '"';
        }
        oss << "]}";
    }
    oss << "]}";
    return oss.str();
}

} // namespace deep_gemm::urma_bench

extern "C" int ds_urma_bench_inspect_links(const char* group_name, uint32_t rank_idx, uint32_t num_ranks,
                                           const char* root_info_path, char* json_buf, uint32_t json_buf_len) {
    using namespace deep_gemm::urma_bench;
    try {
        if (group_name == nullptr || group_name[0] == '\0')
            throw std::invalid_argument("group_name is empty");
        HcclComm comm = nullptr;
        const auto rc = HcclCommGetHandleWithName(group_name, &comm);
        if (rc != HCCL_SUCCESS)
            throw std::runtime_error("HcclCommGetHandleWithName failed: code=" + std::to_string(static_cast<int>(rc)));
        const std::string out = inspect_hccl_urma_links_json(
            comm, rank_idx, num_ranks, root_info_path != nullptr ? root_info_path : "");
        write_json_buffer(out, json_buf, json_buf_len);
        return 0;
    } catch (const std::exception& ex) {
        write_json_buffer(std::string("{\"ok\":false,\"error\":\"") + json_escape(ex.what()) + "\"}",
                          json_buf, json_buf_len);
        return 1;
    }
}

extern "C" int ds_urma_bench_connect_probe(const UrmaBenchConnectCArgs* args, char* json_buf, uint32_t json_buf_len) {
    using namespace deep_gemm::urma_bench;
    try {
        if (args == nullptr || args->group_name == nullptr || args->group_name[0] == '\0')
            throw std::invalid_argument("invalid UrmaBenchConnectCArgs");
        HcclComm comm = nullptr;
        const auto rc = HcclCommGetHandleWithName(args->group_name, &comm);
        if (rc != HCCL_SUCCESS)
            throw std::runtime_error("HcclCommGetHandleWithName failed: code=" + std::to_string(static_cast<int>(rc)));

        ConnectConfig cfg{};
        cfg.rank_idx = args->rank_idx;
        cfg.num_ranks = args->num_ranks;
        cfg.cores = args->cores != 0 ? args->cores : kDefaultCores;
        cfg.six_port_groups = args->six_port_groups;
        cfg.two_port_groups = args->two_port_groups;
        cfg.enable_fullmesh = args->enable_fullmesh != 0;
        cfg.dtype = args->dtype == 1U ? WriteDtype::kFp8Scale : WriteDtype::kBf16;
        cfg.hidden = args->hidden != 0 ? args->hidden : 5120U;
        cfg.bs = args->bs != 0 ? args->bs : 512U;
        cfg.experts_per_rank = args->experts_per_rank != 0 ? args->experts_per_rank : 6U;
        cfg.connect_timeout_sec = args->connect_timeout_sec != 0 ? args->connect_timeout_sec : 300U;
        if (args->root_info_path != nullptr && args->root_info_path[0] != '\0')
            cfg.root_info_path = args->root_info_path;
        if (args->topo_file_path != nullptr && args->topo_file_path[0] != '\0')
            cfg.topo_file_path = args->topo_file_path;
        if (args->buffer_tag != nullptr && args->buffer_tag[0] != '\0')
            cfg.buffer_tag = args->buffer_tag;
        if (args->rank_hosts != nullptr && args->rank_hosts_len > 0)
            cfg.rank_hosts.assign(args->rank_hosts, args->rank_hosts + args->rank_hosts_len);

        const auto stream = reinterpret_cast<aclrtStream>(static_cast<uintptr_t>(args->stream));
        MultiPlaneUrmaConnection conn;
        conn.connect(comm, stream, cfg);
        const std::string out = format_connect_summary_json(conn.summary());
        // Ensure all ranks have observed channel readiness before any rank tears down endpoints.
        (void)hccl_allgather_vec<uint32_t>(comm, stream, cfg.num_ranks, {cfg.rank_idx}, HCCL_DATA_TYPE_UINT32);
        conn.close();
        write_json_buffer(out, json_buf, json_buf_len);
        return 0;
    } catch (const std::exception& ex) {
        write_json_buffer(std::string("{\"ok\":false,\"error\":\"") + json_escape(ex.what()) + "\"}",
                          json_buf, json_buf_len);
        return 1;
    }
}
