#pragma once

#include <algorithm>
#include <cstdint>
#include <cstring>
#include <limits>
#include <map>
#include <set>
#include <stdexcept>
#include <string>
#include <vector>

namespace deep_gemm::urma_bench {

constexpr uint32_t kDefaultCores = 16;
constexpr uint32_t kDeviceTopologyMagic = 0x55524D42U; // 'URMB'
constexpr uint32_t kDeviceTopologyVersion = 1U;
constexpr uint64_t kHugePageAlignBytes = 2ULL * 1024ULL * 1024ULL;
constexpr size_t kMaxChannelNameBytes = 47; // Stay well below CANN HCOMM_CHANNEL_NAME_MAX_LEN

enum class WriteDtype : uint32_t {
    kBf16 = 0,
    kFp8Scale = 1,
};

inline const char* dtype_name(WriteDtype dtype) {
    return dtype == WriteDtype::kFp8Scale ? "fp8_scale" : "bf16";
}

inline uint32_t row_bytes_for_dtype(WriteDtype dtype, uint32_t hidden) {
    if (hidden == 0 || (hidden % 32U) != 0)
        throw std::invalid_argument("hidden must be a positive multiple of 32");
    if (dtype == WriteDtype::kBf16)
        return hidden * 2U;
    if (dtype == WriteDtype::kFp8Scale)
        return hidden + hidden / 32U;
    throw std::invalid_argument("unsupported WriteDtype");
}

struct ArenaLayout {
    WriteDtype dtype = WriteDtype::kBf16;
    uint32_t hidden = 5120;
    uint32_t row_bytes = 10240;
    uint32_t max_local_rows = 0;
    uint32_t max_remote_rows = 0;
    uint32_t slots = 1; // Write-only benchmark needs no multi-slot L2 read bypass
    uint64_t local_stride_bytes = 0;
    uint64_t remote_stride_bytes = 0;
    uint64_t remote_offset_bytes = 0;
    uint64_t total_bytes = 0;
};

inline uint64_t align_up_u64(uint64_t value, uint64_t alignment) {
    return (value + alignment - 1ULL) & ~(alignment - 1ULL);
}

inline ArenaLayout compute_write_arena_layout(WriteDtype dtype, uint32_t hidden,
                                              uint32_t bs, uint32_t experts_per_rank,
                                              uint64_t min_bytes = kHugePageAlignBytes) {
    if (bs == 0 || experts_per_rank == 0)
        throw std::invalid_argument("bs and experts_per_rank must be positive");
    ArenaLayout layout{};
    layout.dtype = dtype;
    layout.hidden = hidden;
    layout.row_bytes = row_bytes_for_dtype(dtype, hidden);
    layout.max_local_rows = bs * experts_per_rank;
    layout.max_remote_rows = bs * experts_per_rank;
    layout.slots = 1;
    // Align each half to 4 KiB so remote region starts cleanly aligned.
    layout.local_stride_bytes = align_up_u64(
        static_cast<uint64_t>(layout.max_local_rows) * layout.row_bytes, 4096ULL);
    layout.remote_stride_bytes = align_up_u64(
        static_cast<uint64_t>(layout.max_remote_rows) * layout.row_bytes, 4096ULL);
    layout.remote_offset_bytes = layout.local_stride_bytes;
    const uint64_t raw_total = layout.local_stride_bytes + layout.remote_stride_bytes;
    layout.total_bytes = align_up_u64(std::max(raw_total, min_bytes), kHugePageAlignBytes);
    return layout;
}

struct ConnectConfig {
    uint32_t rank_idx = 0;
    uint32_t num_ranks = 0;
    uint32_t cores = kDefaultCores;        // 16 AIV cores
    uint32_t six_port_groups = 1;          // n -> n * cores six-port CLOS jetties
    uint32_t two_port_groups = 0;          // 0 (off) or 1 -> 16 two-port CLOS jetties (or m * cores)
    bool enable_fullmesh = true;           // intra-node 1-port direct FullMesh (ranks_per_host - 1)
    WriteDtype dtype = WriteDtype::kBf16;
    uint32_t hidden = 5120;
    uint32_t bs = 512;
    uint32_t experts_per_rank = 6;
    uint32_t connect_timeout_sec = 300;
    std::vector<uint32_t> rank_hosts;      // empty -> single-node CLOS bringup; size==num_ranks -> multi-node
    std::string root_info_path;            // optional override for /etc/hccl_rootinfo.json
    std::string topo_file_path;            // optional override for topo_file_path inside root_info
    std::string buffer_tag = "ub0";        // short prefix for MR & channel names

