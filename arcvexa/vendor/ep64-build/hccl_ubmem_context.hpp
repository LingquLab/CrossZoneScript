#pragma once

#include <algorithm>
#include <cstdint>
#include <cstring>
#include <string>
#include <utility>
#include <vector>

#include <hccl/hccl_channel.h>
#include <hccl/hccl_comm.h>
#include <hccl/hccl_rank_graph.h>
#include <hccl/hccl_res.h>

#include <deep_ep/common/exception.hpp>
#include "../../comm/process_group.hpp"

namespace deep_ep {

// 草案：使用公开 HCCL 接口管理 UB_MEM 映射，不改变设备端数据结构或算子内核。
class HcclUbMemContext {
public:
    std::vector<uint64_t> peer_ptrs;

    HcclUbMemContext(const comm::ProcessGroup& group, int rank, int world, int scaleup_ranks,
                     void* buffer, int64_t bytes, const std::string& tag, int timeout_seconds)
        : rank_(rank), world_(world) {
        EP_HOST_ASSERT(group != nullptr and group->getRank() == rank and group->getSize() == world);
        EP_HOST_ASSERT(scaleup_ranks > 1 and world % scaleup_ranks == 0 and buffer != nullptr and bytes > 0);
        peer_ptrs.resize(scaleup_ranks, 0);
        peer_ptrs[rank % scaleup_ranks] = reinterpret_cast<uint64_t>(buffer);

        struct Bootstrap {
            int status;
            HcclRootInfo root;
        } local{};
        if (rank == 0)
            local.status = static_cast<int>(HcclGetRootInfo(&local.root));
        const auto roots = comm::all_gather_fixed(group, local, timeout_seconds);
        HCOMM_CHECK(roots.front().status);
        HCOMM_CHECK(HcclCommInitRootInfo(static_cast<uint32_t>(world), &roots.front().root,
                                       static_cast<uint32_t>(rank), &owner_.handle));

        CommMem memory{};
        memory.type = COMM_MEM_TYPE_DEVICE;
        memory.addr = buffer;
        memory.size = static_cast<uint64_t>(bytes);
        HcclMemHandle registration = nullptr;
        HCOMM_CHECK(HcclCommMemReg(owner_.handle, tag.c_str(), &memory, &registration));

        const auto layers = get_layers();
        const auto block_start = rank - rank % scaleup_ranks;
        std::vector<uint32_t> peers;
        std::vector<HcclChannelDesc> descriptors(scaleup_ranks - 1);
        HCOMM_CHECK(HcclChannelDescInit(descriptors.data(), static_cast<uint32_t>(descriptors.size())));
        for (int peer = block_start; peer < block_start + scaleup_ranks; ++peer) {
            if (peer == rank)
                continue;
            const auto link = get_link(static_cast<uint32_t>(peer), layers);
            auto& descriptor = descriptors[peers.size()];
            descriptor.remoteRank = static_cast<uint32_t>(peer);
            descriptor.channelProtocol = COMM_PROTOCOL_UB_MEM;
            descriptor.localEndpoint = rank < peer ? link.srcEndpointDesc : link.dstEndpointDesc;
            descriptor.remoteEndpoint = rank < peer ? link.dstEndpointDesc : link.srcEndpointDesc;
            descriptor.memHandles = &registration;
            descriptor.memHandleNum = 1;
            peers.push_back(static_cast<uint32_t>(peer));
        }
        std::vector<ChannelHandle> channels(peers.size());
        HCOMM_CHECK(HcclChannelAcquire(owner_.handle, COMM_ENGINE_AIV, descriptors.data(),
                                      static_cast<uint32_t>(descriptors.size()), channels.data()));
        for (size_t index = 0; index < channels.size(); ++index) {
            uint32_t count = 0;
            CommMem* memories = nullptr;
            char** tags = nullptr;
            HCOMM_CHECK(HcclChannelGetRemoteMems(owner_.handle, channels[index], &count, &memories, &tags));
            EP_HOST_ASSERT(count > 0 and memories != nullptr and tags != nullptr);
            uint64_t pointer = 0;
            uint32_t matches = 0;
            for (uint32_t i = 0; i < count; ++i) {
                if (tags[i] != nullptr and tag == tags[i] and memories[i].size == static_cast<uint64_t>(bytes)) {
                    pointer = reinterpret_cast<uint64_t>(memories[i].addr);
                    ++matches;
                }
            }
            EP_HOST_ASSERT(matches == 1 and pointer != 0);
            peer_ptrs[peers[index] % scaleup_ranks] = pointer;
        }
    }

