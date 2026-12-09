"""Read saved w16 Graph isolation and correctness evidence; no device launch."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
CODE=r'''
import json,subprocess
from pathlib import Path
root=Path('/root/deepep-build-validation/ep16-ready16-sdk-w16-3e6632c-build-v1/wave-timeline-v1')
receipt=json.loads((root/'receipt.json').read_text())
rows=[json.loads(x) for x in (root/'private-process-observations.jsonl').read_text().splitlines()]
owner=rows[-1]['owner_pid'];samples=[r for r in rows if r['owner_pid']==owner];affected=[]
for index,row in enumerate(samples):
 if not row['unclassified_devices'] and not row['unrecognized_devices']:continue
 known=set(row.get('known_owner_ids',[]));unknown={pid for device in row['unclassified_devices'] for pid in row['device_processes'].get(str(device),[]) if pid not in known}
 counts=dict(visible_unlinked=0,not_visible_at_sample=0,linked_by_saved_parent_or_tgid=0)
 for pid in unknown:
  evidence=row.get('unclassified_identity_evidence',{}).get(str(pid),{})
  if evidence.get('state')=='not_visible_at_sample':counts['not_visible_at_sample']+=1
  elif any(int(evidence.get(key,'-1')) in known for key in ['PPid','Tgid']):counts['linked_by_saved_parent_or_tgid']+=1
  else:counts['visible_unlinked']+=1
 affected.append(dict(sample=index,unclassified_devices=row['unclassified_devices'],unrecognized_devices=row['unrecognized_devices'],identity_counts=counts))
files=list((root/'bs256-w16-graph').glob('rank-*/bs-*-correctness.json'));correct=[json.loads(f.read_text()) for f in files]
q=subprocess.run(['python3','-c',CHECKER,'-'],input=json.dumps(dict(version=1,defaults=dict(devices=list(range(16))),environments=[dict(name='90.90.93.84',ssh='local')])),capture_output=True,text=True,timeout=45)
assert q.returncode in (0,1,3);view=json.loads(q.stdout)['environments'][0]
result=dict(read_only=True,device_launch=False,test_reexecuted=False,status=receipt['status'],completed=receipt['completed'],active=receipt.get('active'),affected_samples=affected,correctness_files=len(files),exact_ranks=sum(r.get('correctness')=='PASS' for r in correct),signed_replays=sorted({r.get('signed_replays',0) for r in correct}),wave_tokens=sorted({r.get('wave_tokens',0) for r in correct}),current_occupancy=dict(status=view['status'],busy_or_unknown=[d['id'] for d in view['devices'] if d['state']!='idle']),limit='Saved attribution is reported without assuming that invisible or unlinked processes belong to this test.')
text=json.dumps(result,separators=(',',':'));assert len(text.encode())<=4096;print(text)
'''
ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
q=subprocess.run([*ssh,'python3 -'],input='CHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\n'+CODE,capture_output=True,text=True,timeout=100)
Path('granularity-isolation-read.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Saved evidence read failed; inspect green-local stderr'
assert len(q.stdout.encode())<=4096;print(q.stdout.strip())
