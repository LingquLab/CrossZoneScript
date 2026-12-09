/* Copyright (c) 2026 TileXR Project.
 * 在CPU展开固定MEM用例全部rank的任务；核对路由、字节、阶段边界和32核负载。
 */
#include "host/plan.h"
#include <algorithm>
#include <array>
#include <cstdint>
#include <iostream>
#include <set>
#include <stdexcept>
#include <tuple>
#include <vector>
using namespace UrmaBench;
using Row = std::tuple<uint32_t, uint32_t, uint32_t, uint32_t, uint32_t, uint32_t, uint32_t, bool>;
int main(int argc, char **argv)
{
    const bool revised = argc > 1;
    uint64_t cases = 0;
    for (uint32_t world : {32U, 64U}) for (uint32_t bs : {32U, 256U})
    for (uint32_t width : {5120U, 5280U, 10240U}) for (uint32_t mode = 0; mode < 9; ++mode) {
        Config c;
        c.rankCount = world; c.bs = bs; c.payloadRowBytes = width;
        c.traffic = Traffic::DispatchWrite; c.plane = Plane::Mixed;
        c.pack = 1; c.batch = 8; c.six = 16; c.two = 8; c.peerScope = true;
        c.allTraffic = mode != 0;
        c.meshMem = mode <= 2;
        c.grouped32p = world == 64 && mode == 2;
        if (mode >= 3 && mode <= 6) c.meshMemPct = (mode - 2) * 20;
        if (mode >= 7) c.meshPacketBytes = mode == 7 ? 4096 : 8192;
        for (uint32_t rank = 0; rank < world; ++rank) {
            if (rank && !(world == 64 && bs == 256 && width == 10240 && mode == 1)) continue;
            auto p = MakePlan(c, rank);
            std::vector<Row> rows;
            std::vector<uint32_t> loads;
            for (auto &q : p.queues) {
                const bool memory = q.memory || (c.meshMem && q.fullmesh);
                uint32_t load = 0;
                if (c.grouped32p) for (size_t j = 0; j < q.packets.size(); ++j) {
                    bool same = q.packets[j].peer / 32 == rank / 32;
                    if (same != (j < q.sameGroupPackets)) throw std::runtime_error("阶段边界错误");
                }
                for (auto &packet : q.packets) for (uint32_t i = 0; i < packet.count; ++i) {
                    uint32_t bytes = packet.bytes ? packet.bytes : width;
                    if (bytes % 32 || bytes > 11 * 1024 || packet.byteOffset + bytes > width)
                        throw std::runtime_error("MEM对齐或范围错误");
                    rows.emplace_back(rank, packet.peer, packet.stage, packet.localRow + i,
                        packet.remoteRow + i, packet.byteOffset, bytes, memory);
                    ++load;
                }
                if (q.memory) loads.push_back(load);
            }
            if (revised) {
                if (loads.size() != 32) throw std::runtime_error("MEM worker数错误");
                auto bounds = std::minmax_element(loads.begin(), loads.end());
                if (*bounds.second - *bounds.first > 1) throw std::runtime_error("MEM分配不均衡");
            }
            std::sort(rows.begin(), rows.end());
            if (std::adjacent_find(rows.begin(), rows.end()) != rows.end()) throw std::runtime_error("任务重复");
            uint64_t hash = 1469598103934665603ULL;
            for (const auto &row : rows) std::apply([&](auto... values) {
                ((hash = (hash ^ uint64_t(values)) * 1099511628211ULL), ...);
            }, row);
            // 两个二进制的输出逐字节比较，worker编号不参与路由摘要。
            std::cout << world << ',' << bs << ',' << width << ',' << mode << ',' << rank
                      << ',' << rows.size() << ',' << hash << '\n';
            ++cases;
        }
    }
    return cases ? 0 : 1;
}
