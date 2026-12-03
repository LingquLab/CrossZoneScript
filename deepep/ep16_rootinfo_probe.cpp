// Read the real RootInfo and resolve both approved groups without device initialization.
#include "udma/tilexr_udma_root_info.h"
#include <iostream>
#include <set>
int main(){
 TileXR::UDMARootInfo root;std::vector<TileXR::UDMATopologyEdge> edges;std::string error;
 if(!TileXR::LoadUDMARootInfoFromPath("/etc/new_hccl_rootinfo.json",root,&error)||
    !TileXR::LoadUDMATopologyFromPath(root.topoPath,edges,&error)){std::cerr<<error<<'\n';return 1;}
 for(unsigned device=0;device<16;++device){unsigned local;
  if(!TileXR::ResolveUDMALocalId(root,device,local)||root.eidByLocalId.at(local).size()!=8U||
     root.portToEidByLocalId.at(local).count("d2h"))return 2;
 }
 for(unsigned r=0;r<4;++r){std::set<unsigned> selected;
  for(unsigned p=0;p<4;++p)if(p!=r){unsigned eid;
   if(!TileXR::ResolveUDMATopologyEid(root,edges,r,p,eid))return 3;selected.insert(eid);}
  if(selected.size()!=3U)return 4;
 }
 for(unsigned device:{0U,4U,8U,12U}){unsigned eid;
  if(!TileXR::ResolveUDMAPortCountEid(root,device,4,eid,true))return 5;}
 std::cout<<"real_rootinfo_pass devices=16 network_eids_per_device=8 direct_peers_resolved=12 aggregate_devices_resolved=4\n";
}