    // AIV channel 随专用通信域销毁；调用者必须先停止使用 peer_ptrs，再释放 buffer。
    HcclResult close() noexcept { return owner_.close(); }

private:
    struct Owner {
        HcclComm handle = nullptr;
        Owner() = default;
        Owner(const Owner&) = delete;
        Owner& operator=(const Owner&) = delete;
        HcclResult close() noexcept {
            const auto handle_to_close = std::exchange(handle, nullptr);
            return handle_to_close != nullptr ? HcclCommDestroy(handle_to_close) : HCCL_SUCCESS;
        }
        ~Owner() noexcept { (void)close(); }
    };
    struct Layer {
        uint32_t id;
        std::vector<bool> members;
    };
    int rank_;
    int world_;
    Owner owner_;

    std::vector<Layer> get_layers() const {
        uint32_t* ids = nullptr;
        uint32_t count = 0;
        HCOMM_CHECK(HcclRankGraphGetLayers(owner_.handle, &ids, &count));
        EP_HOST_ASSERT(count > 0 and ids != nullptr);
        std::vector<uint32_t> copied_ids(ids, ids + count);
        std::sort(copied_ids.begin(), copied_ids.end());
        std::vector<Layer> layers;
        for (const auto id: copied_ids) {
            uint32_t* ranks = nullptr;
            uint32_t rank_count = 0;
            HCOMM_CHECK(HcclRankGraphGetRanksByLayer(owner_.handle, id, &ranks, &rank_count));
            EP_HOST_ASSERT(rank_count > 0 and rank_count <= static_cast<uint32_t>(world_) and ranks != nullptr);
            Layer layer{id, std::vector<bool>(world_, false)};
            for (uint32_t i = 0; i < rank_count; ++i) {
                EP_HOST_ASSERT(ranks[i] < static_cast<uint32_t>(world_));
                layer.members[ranks[i]] = true;
            }
            layers.push_back(std::move(layer));
        }
        return layers;
    }

    CommLink get_link(uint32_t peer, const std::vector<Layer>& layers) const {
        for (const auto& layer: layers) {
            if (not layer.members[peer])
                continue;
            CommLink* links = nullptr;
            uint32_t count = 0;
            HCOMM_CHECK(HcclRankGraphGetLinks(owner_.handle, layer.id, std::min<uint32_t>(rank_, peer),
                                            std::max<uint32_t>(rank_, peer), &links, &count));
            EP_HOST_ASSERT(count == 0 or links != nullptr);
            for (uint32_t i = 0; i < count; ++i) {
                if (links[i].linkAttr.linkProtocol != COMM_PROTOCOL_UB_MEM)
                    continue;
                EP_HOST_ASSERT(links[i].srcEndpointDesc.protocol == COMM_PROTOCOL_UB_MEM and
                               links[i].dstEndpointDesc.protocol == COMM_PROTOCOL_UB_MEM and
                               links[i].srcEndpointDesc.loc.locType == ENDPOINT_LOC_TYPE_DEVICE and
                               links[i].dstEndpointDesc.loc.locType == ENDPOINT_LOC_TYPE_DEVICE);
                return links[i];
            }
        }
        EP_HOST_UNREACHABLE("no UB_MEM link in the selected scale-up block");
    }
};

} // namespace deep_ep
