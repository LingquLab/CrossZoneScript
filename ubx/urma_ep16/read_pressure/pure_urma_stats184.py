"""Read four completed pure-URMA batches and summarize valid measured rounds by sender AIV."""
import json,os,subprocess
from pathlib import Path
remote=r'''
import json,statistics
from pathlib import Path
root=Path('/root/ubx-ep16-urma-810350bb2a90')
out={}
for mode in ('control','scan-only','receiver-scan','both-scan'):
 case=root/('bs512-pure-urma-'+mode+'-trial1')
 rows=[list(map(json.loads,(case/f'rank{r}/rounds.jsonl').read_text().splitlines())) for r in range(16)]
 models=[json.loads((case/f'rank{r}/clock.json').read_text()) for r in range(16)]
 valid=[i for i in range(10,60) if all(x[i]['cq_observer']['valid'] for x in rows)]
 core=[[] for _ in range(24)];duration=[[] for _ in range(24)];rankbw=[];sumq=[];first=[];last=[];totals=set();gaps=[];scans=[]
 for i in valid:
  for r in range(16):
   qs=rows[r][i]['cq_observer']['queues'];m=models[r]
   scale=(1+float(m['rate']))/float(m['frequency'])*1e6
   vals=[]
   scans.extend(rows[r][i]['cq_observer']['receiver_scans'])
   for q in qs:
    gaps.append(q['max_poll_gap_cycles']*scale)
    a=q['queue'];assert q['observer_aiv']==24+a
    us=(q['observed']-q['doorbell'])*scale
    assert q['state']==1 and us>0
    b=q['requests']*3808/us/1000
    core[a].append(b);duration[a].append(us);vals.append(b)
   nbytes=sum(q['requests']*3808 for q in qs);totals.add(nbytes)
   rankbw.append(nbytes/((max(q['observed'] for q in qs)-min(q['doorbell'] for q in qs))*scale)/1000)
   sumq.append(sum(vals));first.append(sum(v for a,v in enumerate(vals) if a%6<3));last.append(sum(v for a,v in enumerate(vals) if a%6>=3))
 def stats(v):return dict(mean=statistics.mean(v),median=statistics.median(v),min=min(v),max=max(v))
 out[mode]=dict(valid_rounds=len(valid),excluded_rounds=[i for i in range(10,60) if i not in valid],samples=len(rankbw),rank_window_GBps=stats(rankbw),sum_queue_GBps=stats(sumq),first_three_sum_GBps=stats(first),last_three_sum_GBps=stats(last),per_aiv_GBps=[statistics.mean(v) for v in core],per_aiv_duration_us=[statistics.mean(v) for v in duration],rank_bytes=sorted(totals),cq_max_poll_gap_us=stats(gaps),receiver_scan_samples=len(scans),receiver_scan_remaining=sum(s['remaining'] for s in scans))
print(json.dumps(out))
'''
ssh=str(Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe')
r=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes','root@90.90.93.184','python3 -'],input=remote.encode(),capture_output=True,timeout=90)
assert r.returncode==0,r.stderr.decode(errors='replace')[-700:]
result=json.loads(r.stdout)
p=Path('D:/ChenBohao/09-Tackle/01-BUX-disp-comb/result-trace/server184/810350b/four-polling-comparison.json')
p.write_text(json.dumps(result,indent=2),encoding='utf-8')
print(json.dumps(dict(read_only=True,warmup_excluded=10,metric='3808B/WQE; per-queue doorbell to observed CQ; decimal GB/s; sum_queue is sum of independently timed queues',cases=result,green_local_file=str(p))))