    uint32_t six_port_jetties() const { return six_port_groups * cores; }
    uint32_t two_port_jetties() const { return two_port_groups * cores; }
    uint32_t clos_lanes_per_core() const { return six_port_groups + two_port_groups; }
};

struct HostTopology {
    uint32_t num_ranks = 0;
    uint32_t num_hosts = 1;
    uint32_t ranks_per_host = 0;
    bool single_node_clos_mode = false;
    std::vector<uint32_t> host_idx_of_rank;   // [num_ranks] in 0..num_hosts-1
    std::vector<uint32_t> local_slot_of_rank; // [num_ranks] in 0..ranks_per_host-1
    std::vector<uint32_t> cross_node_peers;   // sorted ascending peer ranks
    std::vector<uint32_t> intra_node_peers;   // ordered by relative slot delta = 1..ranks_per_host-1
};

inline HostTopology build_host_topology(uint32_t rank_idx, uint32_t num_ranks,
                                        const std::vector<uint32_t>& rank_hosts) {
    if (num_ranks < 2 || rank_idx >= num_ranks)
        throw std::invalid_argument("invalid rank_idx / num_ranks");

    HostTopology topo{};
    topo.num_ranks = num_ranks;
    topo.host_idx_of_rank.assign(num_ranks, 0);
    topo.local_slot_of_rank.assign(num_ranks, 0);

    if (rank_hosts.empty()) {
        // Single-node CLOS bringup mode (same convention as csrc/backends/urma.hpp).
        topo.num_hosts = 1;
        topo.ranks_per_host = num_ranks;
        topo.single_node_clos_mode = true;
        for (uint32_t r = 0; r < num_ranks; ++r) {
            topo.host_idx_of_rank[r] = 0;
            topo.local_slot_of_rank[r] = r;
            if (r != rank_idx)
                topo.cross_node_peers.push_back(r);
        }
        return topo;
    }

    if (rank_hosts.size() != num_ranks)
        throw std::invalid_argument("rank_hosts size must equal num_ranks");

    std::map<uint32_t, std::vector<uint32_t>> hosts;
    for (uint32_t r = 0; r < num_ranks; ++r)
        hosts[rank_hosts[r]].push_back(r);

    topo.num_hosts = static_cast<uint32_t>(hosts.size());
    topo.ranks_per_host = static_cast<uint32_t>(hosts.begin()->second.size());
    uint32_t host_idx = 0;
    for (const auto& [_, ranks] : hosts) {
        if (ranks.size() != topo.ranks_per_host)
            throw std::invalid_argument("every host must have the same number of ranks");
        for (uint32_t slot = 0; slot < ranks.size(); ++slot) {
            topo.host_idx_of_rank[ranks[slot]] = host_idx;
            topo.local_slot_of_rank[ranks[slot]] = slot;
        }
        ++host_idx;
    }

    const uint32_t my_host = topo.host_idx_of_rank[rank_idx];
    const uint32_t my_slot = topo.local_slot_of_rank[rank_idx];

    std::vector<uint32_t> same_host_by_slot(topo.ranks_per_host, UINT32_MAX);
    for (uint32_t r = 0; r < num_ranks; ++r) {
        if (r == rank_idx)
            continue;
        if (topo.host_idx_of_rank[r] == my_host) {
            same_host_by_slot[topo.local_slot_of_rank[r]] = r;
        } else {
            topo.cross_node_peers.push_back(r);
        }
    }
    for (uint32_t delta = 1; delta < topo.ranks_per_host; ++delta) {
        const uint32_t peer = same_host_by_slot[(my_slot + delta) % topo.ranks_per_host];
        if (peer != UINT32_MAX)
            topo.intra_node_peers.push_back(peer);
    }
    return topo;
}

inline void validate_connect_config(const ConnectConfig& cfg, const HostTopology& topo) {
    if (cfg.cores == 0)
        throw std::invalid_argument("cores must be positive");
    if (cfg.six_port_groups == 0 && cfg.two_port_groups == 0 && !cfg.enable_fullmesh)
        throw std::invalid_argument("at least one plane (6-port, 2-port, or fullmesh) must be enabled");
    if (cfg.buffer_tag.empty() || cfg.buffer_tag.size() > 16)
        throw std::invalid_argument("buffer_tag must be 1..16 chars to stay within HCOMM_CHANNEL_NAME_MAX_LEN");
    if ((cfg.six_port_groups > 0 || cfg.two_port_groups > 0) && topo.cross_node_peers.empty())
        throw std::invalid_argument("CLOS planes require >= 2 hosts (or empty rank_hosts for single-node bringup)");
    if (cfg.enable_fullmesh && !topo.single_node_clos_mode && topo.intra_node_peers.size() > cfg.cores)
        throw std::invalid_argument("intra_node_peers exceeds cores; each fullmesh peer needs a dedicated core");
    (void)row_bytes_for_dtype(cfg.dtype, cfg.hidden);
}

// Symmetric 1-factorization round index in [0, n-2] for unordered pair {u, v} in K_n (even n >= 2).
inline uint32_t berger_matching_round(uint32_t u, uint32_t v, uint32_t n) {
    if (u == v || n < 2 || (n & 1U) != 0)
        throw std::invalid_argument("berger_matching_round requires distinct vertices and even n >= 2");
    if (u == n - 1U)
        return v;
    if (v == n - 1U)
        return u;
    const uint32_t mod = n - 1U; // odd
    const uint32_t sum = (u + v) % mod;
    return (sum & 1U) == 0 ? (sum / 2U) : ((sum + mod) / 2U);
}

// Symmetric edge selection for the final partial group when num_jetties % num_peers != 0.
inline bool select_extra_clos_edge(const HostTopology& topo, uint32_t rank_idx,
                                   uint32_t peer_idx, uint32_t extra_channels) {
    if (extra_channels == 0)
        return false;

    if (topo.single_node_clos_mode) {
        const uint32_t n = topo.num_ranks;
        if ((n & 1U) == 0) {
            return berger_matching_round(rank_idx, peer_idx, n) < extra_channels;
        }
        if ((extra_channels & 1U) != 0)
            throw std::invalid_argument("odd single-node world requires even extra_channels");
        const uint32_t dist = (peer_idx + n - rank_idx) % n;
        return std::min(dist, n - dist) <= extra_channels / 2U;
    }

    const uint32_t H = topo.num_hosts;
    const uint32_t R = topo.ranks_per_host;
    const uint32_t h_a = topo.host_idx_of_rank[rank_idx];
    const uint32_t h_b = topo.host_idx_of_rank[peer_idx];
    const uint32_t s_a = topo.local_slot_of_rank[rank_idx];
    const uint32_t s_b = topo.local_slot_of_rank[peer_idx];
    if (h_a == h_b)
        return false;

    const uint32_t slot_matching = (s_a + s_b) % R;
    if ((H & 1U) == 0) {
        const uint32_t host_round = berger_matching_round(h_a, h_b, H);
        const uint32_t global_matching = host_round * R + slot_matching;
        return global_matching < extra_channels;
    }

    // Odd host count: decompose K_H into (H-1)/2 symmetric 2-factors (distance d = 1..(H-1)/2).
    if ((extra_channels & 1U) != 0)
        throw std::invalid_argument("odd host count requires even extra_channels");
    const uint32_t h_dist = (h_b + H - h_a) % H;
    const uint32_t ring_idx = std::min(h_dist, H - h_dist) - 1U; // 0 .. (H-3)/2
    const uint32_t pair_matching = ring_idx * R + slot_matching;
    return pair_matching < (extra_channels / 2U);
}

struct PlannedChannel {
    uint32_t peer_rank = 0;
    uint32_t group_idx = 0;
    bool is_server = false;
    uint32_t server_rank = 0;
    uint32_t client_local_slot = 0; // Used by FullMesh to index server's per-peer listen port
    uint32_t fullmesh_core = UINT32_MAX;
    std::string channel_name;
};

struct ClosPlanePlan {
    uint32_t num_jetties = 0;
    uint32_t num_peers = 0;
    uint32_t num_channels = 0;
    std::vector<PlannedChannel> channels;
    // owner_channel_indices[lane * cores + core] -> index in channels (size == num_jetties)
    std::vector<uint32_t> owner_channel_indices;
    // peer_channel_indices[peer_rank] -> index in channels (UINT32_MAX if not a peer on this plane)
    std::vector<uint32_t> peer_channel_indices;
};

inline ClosPlanePlan build_clos_channel_plan(const HostTopology& topo, uint32_t rank_idx,
                                             uint32_t num_jetties, char plane_code,
                                             const std::string& buffer_tag) {
    ClosPlanePlan plan{};
    plan.num_jetties = num_jetties;
    plan.peer_channel_indices.assign(topo.num_ranks, UINT32_MAX);
    if (num_jetties == 0)
        return plan;

    const uint32_t num_peers = static_cast<uint32_t>(topo.cross_node_peers.size());
    if (num_peers == 0)
        throw std::invalid_argument("build_clos_channel_plan called with no cross-node peers");

    const uint32_t num_channels = std::max(num_jetties, num_peers);
    const uint32_t extra = num_channels % num_peers;
    const uint32_t num_groups = (num_channels + num_peers - 1U) / num_peers;

    plan.num_peers = num_peers;
    plan.num_channels = num_channels;
    plan.channels.reserve(num_channels);

    for (uint32_t group_idx = 0; group_idx < num_groups; ++group_idx) {
        for (uint32_t peer_slot = 0; peer_slot < num_peers; ++peer_slot) {
            const uint32_t peer_idx = topo.cross_node_peers[peer_slot];
            if (group_idx + 1U == num_groups && extra != 0) {
                if (!select_extra_clos_edge(topo, rank_idx, peer_idx, extra))
                    continue;
            }
            const uint32_t lo = std::min(rank_idx, peer_idx);
            const uint32_t hi = std::max(rank_idx, peer_idx);
            std::string name = buffer_tag + "/" + std::string(1, plane_code) + "/" +
                               std::to_string(lo) + "-" + std::to_string(hi) + "/" +
                               std::to_string(group_idx);
            if (name.size() > kMaxChannelNameBytes)
                throw std::runtime_error("Hcomm channel name exceeds safe limit: " + name);

            const uint32_t chan_idx = static_cast<uint32_t>(plan.channels.size());
            plan.channels.push_back(PlannedChannel{
                peer_idx,
                group_idx,
                rank_idx < peer_idx,
                lo,
                topo.local_slot_of_rank[hi],
                UINT32_MAX,
                std::move(name),
            });
            if (group_idx == 0)
                plan.peer_channel_indices[peer_idx] = chan_idx;
        }
    }

    if (plan.channels.size() != num_channels) {
        throw std::logic_error("CLOS channel plan count mismatch: got " +
                               std::to_string(plan.channels.size()) + ", expected " +
                               std::to_string(num_channels));
    }

    plan.owner_channel_indices.resize(num_jetties);
    for (uint32_t i = 0; i < num_jetties; ++i)
        plan.owner_channel_indices[i] = i;

    return plan;
}

struct FullmeshPlanePlan {
    uint32_t num_peers = 0;
    std::vector<PlannedChannel> channels;     // size == num_peers, channels[core] owns intra_node_peers[core]
    std::vector<uint32_t> core_of_peer_rank;  // [num_ranks], UINT32_MAX if not intra-node
    std::vector<uint32_t> peer_rank_of_core;  // [cores], UINT32_MAX if core has no fullmesh peer
};

inline FullmeshPlanePlan build_fullmesh_channel_plan(const HostTopology& topo, uint32_t rank_idx,
                                                     uint32_t cores, const std::string& buffer_tag) {
    FullmeshPlanePlan plan{};
    plan.core_of_peer_rank.assign(topo.num_ranks, UINT32_MAX);
    plan.peer_rank_of_core.assign(cores, UINT32_MAX);
    if (topo.single_node_clos_mode || topo.intra_node_peers.empty())
        return plan;

    if (topo.intra_node_peers.size() > cores)
        throw std::invalid_argument("intra_node_peers exceeds cores");

    plan.num_peers = static_cast<uint32_t>(topo.intra_node_peers.size());
    plan.channels.reserve(plan.num_peers);

    for (uint32_t core = 0; core < plan.num_peers; ++core) {
        const uint32_t peer_idx = topo.intra_node_peers[core];
        const uint32_t lo = std::min(rank_idx, peer_idx);
        const uint32_t hi = std::max(rank_idx, peer_idx);
        std::string name = buffer_tag + "/f/" + std::to_string(lo) + "-" + std::to_string(hi);
        if (name.size() > kMaxChannelNameBytes)
            throw std::runtime_error("FullMesh channel name exceeds safe limit: " + name);

        plan.channels.push_back(PlannedChannel{
            peer_idx,
            0,
            rank_idx < peer_idx,
            lo,
            topo.local_slot_of_rank[hi],
            core,
            std::move(name),
        });
        plan.core_of_peer_rank[peer_idx] = core;
        plan.peer_rank_of_core[core] = peer_idx;
    }
    return plan;
}

// Device-visible header uploaded to HBM at the start of device_topology.
// Every array offset is 8-byte aligned and measured in bytes from the start of the header.
struct alignas(8) DeviceTopologyHeader {
    uint32_t magic = kDeviceTopologyMagic;
    uint32_t version = kDeviceTopologyVersion;
    uint32_t rank_idx = 0;
    uint32_t num_ranks = 0;
    uint32_t cores = kDefaultCores;
    uint32_t six_port_groups = 0;
    uint32_t two_port_groups = 0;
    uint32_t fullmesh_peers = 0;
    uint32_t dtype = 0;
    uint32_t hidden = 0;
    uint32_t row_bytes = 0;
    uint32_t slots = 1;
    uint64_t arena_base = 0;
    uint64_t arena_bytes = 0;
    uint64_t local_stride_bytes = 0;
    uint64_t remote_offset_bytes = 0;
    uint32_t six_owners_offset = 0;   // uint64_t[six_port_groups * cores]
    uint32_t six_peers_offset = 0;    // uint64_t[num_ranks]
    uint32_t two_owners_offset = 0;   // uint64_t[two_port_groups * cores]
    uint32_t two_peers_offset = 0;    // uint64_t[num_ranks]
    uint32_t fm_owners_offset = 0;    // uint64_t[cores]
    uint32_t fm_peers_offset = 0;     // uint64_t[num_ranks]
    uint32_t fm_peer_rank_offset = 0; // uint32_t[cores]
    uint32_t total_table_bytes = 0;
};
static_assert(sizeof(DeviceTopologyHeader) == 112);

inline std::vector<uint8_t> pack_device_topology(
    const ConnectConfig& cfg,
    const ArenaLayout& arena,
    uint64_t arena_base,
    const std::vector<uint64_t>& six_owners,
    const std::vector<uint64_t>& six_peers,
    const std::vector<uint64_t>& two_owners,
    const std::vector<uint64_t>& two_peers,
    const std::vector<uint64_t>& fm_owners,
    const std::vector<uint64_t>& fm_peers,
    const std::vector<uint32_t>& fm_peer_ranks,
    uint32_t fullmesh_peers) {

    if (six_owners.size() != cfg.six_port_jetties())
        throw std::invalid_argument("six_owners size mismatch");
    if (two_owners.size() != cfg.two_port_jetties())
        throw std::invalid_argument("two_owners size mismatch");
    if (six_peers.size() != cfg.num_ranks || two_peers.size() != cfg.num_ranks ||
        fm_peers.size() != cfg.num_ranks)
        throw std::invalid_argument("peer handle table size mismatch");
    if (fm_owners.size() != cfg.cores || fm_peer_ranks.size() != cfg.cores)
        throw std::invalid_argument("fullmesh core table size mismatch");

    // Verify every non-zero owner ChannelHandle across ALL planes is globally unique!
    std::set<uint64_t> unique_owners;
    auto check_owners = [&](const std::vector<uint64_t>& handles, bool allow_zero, const char* label) {
        for (uint64_t h : handles) {
            if (h == 0) {
                if (!allow_zero)
                    throw std::runtime_error(std::string("null owner ChannelHandle in ") + label);
                continue;
            }
            if (!unique_owners.insert(h).second)
                throw std::runtime_error(std::string("duplicate owner ChannelHandle across planes in ") + label);
        }
    };
    check_owners(six_owners, false, "six_port");
    check_owners(two_owners, false, "two_port");
    check_owners(fm_owners, true, "fullmesh");

    DeviceTopologyHeader hdr{};
    hdr.rank_idx = cfg.rank_idx;
    hdr.num_ranks = cfg.num_ranks;
    hdr.cores = cfg.cores;
    hdr.six_port_groups = cfg.six_port_groups;
    hdr.two_port_groups = cfg.two_port_groups;
    hdr.fullmesh_peers = fullmesh_peers;
    hdr.dtype = static_cast<uint32_t>(cfg.dtype);
    hdr.hidden = cfg.hidden;
    hdr.row_bytes = arena.row_bytes;
    hdr.slots = arena.slots;
    hdr.arena_base = arena_base;
    hdr.arena_bytes = arena.total_bytes;
    hdr.local_stride_bytes = arena.local_stride_bytes;
    hdr.remote_offset_bytes = arena.remote_offset_bytes;

    std::vector<uint8_t> blob(sizeof(DeviceTopologyHeader), 0);
    auto append_aligned = [&](const void* src, size_t bytes) -> uint32_t {
        const size_t aligned = (blob.size() + 7U) & ~size_t{7U};
        blob.resize(aligned, 0);
        const uint32_t offset = static_cast<uint32_t>(blob.size());
        if (bytes > 0) {
            blob.resize(offset + bytes);
            std::memcpy(blob.data() + offset, src, bytes);
        }
        return offset;
    };

    hdr.six_owners_offset = append_aligned(six_owners.data(), six_owners.size() * sizeof(uint64_t));
    hdr.six_peers_offset = append_aligned(six_peers.data(), six_peers.size() * sizeof(uint64_t));
    hdr.two_owners_offset = append_aligned(two_owners.data(), two_owners.size() * sizeof(uint64_t));
    hdr.two_peers_offset = append_aligned(two_peers.data(), two_peers.size() * sizeof(uint64_t));
    hdr.fm_owners_offset = append_aligned(fm_owners.data(), fm_owners.size() * sizeof(uint64_t));
    hdr.fm_peers_offset = append_aligned(fm_peers.data(), fm_peers.size() * sizeof(uint64_t));
    hdr.fm_peer_rank_offset = append_aligned(fm_peer_ranks.data(), fm_peer_ranks.size() * sizeof(uint32_t));
    const size_t final_aligned = (blob.size() + 7U) & ~size_t{7U};
    blob.resize(final_aligned, 0);
    hdr.total_table_bytes = static_cast<uint32_t>(blob.size());

    std::memcpy(blob.data(), &hdr, sizeof(hdr));
    return blob;
}

} // namespace deep_gemm::urma_bench
