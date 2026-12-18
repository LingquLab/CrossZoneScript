"""Inspect only archived, verified receive traces; no SSH or NPU operations."""
import argparse,csv,hashlib,json,math,os,re,statistics
from collections import defaultdict
from pathlib import Path

def summary(values):
 values=sorted(values);p=(len(values)-1)*.95;i=int(p)
 return dict(count=len(values),mean=statistics.mean(values),median=statistics.median(values),min=values[0],max=values[-1],p95=values[i]+(values[min(i+1,len(values)-1)]-values[i])*(p-i))

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
 assert json.loads(parser.parse_args().args_file.read_text())=={}
 base=Path.home()/'Desktop/URMA技术报告/megamoe/recv_block_bench_20261217_5acbd76/ep64-balanced'
 if os.name=='nt':base=Path('\\\\?\\'+str(base.absolute()))
 root=base/'candidate-pr1-reduce-a001';out=base/'comparison-pr1-reduce-a001'
 proof=json.loads((root/'preservation.json').read_text());assert proof['all_sha256_verified'] and proof['trace_json_files']==192
 analysis=json.loads((root/'performance-analysis.json').read_text());assert len(analysis['identities'])==64
 assert all(row['deepgemm_revision']=='f14e5a51c58805e8cc6af0d3cf2cc99847a5e5bc' for row in analysis['identities'])
 manifests={row['path'].replace(chr(92),'/'):row for row in analysis['trace_manifest']};assert len(manifests)==192
 rows=[];families=set();origins=defaultdict(set)
 for rank in range(64):
  for sample in range(3):
   relative=f'rank{rank:04d}/timer-trace-{sample}/rank{rank:04d}_timer.json'
   path=root/relative;raw=path.read_bytes();item=manifests[relative]
   assert len(raw)==item['bytes'] and hashlib.sha256(raw).hexdigest()==item['sha256']
   data=json.loads(raw);assert data['metadata']['timer_protocol']==5
   alignment=data['metadata']['clock_alignment'];assert alignment and data['metadata']['clock']=='rank0-calibrated'
   origins[sample].add(alignment['reference_cycle'])
   indexed=defaultdict(dict);lane_events=defaultdict(list)
   for event in data['traceEvents']:
    if event.get('ph')!='X':continue
    family=re.sub(r'_\d+$','',event['name']);families.add(family)
    tid=int(event['tid']);core,lane=divmod(tid,3)
    if lane!=2:continue
    lane_events[core].append(event)
    if family in ('AIV_DISPATCH_BLOCK','AIV_DISPATCH_ISSUE','AIV_DISPATCH_SYNC'):
     key=(core,int(event['args']['routed_tile']));assert family not in indexed[key]
     indexed[key][family]=event
   assert len(indexed)==32*6
   for (core,tile),events in sorted(indexed.items()):
    block=events['AIV_DISPATCH_BLOCK'];issue=events['AIV_DISPATCH_ISSUE'];sync=events['AIV_DISPATCH_SYNC']
    start=float(block['ts']);end=start+float(block['dur']);issued=float(issue['ts']);issue_end=issued+float(issue['dur'])
    assert start<=issued+.002 and issue_end<=end+.002
    sources=[2*core,2*core+1];local=all(source//8==rank//8 for source in sources)
    overlapping=[]
    for event in lane_events[core]:
     if not event['name'].startswith(('AIV_SHARED_SWIGLU_ISSUE','AIV_SWIGLU_ISSUE','AIV_SHARED_GMM2_WAIT','AIV_COMBINE_WAIT','AIV_COMBINE_ISSUE')):continue
     a=float(event['ts']);b=a+float(event['dur'])
     if max(a,start)<min(b,issued):overlapping.append(dict(name=event['name'],start_us=a,duration_us=float(event['dur'])))
    rows.append(dict(rank=rank,sample=sample,core=core,tid=3*core+2,tile=tile,sources=sources,transport='mapped-MTE' if local else 'URMA-inbox',
       start_us=start,issue_start_us=issued,end_us=end,block_us=float(block['dur']),pre_issue_us=issued-start,issue_us=float(issue['dur']),post_issue_us=end-issue_end,
       other_events_before_issue=overlapping))
 assert all(len(values)==1 for values in origins.values()),'Cross-rank reference cycles differ within a sample'
 grouped={}
 for transport in ('mapped-MTE','URMA-inbox'):
  grouped[transport]=[dict(tile=tile,block=summary(row['block_us'] for row in rows if row['transport']==transport and row['tile']==tile),pre_issue=summary(row['pre_issue_us'] for row in rows if row['transport']==transport and row['tile']==tile),issue=summary(row['issue_us'] for row in rows if row['transport']==transport and row['tile']==tile)) for tile in range(6)]
 selected=[row for row in rows if (row['rank']==0 and row['core'] in (0,3,4,5,8)) or (row['rank']==8 and row['core']==4)]
 compact=[]
 for row in selected:
  value={key:round(v,3) if isinstance(v,float) else v for key,v in row.items() if key!='other_events_before_issue'}
  value['other_events_before_issue']=[dict(name=e['name'],start_us=round(e['start_us'],3),duration_us=round(e['duration_us'],3)) for e in row['other_events_before_issue'][:6]]
  compact.append(value)
 report=dict(scope='Archived f14 trace JSON only; no SSH, imports of device libraries, or NPU replay',trace_sha256_reverified=192,cross_rank_clock_origins_match=True,
   block_boundary='Successful cursor query through readiness retries, copies, progress and drain; pre-issue includes interleaved AIV1 scheduling',
   dispatch_sender_timing_events=[name for name in sorted(families) if any(word in name for word in ('PACK','POST','CHUNK'))],
   selected_samples=compact,all_rank_transport_groups=grouped)
 (out/'recv-core4-analysis.json').write_text(json.dumps(report,indent=2))
 with (out/'recv-core4-analysis.csv').open('w',encoding='utf-8-sig',newline='') as f:
  fields=[key for key in compact[0] if key!='other_events_before_issue'];writer=csv.DictWriter(f,fieldnames=fields);writer.writeheader()
  writer.writerows({key:row[key] for key in fields} for row in compact)
 print(json.dumps(report,ensure_ascii=True))

if __name__=='__main__':main()
