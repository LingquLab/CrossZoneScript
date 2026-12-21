"""Recount completed fg02 locally, then run one bounded serial OFF follow-up; never replay fg02."""
from connection import *
from control_fanout import fanout
from artifact_identity import artifact_sha256
from group_route_audit import verify_group_records,instability_rows
from period_boundary_logic import followup_plan,boundary_summary
from collections import Counter
import base64,hashlib,sys
assert args['expected_revision']=='b992bc808120cbd175594f38a5184a133be83938'
assert args['build_identity']=='routeb992-off-build.json'
source_label='routeb992-w1-group-fg02';label='routeb992-w1-period-boundary03'
prior_path=evidence/'cases'/(source_label+'-summary.json');prior_raw=prior_path.read_bytes();prior=json.loads(prior_raw)
config=json.loads((evidence/'cases'/(source_label+'-config.json')).read_text())
case=prior['case'];assert config['revision']==args['expected_revision'] and config['case']==case
assert prior['status']=='PASS' and prior['returncode']==0 and prior['pass_rank_count']==64 and not prior['failure_excerpt']
assert case['label']==source_label and case['batches']==2 and case['iterations']==20 and case['driver']=='alltoall_grouproutes-v1'
assert case['send_window']==1 and case['primary_1024']==768 and case['group_plan']=='768:768:768:768'
logs=[]
for rank in range(64):logs.append((evidence/'cases'/source_label/('rank'+str(rank)+'.log')).read_text())
text='\n'.join(logs);assert verify_group_records(text,case)
count=len(case['scan_plan'].split(';'))*case['batches'];assert count==40
checks=re.findall(r'CHECK rank=(\d+) iteration=(\d+) bytes=1073741824 errors=0',text)
expected=Counter((r,b) for r in range(64) for b in [0,1000000,*range(count),*range(1000,1000+count)])
assert Counter((int(r),int(b)) for r,b in checks)==expected
samples=re.findall(r'SAMPLE rank=(\d+) backend=tilexr batch=(\d+) event_us=([\d.e+\-]+) wall_us=([\d.e+\-]+)',text)
assert len(samples)==64*count and {(int(r),int(b)) for r,b,_,_ in samples}=={(r,b) for r in range(64) for b in range(count)}
assert Counter(re.findall(r'PASS rank=(\d+) backend=tilexr mode=perf',text))==Counter(map(str,range(64)))
assert Counter(re.findall(r'RUNNER_EXIT rank=(\d+) code=0',text))==Counter(map(str,range(64)))
for index,item in enumerate(prior['timing']):
    for local_batch,wall in enumerate(item['max_rank_wall_us']):
        batch=index*2+local_batch
        observed=max(float(w) for r,b,e,w in samples if int(b)==batch)
        assert abs(observed-wall)<1e-8
screen=instability_rows(prior);decision=followup_plan(prior)
read_result=dict(label=source_label,completed=True,raw_saved_summary_sha256=hashlib.sha256(prior_raw).hexdigest(),rank_count=64,samples=len(samples),checks=len(checks),rows=screen,speed=prior['speed'],followup=decision,scope='Read-only retained logs; fg02 was already terminal and is not rerun.')
(evidence/'routeb992-fg02-recount.json').write_text(json.dumps(read_result,indent=2));print(json.dumps(read_result),flush=True)
active=json.loads((evidence/args['build_identity']).read_text());assert active['revision']==args['expected_revision']
build=active['build'];assert build==base+'/routeb992/off'
original_active=(evidence/'active-build.json').read_bytes()
path=build+'/alltoall_grouproutes-v1';digest='190708d40d62a87dc95330f01f7d42a0d6d8b431676755abacc485c41930a438'
rows=fanout('sha256sum '+shlex.quote(path),timeout=30,label='period-boundary03-driver-identity')
assert all(artifact_sha256(base64.b64decode(row['stdout']).decode(),path)==digest for row in rows)
next_case=dict(label=label,driver='alltoall_grouproutes-v1',mode='perf',send_window=1,primary_1024=768,group_plan='768:768:768:768',batches=decision['batches'],iterations=decision['iterations'],scan_plan=decision['scan_plan'])
assert not (evidence/'cases'/(label+'-config.json')).exists(),'follow-up evidence exists; no replay'
next_args=dict(args,cases=[next_case]);next_path=evidence/'routeb992-period-boundary03-args.json';next_path.write_text(json.dumps(next_args))
subprocess.run([sys.executable,str(Path(__file__).parent/'measure_grouproutes.py'),'--args-file',str(next_path)],check=True)
subprocess.run([sys.executable,str(Path(__file__).parent/'audit_grouproutes.py'),'--args-file',str(next_path)],check=True)
summary=json.loads((evidence/'cases'/(label+'-summary.json')).read_text());assert summary['status']=='PASS'
result=dict(label=label,library_revision=args['expected_revision'],grouproutes_driver_sha256=digest,boundary=boundary_summary(summary,decision['mode']),speed=summary['speed'],scope='OFF attribution to observed stability boundary only; same driver/Host/kernel, serial fresh MPI/comm, original Check/probe/i0 sync preserved. No W2, no Delta, no catchup candidate.')
payload=json.dumps(result,indent=2);(evidence/'routeb992-period-boundary03.json').write_text(payload)
p=cloud(0,'cat > '+shared+'/summary/routeb992-period-boundary03.json',payload.encode());assert p.returncode==0
assert (evidence/'active-build.json').read_bytes()==original_active
print(json.dumps(result),flush=True)
