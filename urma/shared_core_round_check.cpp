/* Copyright (c) 2026 TileXR Project.
 * 用CPU虚拟地址核对配对任务表、空队列、CQ计数与URMA/MEM不同的远端地址来源。
 */
#include "host/round.h"
#include <cstring>
#include <iostream>
#include <stdexcept>
using namespace UrmaBench;
int main()
{
    unsigned checks=0;
    for(uint32_t bs:{32U,256U,1024U})for(uint32_t width:{5120U,5280U,10240U})
    for(uint32_t pct:{0U,20U,40U,60U,80U,100U})for(bool grouped:{false,true}) {
        Config c;c.bs=bs;c.pack=1;c.batch=8;c.six=16;c.two=8;c.plane=Plane::Mixed;c.peerScope=true;
        c.traffic=Traffic::DispatchWrite;c.rankCount=64;c.payloadRowBytes=width;c.allTraffic=true;
        c.meshMem=pct==100;c.meshMemPct=pct==100?0:pct;c.grouped32p=grouped;
        auto p=MakePlan(c,0);std::vector<HardwareQueue> hardware(p.queues.size());
        for(size_t i=0;i<hardware.size();++i) {
            auto &h=hardware[i];h.sqDepth=4096;h.sq.bufAddr=0x100000+i*0x100000;
            h.cq.depth=4096;h.cq.baseBkShift=6;h.head=4090;h.tail=4090;
            for(uint32_t peer=0;peer<64;++peer)
                h.peers[peer].base=(p.queues[i].memory?0xB00000000ULL:0x900000000ULL)+peer*0x10000000ULL;
        }
        const uint64_t local=0x1000000000ULL,remoteOffset=0x100000;
        auto r=PrepareRound(c,p,hardware,local,remoteOffset,false,true,false,1);
        unsigned phases=grouped?2:1;
        if(r.queues.size()!=62*phases)throw std::runtime_error("配对ABI数量错误");
        for(size_t i=0;i<p.queues.size();++i)for(unsigned phase=0;phase<phases;++phase) {
            auto &qp=p.queues[i];auto &q=r.queues[i*phases+phase];
            size_t begin=phase?qp.sameGroupPackets:0;
            size_t end=grouped&&!phase?qp.sameGroupPackets:qp.packets.size();
            if(qp.memory) {
                if(q.memCount!=end-begin||q.batches||q.cqeCount)throw std::runtime_error("MEM描述符混入URMA任务");
                for(size_t j=begin;j<end;++j) {
                    MeshTask task{};std::memcpy(&task,reinterpret_cast<const uint8_t*>(r.columns.data())+q.memOffset+(j-begin)*sizeof(task),sizeof(task));
                    auto &v=qp.packets[j];uint64_t expected=hardware[i].peers[v.peer].base+remoteOffset+uint64_t(v.remoteRow)*width;
                    if(task.src!=local+uint64_t(v.localRow)*width||task.dst!=expected||task.bytes!=width)
                        throw std::runtime_error("MEM源目标或字节错误");
                }
            } else {
                if(q.memCount||q.cqeCount!=end-begin)throw std::runtime_error("URMA完成数错误");
                size_t packet=begin;
                for(uint32_t b=0;b<q.batches;++b) {
                    auto &batch=r.batches[q.firstBatch+b];auto *column=r.columns.data()+batch.columnsOffset/4;
                    if(batch.columnsOffset%32)throw std::runtime_error("WQE元数据未对齐");
                    for(uint32_t j=0;j<batch.count;++j,++packet) {
                        auto &v=qp.packets[packet];
                        uint64_t dst=column[RemoteLo*batch.pitch+j]|uint64_t(column[RemoteHi*batch.pitch+j])<<32;
                        if(dst!=hardware[i].peers[v.peer].base+remoteOffset+uint64_t(v.remoteRow)*width)
                            throw std::runtime_error("URMA误用了IPC地址");
                    }
                }
                if(packet!=end)throw std::runtime_error("URMA漏发路由");
            }
        }
        ++checks;
    }
    std::cout<<"round_checks="<<checks<<" PASS\n";
}
