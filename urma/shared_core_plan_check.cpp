/* Copyright (c) 2026 TileXR Project.
 * CPU展开共核和分核的路由，比较每行的源、目标、字节及后端，检查共核owner未变。
 */
#include "host/plan.h"
#include <algorithm>
#include <iostream>
#include <map>
#include <stdexcept>
#include <tuple>
#include <vector>
using namespace UrmaBench;
using Row=std::tuple<uint32_t,uint32_t,uint32_t,uint32_t,uint32_t,uint32_t,bool>;
int main(int argc,char **argv)
{
    bool shared=argc>1;
    for (uint32_t bs:{32U,64U,128U,256U,512U,1024U})
    for (uint32_t width:{5120U,5280U,10240U})
    for (uint32_t pct:{0U,20U,40U,60U,80U,100U})
    for (uint32_t rank=0;rank<64;++rank) {
        if(rank && !(bs==256 && width==10240 && pct==40))continue;
        Config c;c.bs=bs;c.pack=1;c.batch=8;c.six=16;c.two=8;c.plane=Plane::Mixed;c.peerScope=true;
        c.traffic=Traffic::DispatchWrite;c.rankCount=64;c.payloadRowBytes=width;c.allTraffic=true;
        c.meshMem=pct==100;c.meshMemPct=pct==100?0:pct;
        auto p=MakePlan(c,rank);std::vector<Row> rows;
        std::map<uint32_t,std::tuple<uint32_t,bool>> original;
        if(shared) {
            Config ref=c;ref.meshMem=false;ref.meshMemPct=0;auto baseline=MakePlan(ref,rank);
            if(p.queues.size()!=62)throw std::runtime_error("共核任务表不是31对");
            for(size_t i=0;i<31;++i) {
                const auto &u=p.queues[i],&m=p.queues[i+31];
                if(u.memory||!m.memory||u.qp!=m.qp||u.fullmesh!=m.fullmesh)
                    throw std::runtime_error("URMA/MEM配对错误");
                for(auto &v:baseline.queues[i].packets)for(uint32_t j=0;j<v.count;++j)
                    original[v.localRow+j]={u.qp,u.fullmesh};
            }
        }
        for(const auto &q:p.queues)for(const auto &v:q.packets)for(uint32_t i=0;i<v.count;++i) {
            if(shared && original.at(v.localRow+i)!=std::make_tuple(q.qp,q.fullmesh))
                throw std::runtime_error("共核owner发生变化");
            uint32_t bytes=v.bytes?v.bytes:width;
            rows.emplace_back(v.peer,v.stage,v.localRow+i,v.remoteRow+i,v.byteOffset,bytes,q.memory);
        }
        std::sort(rows.begin(),rows.end());
        if(std::adjacent_find(rows.begin(),rows.end())!=rows.end())throw std::runtime_error("路由重复");
        uint64_t hash=1469598103934665603ULL;
        for(const auto &row:rows)std::apply([&](auto...values){((hash=(hash^uint64_t(values))*1099511628211ULL),...);},row);
        std::cout<<bs<<','<<width<<','<<pct<<','<<rank<<','<<rows.size()<<','<<hash<<'\n';
    }
}
