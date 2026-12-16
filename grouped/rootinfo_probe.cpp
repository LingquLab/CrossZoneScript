/*
 * Copyright (c) 2026 TileXR Project.
 * 用真实RootInfo解析实现读取外部fixture，导出EID数量与端口索引供独立验收断言。
 */
#include "udma/tilexr_udma_root_info.h"
#include <iostream>
int main(int argc,char**argv) {
 if(argc!=2) return 3;
 TileXR::UDMARootInfo r;std::string error;
 bool ok=TileXR::LoadUDMARootInfoFromPath(argv[1],r,&error);
 std::cout<<ok<<" "<<r.eidCount<<" "<<r.deviceToLocalId.size()<<std::endl;
 for(const auto& d:r.portToEidByLocalId) for(const auto&p:d.second)
  std::cout<<d.first<<" "<<p.first<<" "<<p.second<<std::endl;
 if(!ok) {std::cerr<<error<<std::endl;return 2;}
 return 0;
}
