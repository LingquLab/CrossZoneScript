"""Read saved traces only; compare shared FIX observation with AIC issue."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import csv, json, shlex, statistics
root=Path('pr40-full-c0aaad4')
arms={}
for p in root.glob('*.json'):
 if p.name.endswith('-occupancy.json'): continue
 parts=p.stem.split('-')
 if parts[-2] not in ('normal','released'): continue
 records=sorted(json.loads(p.read_text()),key=lambda r:r['rank'])
 assert [r['rank'] for r in records]==list(range(64))
 arms[tuple(parts[-2:])]=(p.stem,records)
assert len(arms)==4
for mode in ('normal','released'):
 assert all(a['inputs']==b['inputs'] for a,b in zip(arms[mode,'mem'][1],arms[mode,'urma'][1]))
source=Path('ep64-ab/base-small-controller.py').read_text(encoding='utf-8')
sep='try:\n for step in range(2):'
assert sep in source
scope={}
exec(source.split(sep)[0],scope)
REMOTE=r'''
from pathlib import Path
import csv,json,sys
node=int(sys.argv[1]); tags=json.loads(sys.argv[2]); out={}
for tag in tags:
 rows=[]
 for rank in range(node*8,node*8+8):
  folder=Path('/dev/shm')/tag/'case001_bs128_shared1'
  meta=json.loads((folder/f'rank{rank:04d}_timer.json').read_text())['metadata']
  offset=meta['clock_alignment']['offset_cycles']; cyc=meta['cycles_per_us']
  origin=json.loads((folder/f'rank{rank:04d}_timeline.json').read_text())['origin']
  cores={}
  with (folder/f'rank{rank:04d}_timer.csv').open() as f:
   for r in csv.DictReader(f):
    if r['family']!='AIC_SHARED_GMM2_ISSUE':continue
    core=int(r['core']); a=(int(r['start_cycle'])+offset-origin)/cyc; b=(int(r['end_cycle'])+offset-origin)/cyc
    if core not in cores:cores[core]=[a,b,1]
    else:cores[core]=[min(a,cores[core][0]),max(b,cores[core][1]),cores[core][2]+1]
  assert cores
  rows.append({'rank':rank,'cores':cores})
 out[tag]=rows
print(json.dumps(out,separators=(',',':')))
'''
def worker(node):
 tags=[arms['normal',b][0] for b in ('mem','urma')]
 cmd='docker exec deepep_test python3 -c '+shlex.quote(REMOTE)+' '+str(node)+' '+shlex.quote(json.dumps(tags))
 _,out,err=scope['clients'][node].exec_command(cmd,timeout=65)
 body=out.read(); error=err.read(); rc=out.channel.recv_exit_status()
 assert rc==0 and not error,('saved_trace_read_failed',node,rc)
 return json.loads(body)
try:
 with ThreadPoolExecutor(max_workers=8) as pool: pieces=list(pool.map(worker,range(8)))
finally:
 for c in scope['clients']:c.close()
 scope['j'].close()
aic={}
for part in pieces:
 for tag,rs in part.items():
  for r in rs:aic[tag,r['rank']]=r['cores']
med=lambda values:round(statistics.median(values),3) if values else None
report={'units':'us; pairs MEM,URMA; same rank and core; AIC timestamps are issue, FIX timestamps are observation','normal':{},'released':{}}
for backend in ('mem','urma'):
 tag,rs=arms['normal',backend]; vals={}
 def add(k,v):
  if v is not None:vals.setdefault(k,[]).append(v)
 for r in rs:
  for core in range(32):
   l=r['lanes'][f'AIV1:{core}']; s=l['stages']; b=l['blocks']['6']; ai=aic[tag,r['rank']].get(str(core))
   if b['first_fix_wait'] is None:continue
   add('shared_fix_enter',b['first_fix_wait']);add('shared_fix_complete',b['last_fix_complete'])
   add('shared_fix_enter_to_last_complete',b['last_fix_complete']-b['first_fix_wait'])
   for key in ('scheduler_exit','shared_ready_publish_issue','precombine_wait_enter','precombine_wait_complete'):
    add(key,s[key])
   if ai:
    add('aic_shared_first_issue',ai[0]);add('aic_shared_last_issue_end',ai[1])
    add('fix_enter_minus_last_aic_issue_end',b['first_fix_wait']-ai[1])
    add('fix_complete_minus_last_aic_issue_end',b['last_fix_complete']-ai[1])
 report['normal'][backend]={'pooled_core_medians':{k:med(v) for k,v in vals.items()},'fix_core_count':len(vals['shared_fix_enter'])}
 r=rs[0]; l=r['lanes']['AIV1:0']; report['normal'][backend]['rank0_core0']={'aic_shared':aic[tag,0].get('0'),'fix':l['blocks']['6'],'scheduler_exit':l['stages']['scheduler_exit']}
 _,rs=arms['released',backend]
 keys=['send_loop_exit','metadata_prefetch_issue','initial_reduce_credit_issue','metadata_wait_enter','metadata_wait_complete']
 report['released'][backend]={k:med([r['lanes']['AIV0:0']['stages'][k] for r in rs if r['lanes']['AIV0:0']['stages'][k] is not None]) for k in keys}
encoded=json.dumps(report,separators=(',',':'))
assert len(encoded.encode())<5000
print(encoded)
