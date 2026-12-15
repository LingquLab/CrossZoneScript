"""Compare same-host launch log times with existing metadata envelopes."""
import concurrent.futures,json,math,os,shlex,shutil,statistics,subprocess
from pathlib import Path
BASE=Path(r'C:\Users\l00654177\Desktop\URMA技术报告\megamoe')
native=Path(os.environ.get('SystemRoot','C:/Windows'))/'System32/OpenSSH/ssh.exe';SSH=str(native) if native.is_file() else shutil.which('ssh')
CODE=r'''
import json
from pathlib import Path
rows=[]
for p in (Path(RUN)/'torchrun-logs').rglob('stdout.log'):
 for line in p.read_text(errors='replace').splitlines():
  try:r=json.loads(line)
  except ValueError:continue
  if isinstance(r,dict) and r.get('stage')=='timer_trace':rows.append(dict(rank=r['rank'],sample=r['sample'],wall_time=r['wall_time']))
assert len(rows)==24 and len({(r['rank'],r['sample']) for r in rows})==24
print(json.dumps(rows))
'''
def get(n,run):
 code='RUN='+repr(run)+'\n'+CODE
 p=subprocess.run([SSH,'-T','-o','BatchMode=yes','-o','ConnectTimeout=10','ep64-'+str(n),'docker exec deepep_test python3 -c '+shlex.quote(code)],capture_output=True,text=True,timeout=40)
 assert p.returncode==0,'Log read failed on '+str(n)
 return json.loads([x for x in p.stdout.splitlines() if x.startswith('[')][-1])
def corr(x,y):
 a=statistics.mean(x);b=statistics.mean(y);top=sum((u-a)*(v-b) for u,v in zip(x,y));bottom=math.sqrt(sum((u-a)**2 for u in x)*sum((v-b)**2 for v in y))
 return top/bottom if bottom else None
reports=[]
for folder,run in [('ep64_bs256_bea15bb_allpeer_sendfirst','/dev/shm/codex-megamoe-ep64-sendfirst-bs256-correctness01'),('ep64_bs256_d6992f3_localmte_sendfirst','/dev/shm/codex-megamoe-ep64-localmte-bs256-correctness02')]:
 root=BASE/folder;data=json.loads((root/'metadata-analysis.json').read_text(encoding='utf-8'));trace={(r['rank'],r['sample']):r for r in data['per_trace']}
 with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:logs=list(pool.map(lambda n:get(n,run),range(57,65)))
 hosts=[];pairs=[]
 for n,rows in zip(range(57,65),logs):
  for s in range(3):
   sample=sorted([r for r in rows if r['sample']==s],key=lambda r:r['rank']);assert len(sample)==8
   origin=min(r['wall_time'] for r in sample)
   times=[(r['wall_time']-origin)*1e6 for r in sample]
   durations=[trace[r['rank'],s]['metadata_duration_us']['mean'] for r in sample]
   end_estimates=[t+d for t,d in zip(times,durations)]
   host=dict(host='ep64-'+str(n),sample=s,launch_log_spread_us=max(times)-min(times),metadata_duration_spread_us=max(durations)-min(durations),launch_time_vs_metadata_duration_correlation=corr(times,durations),estimated_end_spread_us=max(end_estimates)-min(end_estimates))
   hosts.append(host)
   if n==57:pairs.extend(dict(rank=r['rank'],sample=s,host_log_offset_us=t,metadata_us=d) for r,t,d in zip(sample,times,durations))
 rounds=[]
 for s in range(3):
  records=[r for r in data['per_trace'] if r['sample']==s];shortest=min(records,key=lambda r:r['metadata_duration_us']['mean']);longest=max(records,key=lambda r:r['metadata_duration_us']['mean'])
  rounds.append(dict(sample=s,shortest_rank=shortest['rank'],shortest_metadata_us=shortest['metadata_duration_us']['mean'],shortest_kernel_us=shortest['kernel_span_us'],longest_rank=longest['rank'],longest_metadata_us=longest['metadata_duration_us']['mean'],longest_kernel_us=longest['kernel_span_us'],ranks_with_metadata_below_50us=sum(r['metadata_duration_us']['mean']<50 for r in records),ranks_with_metadata_above_1ms=sum(r['metadata_duration_us']['mean']>1000 for r in records),post_metadata_tail_us=dict(min=min(r['kernel_span_us']-r['metadata_duration_us']['mean'] for r in records),median=statistics.median(r['kernel_span_us']-r['metadata_duration_us']['mean'] for r in records),max=max(r['kernel_span_us']-r['metadata_duration_us']['mean'] for r in records))))
 report=dict(revision=data['summary']['revision'],same_host_correlations=hosts,host57_examples=pairs,per_round=rounds,limitation='Host log timestamps precede kernel submission; compare only the eight workers on the same host. No cross-host clock alignment or remote completion timing inferred.')
 (root/'metadata-launch-skew.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8');reports.append(report)
print(json.dumps(dict(status='PASS',scope='Read-only launch logs and existing trace summaries; no NPU work',reports=reports),ensure_ascii=False))
