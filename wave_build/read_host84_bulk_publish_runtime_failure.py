"""Bounded read of the failed bulk publication launch and saved device logs."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
CODE=r'''
import json,re,time,subprocess
from pathlib import Path
root=Path('/root/deepep-build-validation/ep16-ready16-sdk-w16-3e6632c-build-v1/ready-bulk-publish-ab-v2')
s=json.loads((root/'receipt.json').read_text());log=root/'bs256-bulk-graph.log';lines=log.read_text(errors='replace').splitlines()
frames=[line[:280] for line in lines if 'test_combine_graph.py' in line or any(key in line for key in ('eager, _, done = invoke','stream.synchronize()','boundary()','graph.replay()','with torch.npu.graph'))]
errors=[line[:330] for line in lines if any(key in line for key in ('[ERROR]','[Error]','error code','timeout','Timeout','exception','Exception','aiv','AIV','trap','Trap'))]
rows=[json.loads(line) for line in (root/'private-process-observations.jsonl').read_text().splitlines()]
affected=[]
for row in rows:
 if row['unclassified_devices'] or row['unrecognized_devices']:
  unknown={pid for device in row['unclassified_devices'] for pid in row['device_processes'].get(str(device),[]) if pid not in set(row.get('known_owner_ids',[]))}
  evid=row.get('unclassified_identity_evidence',{})
  affected.append(dict(devices=row['unclassified_devices'],unrecognized=row['unrecognized_devices'],visible_unlinked=sum(evid.get(str(pid),{}).get('state')!='not_visible_at_sample' for pid in unknown),not_visible=sum(evid.get(str(pid),{}).get('state')=='not_visible_at_sample' for pid in unknown)))
# Match only the failed launch process IDs and the same log time window.
pids=set(re.findall(r'\b(?:pid|PID)[:= ]+(\d+)', '\n'.join(lines),re.I))
plogs=[];deadline=time.monotonic()+15
for base in (Path('/root/ascend/log/debug/plog'),Path('/root/ascend/log/plog')):
 if not base.is_dir():continue
 for path in sorted(base.glob('*.log'),key=lambda f:f.stat().st_mtime,reverse=True):
  if time.monotonic()>deadline or len(plogs)>=3:break
  if not any(re.search(r'(?<!\d)'+pid+r'(?!\d)',path.name) for pid in pids):continue
  if abs(path.stat().st_mtime-log.stat().st_mtime)>1800:continue
  with path.open(errors='replace') as f:tail=f.read(200000)
  first=[line[:300] for line in tail.splitlines() if any(key in line for key in ('[ERROR]','[Error]','timeout','exception'))][:2]
  if first:plogs.append(dict(file=path.name,first_errors=first))
q=subprocess.run(['python3','-c',CHECKER,'-'],input=json.dumps(dict(version=1,defaults=dict(devices=list(range(16))),environments=[dict(name='90.90.93.84',ssh='local')])),capture_output=True,text=True,timeout=45)
assert q.returncode in (0,1,3);view=json.loads(q.stdout)['environments'][0]
result=dict(read_only=True,device_launch=False,test_reexecuted=False,status=s['status'],completed=s['completed'],active=s.get('active'),frames=frames[:5],first_errors=errors[:5],plogs=plogs,occupancy_sample_count=len(rows),affected_sample_count=len(affected),affected_first_last=[affected[0],affected[-1]] if affected else [],correctness_files=len(list((root/'bs256-bulk-graph').glob('rank-*/bs-*-correctness.json'))),current_occupancy=dict(status=view['status'],busy_or_unknown=[d['id'] for d in view['devices'] if d['state']!='idle']))
t=json.dumps(result,separators=(',',':'));assert len(t.encode())<=4096;print(t)
'''
ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
q=subprocess.run([*ssh,'python3 -'],input='CHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\n'+CODE,capture_output=True,text=True,timeout=110)
Path('bulk-runtime-read.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Saved runtime read failed; inspect green-local stderr'
assert len(q.stdout.encode())<=4096;print(q.stdout.strip())
