# Copyright (c) 2026 TileXR Project.
# 冻结参数后六个均衡顺序独立重启区组的同口径审计与CSV；不重跑产品。
from pathlib import Path
import json,re,csv,statistics,argparse,hashlib
p=argparse.ArgumentParser();p.add_argument('--args-file',type=Path,required=True);args=json.loads(p.parse_args().args_file.read_text())
root=Path.cwd();e=root/'case-evidence';dest=root/'final-evidence';dest.mkdir(exist_ok=True)
orders=[['hccl','free','clock'],['clock','free','hccl'],['free','hccl','clock'],['clock','hccl','free'],['hccl','clock','free'],['free','clock','hccl']]
rows=[];checks=[]
for label in ['formal-original-start']+[f'formal-{i:02d}-{kind}' for i,order in enumerate(orders,1) for kind in order]+['formal-original-end']:
 d=json.loads((e/(label+'-summary.json')).read_text());c=d['case'];command=(e/(label+'-command.txt')).read_text()
 assert d['status']=='PASS' and d['returncode']==0 and d['pass_ranks']==list(range(32))
 assert c['mode']=='perf' and not c.get('profile') and '/off-v2/' in command
 if c.get('backend')=='hccl':assert '-x TILEXR_' not in command and 'HCCL_EXEC_TIMEOUT=' not in command
 elif label.startswith('formal-original'):assert c['version']=='baseline-fixed'
 else:
  assert c['version']=='candidate-v3' and c['overlap_copy']==1 and c['interleave']==1 and c['primary_1024']==772
  if label.endswith('clock'):assert c['gap_us']==1800 and c['period_us']==4500
  else:assert not c.get('gap_us') and not c.get('period_us')
 texts=[(e/label/f'rank{rank}.log').read_text(errors='replace') for rank in range(32)]
 for rank,text in enumerate(texts):
  values=re.findall(r'CHECK rank=(\d+) iteration=(\d+) bytes=(\d+) errors=0',text)
  assert len(values)==7 and all(int(r)==rank and int(i)==0 and int(b)==1073741824 for r,i,b in values)
 checks.append({'label':label,'validated_rank_batch_outputs':224})
 rows.append({'label':label,'steady_wall_us':d['steady_wall_us'],'steady_event_us':d['steady_event_us'],'wall_batches_us':d['max_rank_wall_us'],'event_batches_us':d['max_rank_event_us']})
lookup={r['label']:r for r in rows};blocks=[]
for i,order in enumerate(orders,1):
 h=lookup[f'formal-{i:02d}-hccl']['steady_wall_us'];f=lookup[f'formal-{i:02d}-free']['steady_wall_us'];c=lookup[f'formal-{i:02d}-clock']['steady_wall_us']
 blocks.append({'block':i,'order':order,'hccl_us':h,'free_us':f,'clock_us':c,'free_time_reduction_pct':(h-f)/h*100,'clock_time_reduction_pct':(h-c)/h*100})
assert all(r['free_us']<r['hccl_us'] and r['clock_us']<r['hccl_us'] for r in blocks)
aggregates={}
for kind in ['hccl','free','clock']:
 v=[row[kind+'_us'] for row in blocks];av=statistics.mean(v)
 aggregates[kind]={'mean_us':av,'median_us':statistics.median(v),'min_us':min(v),'max_us':max(v),'GB_per_s_from_mean':1073741824/av/1000}
for kind in ['free','clock']:
 v=[row[kind+'_time_reduction_pct'] for row in blocks];aggregates[kind].update(mean_paired_time_reduction_pct=statistics.mean(v),min_paired_time_reduction_pct=min(v),max_paired_time_reduction_pct=max(v),paired_wins=6,throughput_gain_pct=(aggregates['hccl']['mean_us']/aggregates[kind]['mean_us']-1)*100)
result={'status':'PASS','revision':'c1925c80079675362c5e865e138e3af54f65fa4c','blocks':blocks,'aggregates':aggregates,'original_grouped':{k:lookup['formal-original-'+k] for k in ['start','end']},'rows':rows,'full_output_checks':checks,'validated_rank_batch_outputs_total':len(rows)*224,'method':'OFF 32P 1GiB/rank int32 30warmup 7x100;steady median last4 maximum-rank batch-average wall;independent balanced-order MPI restarts'}
(dest/'formal.json').write_text(json.dumps(result,indent=2))
with (dest/'formal-batches.csv').open('w',newline='') as f:
 w=csv.writer(f);w.writerow(['label','batch','max_rank_event_us','max_rank_wall_us'])
 for row in rows:
  for i,(ev,wall) in enumerate(zip(row['event_batches_us'],row['wall_batches_us'])):w.writerow([row['label'],i,ev,wall])
print(json.dumps(result))
