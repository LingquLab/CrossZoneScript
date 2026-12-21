"""Serial late53 qualification then fixed-period budget controls; reuse only verified completed steps."""
from settings import load_request,evidence_dir
from pathlib import Path
from late53_identity import REVISION
from late53_audit import verify_completed_logs
import json,subprocess,sys,time,re
args,config=load_request();e=evidence_dir(config);started=time.monotonic()
original_active=(e/'active-build.json').read_bytes()
assert args['expected_revision']==REVISION and args['build_identity']=='late53-off-build.json'
assert args['cases'] and any(case['mode']=='check' for case in args['cases'])
for case in args['cases']:
    assert re.fullmatch('[A-Za-z0-9_.-]+',case['label'])
    assert case['driver']=='alltoall_late53-v1' and case['send_window']==1 and case['primary_1024']==768 and case['group_plan']=='768:768:768:768'
    if case['mode']=='perf':
        fields=[item.split(',') for item in case['scan_plan'].split(';')]
        assert len(fields)==6 and [f[6] for f in fields]==['unset','0','100','200','400','unset']
        assert len({(f[2],f[3]) for f in fields})==1 and (fields[0][2],fields[0][3]) in [('875','1575'),('800','1450')]
        assert case['batches']==4 and case['iterations']==50
subprocess.run([sys.executable,str(Path(__file__).parent/'prepare_late53_driver.py'),*sys.argv[1:]],check=True)
completed=[]
for case in args['cases']:
    summary_path=e/'cases'/(case['label']+'-summary.json')
    if summary_path.exists():
        summary=json.loads(summary_path.read_text());saved=json.loads((e/'cases'/(case['label']+'-config.json')).read_text())
        assert summary['status']=='PASS' and summary['case']==case and saved['revision']==REVISION and saved['case']==case,'previous failure or different case; no replay'
        text='\n'.join((e/'cases'/case['label']/('rank'+str(rank)+'.log')).read_text() for rank in range(64))
        assert verify_completed_logs(text,case),'completed case evidence incomplete; do not rerun automatically'
        print(json.dumps(dict(label=case['label'],reused_verified_completed_case=True)),flush=True)
    else:
        request=dict(args,cases=[case]);request_path=e/(case['label']+'-args.json');request_path.write_text(json.dumps(request))
        subprocess.run([sys.executable,str(Path(__file__).parent/'measure_late53.py'),'--args-file',str(request_path)],check=True)
        subprocess.run([sys.executable,str(Path(__file__).parent/'audit_late53.py'),'--args-file',str(request_path)],check=True)
    completed.append(case['label'])
assert (e/'active-build.json').read_bytes()==original_active
result=dict(library_revision=REVISION,completed_cases=completed,phase_wall_s=time.monotonic()-started,scope='Independent Host driver preparation plus serial qualification/control pipeline. Product Host/kernel never rebuilt here; completed cases reused only after exact configuration and full retained-log checks. No ON, W2, Delta expansion or extra budget scan.')
(e/'late53-phase01-summary.json').write_text(json.dumps(result,indent=2));print(json.dumps(result),flush=True)
