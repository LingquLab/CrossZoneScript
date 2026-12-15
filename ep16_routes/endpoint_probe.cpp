#include <cstdint>
#include <hccl/hccl.h>
#include <hccl/hccl_comm.h>
#include <hccl/hccl_rank_graph.h>

struct LinkRecord {
    uint32_t rank, peer, link_index, first_ubmem, layer, hop;
    uint32_t src_bw, src_die, dst_bw, dst_die;
    int32_t src_bw_rc, src_die_rc, dst_bw_rc, dst_die_rc;
};
extern "C" int ep16_read_links(const char* name, uint32_t rank, uint32_t world,
                               LinkRecord* out, uint32_t capacity) {
    HcclComm comm = nullptr;
    auto rc = HcclCommGetHandleWithName(name, &comm);
    if (rc != HCCL_SUCCESS) return -1000 - static_cast<int>(rc);
    uint32_t* layers = nullptr, count = 0;
    rc = HcclRankGraphGetLayers(comm, &layers, &count);
    if (rc != HCCL_SUCCESS || count < 2) return -2000 - static_cast<int>(rc);
    uint32_t written = 0;
    for (uint32_t peer = 0; peer < world; ++peer) {
        if (rank / 8 == peer / 8) continue;
        CommLink* links = nullptr;
        uint32_t num_links = 0;
        rc = HcclRankGraphGetLinks(comm, layers[1], rank, peer, &links, &num_links);
        if (rc != HCCL_SUCCESS) return -3000 - static_cast<int>(rc);
        bool first = true;
        for (uint32_t i = 0; i < num_links; ++i) {
            if (links[i].linkAttr.linkProtocol != COMM_PROTOCOL_UB_MEM) continue;
            if (written == capacity) return -4000;
            auto& r = out[written++];
            r = {};
            r.rank = rank; r.peer = peer; r.link_index = i;
            r.first_ubmem = first; r.layer = layers[1]; r.hop = links[i].linkAttr.hop;
            first = false;
            r.src_bw_rc = HcclRankGraphGetEndpointInfo(comm, rank, &links[i].srcEndpointDesc,
                ENDPOINT_ATTR_BW_COEFF, sizeof(r.src_bw), &r.src_bw);
            r.src_die_rc = HcclRankGraphGetEndpointInfo(comm, rank, &links[i].srcEndpointDesc,
                ENDPOINT_ATTR_DIE_ID, sizeof(r.src_die), &r.src_die);
            r.dst_bw_rc = HcclRankGraphGetEndpointInfo(comm, peer, &links[i].dstEndpointDesc,
                ENDPOINT_ATTR_BW_COEFF, sizeof(r.dst_bw), &r.dst_bw);
            r.dst_die_rc = HcclRankGraphGetEndpointInfo(comm, peer, &links[i].dstEndpointDesc,
                ENDPOINT_ATTR_DIE_ID, sizeof(r.dst_die), &r.dst_die);
        }
    }
    return static_cast<int>(written);
}
