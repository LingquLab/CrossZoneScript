"""Read original unaligned traces and raw CSV for GMM2 local events 2 and 3."""
import concurrent.futures,csv,json,os,shlex,shutil,subprocess
from pathlib import Path
BASE=Path(r'C:\Users\l00654177\Desktop\URMA技术报告\megamoe')/'ep64_bs256_bea15bb_allpeer_sendfirst'
manifest=json.loads((BASE/'timer-manifest.json').read_text(encoding='utf-8'));rows=[]
for f in manifest['files']:
 t=json.loads((BASE/f['path']).read_text());events=t['traceEvents']
 for c in range(32):
  es=[e for e in events if e.get('ph')=='X' and e.get('tid')==c*6];lookup={e['name']:e for e in es}
  if not all(k in lookup for k in ('AIC_GMM2_ISSUE_2','AIC_GMM2_ISSUE_3')):continue
  a=lookup['AIC_GMM2_ISSUE_2'];b=lookup['AIC_GMM2_ISSUE_3'];end=a['ts']+a['dur'];gap=b['ts']-end
  rows.append(dict(rank=f['rank'],sample=f['sample'],core=c,gap_us=gap,previous_end_us=end,next_begin_us=b['ts'],intervening_aic_events=[dict(name=e['name'],ts=e['ts'],dur=e['dur']) for e in es if e['ts']>=end-.001 and e['ts']+e['dur']<=b['ts']+.001 and e['name'] not in (a['name'],b['name'])]))
selected=sorted(rows,key=lambda r:r['gap_us'],reverse=True)[:5]+[r for r in rows if r['rank']==0 and r['core'] in (0,1,9,15)];unique={(r['rank'],r['sample'],r['core']):r for r in selected};selected=list(unique.values())
native=Path(os.environ.get('SystemRoot','C:/Windows'))/'System32/OpenSSH/ssh.exe';SSH=str(native) if native.is_file() else shutil.which('ssh')
CODE=r'''
import csv,json
from pathlib import Path
out=[]
for request in REQUESTS:
 rank=request['rank'];sample=request['sample'];core=request['core'];p=Path('/dev/shm/codex-megamoe-ep64-sendfirst-bs256-correctness01/results')/f'rank{rank:04d}'/f'native-timer-{sample:02d}'/f'rank{rank:04d}_timer.csv'
 with p.open(newline='') as f:records=list(csv.DictReader(f))
 kept=[]
 for r in records:
  if int(r['core'])!=core or r['lane']!='AIC':continue
  if r['family'] in ('AIC_GMM1_ISSUE','AIC_GMM2_ISSUE','AIC_GMM2_WAIT'):
   kept.append(dict(family=r['family'],index=int(r['local_index']),start_cycle=int(r['start_cycle']),end_cycle=int(r['end_cycle']),duration_us=(int(r['end_cycle'])-int(r['start_cycle']))/1000,routed_m_block=r.get('routed_tile')))
 out.append(dict(rank=rank,sample=sample,core=core,records=sorted(kept,key=lambda x:x['start_cycle'])))
print(json.dumps(out))
'''
def one(n):
 requests=[r for r in selected if r['rank']//8==n-57]
 if not requests:return []
 code='REQUESTS='+repr(requests)+'\n'+CODE
 p=subprocess.run([SSH,'-T','-o','BatchMode=yes','-o','ConnectTimeout=10','ep64-'+str(n),'docker exec deepep_test python3 -c '+shlex.quote(code)],capture_output=True,text=True,timeout=90);assert p.returncode==0,'CSV read failed '+str(n)
 return json.loads([x for x in p.stdout.splitlines() if x.startswith('[')][-1])
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:raw=[r for result in pool.map(one,range(57,65)) for r in result]
for r in selected:
 item=next(x for x in raw if (x['rank'],x['sample'],x['core'])==(r['rank'],r['sample'],r['core']))
 a=next(x for x in item['records'] if x['family']=='AIC_GMM2_ISSUE' and x['index']==2);b=next(x for x in item['records'] if x['family']=='AIC_GMM2_ISSUE' and x['index']==3)
 r['raw_gap_us']=(b['start_cycle']-a['end_cycle'])/1000;assert abs(r['gap_us']-r['raw_gap_us'])<.01
 r['raw_events_between']= [x for x in item['records'] if x['start_cycle']>=a['end_cycle'] and x['end_cycle']<=b['start_cycle']]
 gaps=[x for x in r['raw_events_between'] if x['family']=='AIC_GMM2_WAIT'];r['gmm2_activation_wait_us']=sum(x['duration_us'] for x in gaps)
 r['same_core_gmm1_sequence']=[dict(index=x['index'],m_block=x['routed_m_block']) for x in item['records'] if x['family']=='AIC_GMM1_ISSUE']
report=dict(status='PASS',scope='Original unaligned diagnostics only; same-core gap and raw waits. No new kernel run.',pairs=len(rows),gap_us=dict(min=min(r['gap_us'] for r in rows),max=max(r['gap_us'] for r in rows),mean=sum(r['gap_us'] for r in rows)/len(rows)),examples=selected)
(BASE/'gmm2-gap-analysis.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(report,ensure_ascii=False))
