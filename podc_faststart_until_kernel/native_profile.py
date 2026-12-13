"""Read existing native v11 observations; never infer untimed packing duration."""
from collections import defaultdict
from profile_analysis import union

def fixed_sample(leading,boundaries,fast):
 origin=min(int(r[0]) for r in leading if int(r[0])>0);metadata=[];fast_rows=[]
 for core in range(32):
  lane=leading[core*3+1];cuts=[int(lane[2]),*map(int,boundaries[core]),int(lane[3])]
  assert all(a<=b for a,b in zip(cuts,cuts[1:])),(core,cuts)
  parts=[(b-a)/1000 for a,b in zip(cuts,cuts[1:])]
  metadata.append([core,(cuts[-1]-cuts[0])/1000,*parts])
  stamps=fast[core][:4];counts=list(map(int,fast[core][4:]))
  fast_rows.append([core,*[(int(t)-origin)/1000 if int(t)>0 else None for t in stamps],*counts])
 return dict(origin_cycle=origin,metadata=metadata,fast=fast_rows)

def trace_details(events,fixed):
 kernels=[e for e in events if e[3]=='KERNEL_TIMING'];origin=min(e[5] for e in kernels)
 combines=[e for e in events if e[3] in ('AIV_COMBINE_ISSUE','AIV_REDUCE_ISSUE')];syncs=[e for e in events if e[3]=='AIV_OUTPUT_SYNC']
 window=dict(start_us=(min(e[5] for e in combines)-origin)/1000,end_us=(max(e[6] for e in syncs)-origin)/1000) if combines and syncs else None
 if window:window['duration_us']=window['end_us']-window['start_us']
 fast=[]
 for raw in fixed['fast']:
  core,ready,release,begin,end,packets,rows,bytes_=raw
  contained=[e for e in events if e[1]==core and e[2]=='AIV1' and e[3]=='AIV_DISPATCH_ISSUE' and begin is not None and begin<=(e[5]-origin)/1000<=(e[6]-origin)/1000<=end]
  item=dict(core=core,routes_ready_us=ready,metadata_release_us=release,first_packet_begin_us=begin,first_packet_end_us=end,first_packet_composite_us=end-begin if begin is not None and end is not None else None,fast_packets=packets,fast_rows=rows,fast_payload_bytes=bytes_,pure_packet_packing_us=None)
  item['contained_wqe_issues']=[dict(start_us=(e[5]-origin)/1000,end_us=(e[6]-origin)/1000,duration_us=(e[6]-e[5])/1000) for e in contained]
  if len(contained)==1:item['same_core_pre_wqe_composite_us']=(contained[0][5]-origin)/1000-begin
  fast.append(item)
 timeline=[]
 for e in sorted((e for e in events if e[1]==0 and e[2]=='AIV1'),key=lambda e:(e[5],e[6],e[3],e[4])):
  timeline.append([e[3],e[4],(e[5]-origin)/1000,(e[6]-origin)/1000,e[7],e[8]])
 return dict(origin='minimum KERNEL_TIMING start across this rank lanes, iteration 50',metadata_columns=['core','total_us','route_scan_us','send_us','recv_prefix_us'],metadata_by_core=fixed['metadata'],fast_by_core=fast,combine_window=window,aiv1_core0_timeline_columns=['family','local_index','start_us','end_us','routed_tile','dispatch_rows'],aiv1_core0_timeline=timeline,blind_spots=['Pure packet packing has no independent end marker.','URMA AIV_DISPATCH_ISSUE covers WQE submission only, excluding local packet packing.','First-packet native span includes packing/waits/drain/request issue; it is not remote completion.','Same-core pre-WQE composite, when directly contained, is not pure packing.','Absent contained WQE event is not a zero packing cost or permission to pair a later unrelated issue.','Per-family windows overlap across cores and lanes; do not add them as serial stages.'])
