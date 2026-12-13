"""Read only: scope the occupancy failure, dependency state and remaining owned processes."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import json,re,shlex
report={'tasks':{},'audit':[]}
for task in ('ep64-pr40-resume-prepared-r3',):
 root=Path('runs')/task/'1'; item={'receipts':[],'lines':[]}
 for p in root.rglob('execution.json'):
  r=json.loads(p.read_text(encoding='utf-8'));item['receipts'].append({k:r.get(k) for k in ('status','exit_code')})
 for p in root.rglob('stdout.log'):
  with p.open('rb') as f:f.seek(0,2);f.seek(max(0,f.tell()-60000));s=f.read().decode('utf-8',errors='replace')
  item['lines']=[x[:2500] for x in s.splitlines() if x.startswith(('PREPARED_VERIFIED ','PREPARED_CREDIT_VERIFIED ','START ','DONE ','INVALID_OWNERSHIP','CLEANUP ','FINAL_OWNED_CLEANUP','TIMER_OFF ','BS128_TIMELINE ','CREDIT_SUMMARY ','FINISHED ','OWNED_CLEANUP ','PAIRED_BS128_INPUTS_64_RANKS_VERIFIED','OWNERSHIP_COMPARISON_COMPLETE','CONTENDED_OR_UNVERIFIED '))][-40:]
 report['tasks'][task]=item
for p in [*Path('pr40-aiv1-9ed05af-r3').glob('*-occupancy.json'),*Path('pr40-credit-b1f0a9c-r3').glob('*-occupancy.json')]:
 rows=json.loads(p.read_text());bad=[r for r in rows if any(not n.get('valid') for n in r['nodes'])]
 report['audit'].append({'run':p.stem,'snapshots':len(rows),'first_invalid':bad[0] if bad else None})
report['saved_credit_arms']=[p.stem for p in Path('pr40-credit-b1f0a9c-r3').glob('pr40-credit-*.json') if not p.stem.endswith('-occupancy')]
report['saved_arms']=[p.stem for p in Path('pr40-aiv1-9ed05af-r3').glob('pr40-aiv1-*.json') if not p.stem.endswith(('-occupancy','-workers'))]
source=Path('ep64-ab/base-small-controller.py').read_text(encoding='utf-8');sep='try:\n for step in range(2):';assert sep in source
scope={};exec(source.split(sep)[0],scope)
REMOTE=r'''
import json,os,sys
from pathlib import Path
pids=json.loads(sys.argv[1]);groups={};ours=[];unreadable=0;gone=0
for p in Path('/proc').iterdir():
 if not p.name.isdigit():continue
 try:
  env=dict(x.split(b'=',1) for x in (p/'environ').read_bytes().split(b'\0') if b'=' in x)
  tag=env.get(b'MEGAMOE_TEST_RUN_ID',b'').decode(errors='replace')
  if tag.startswith(('pr40-aiv1-9ed05af-','pr40-credit-b1f0a9c-')):ours.append(int(p.name))
 except OSError:pass
for pid in pids:
 p=Path('/proc')/str(pid)
 try:
  env=dict(x.split(b'=',1) for x in (p/'environ').read_bytes().split(b'\0') if b'=' in x)
  tag=env.get(b'MEGAMOE_TEST_RUN_ID',b'').decode(errors='replace')
  cwd=os.readlink(p/'cwd'); key=(cwd,tag.startswith(('pr40-aiv1-9ed05af-','pr40-credit-b1f0a9c-')))
  groups.setdefault(key,0);groups[key]+=1
 except FileNotFoundError:gone+=1
 except OSError:unreadable+=1
print(json.dumps({'owned_remaining':len(ours),'groups':[{'cwd':k[0],'ours':k[1],'count':v} for k,v in groups.items()],'gone':gone,'unreadable':unreadable}))
'''
def probe(node):
 gate=scope['gate'](node)
 if gate.get('exit') or gate.get('error'):return {'node':node,'probe_ok':False}
 pids=sorted(set(map(int,re.findall(r'Process id:\s*(\d+)',gate.get('detail','')))))
 cmd='python3 -c '+shlex.quote(REMOTE)+' '+shlex.quote(json.dumps(pids))
 _,out,err=scope['clients'][node].exec_command(cmd,timeout=35)
 body=out.read();error=err.read();rc=out.channel.recv_exit_status()
 if rc or error:return {'node':node,'probe_ok':False}
 return {'node':node,'probe_ok':True,'idle':gate.get('idle'),**json.loads(body)}
try:
 with ThreadPoolExecutor(8) as pool:report['now']=list(pool.map(probe,range(8)))
finally:
 for c in scope['clients']:c.close()
 scope['j'].close()
Path('pr40-aiv1-9ed05af-r3/ownership-failure-summary.json').write_text(json.dumps(report))
out=json.dumps(report,separators=(',',':'));assert len(out.encode())<20000
print(out)
