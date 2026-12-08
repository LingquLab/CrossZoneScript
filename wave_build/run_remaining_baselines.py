"""Three hosts each run one BS and five modes, fifteen total comparisons."""
import concurrent.futures,json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
REMOTE=(HERE/'remote_run_five_bench.py').read_text();CHECKER=(HERE/'check_npu_status.py').read_text()
def execute(pair):
 host,bs=pair
 root='/root/deepep-build-validation/ep16-five-bench-f2d2240-host'+host.rsplit('.',1)[1]+'-bs'+str(bs)+'-v1'
 code='VERSIONS=["baseline"]\nROOT='+repr(root)+'\nCHECKER='+repr(CHECKER)+'\n'+REMOTE
 try:
  q=subprocess.run([*find_ssh(host),'python3 -'],input=code,capture_output=True,text=True,timeout=6000)
  Path('five-benchmark-'+host.rsplit('.',1)[1]+'.stdout.log').write_text(q.stdout)
  Path('five-benchmark-'+host.rsplit('.',1)[1]+'.stderr.log').write_text(q.stderr)
  d=json.loads(q.stdout);d['remote_exit_code']=q.returncode
  # Full per-rank error metrics stay in green receipts; export bounded aggregates.
  for value in d.get('correctness',{}).values():
   errors=[v for v in value.pop('model_errors',[]) if v]
   if errors:
    value['model_error_max_abs']=max(v['max_abs'] for v in errors)
    value['model_error_max_relative']=max(v['max_relative_nonzero'] for v in errors)
    value['model_error_max_normalized_l2']=max((v['normalized_l2'] for v in errors if v.get('normalized_l2') is not None),default=None)
    value['model_error_min_cosine']=min((v['cosine'] for v in errors if v.get('cosine') is not None),default=None)
  return d
 except Exception as exc:return dict(host=host,bs=bs,root=root,status='INCOMPLETE',error_type=type(exc).__name__)
with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:rows=list(pool.map(execute,[('90.90.93.79',256),('90.90.93.188',512)]))
report=dict(planned_cases=2,environments=rows)
Path('baseline-remaining-benchmark-result.json').write_text(json.dumps(report,indent=2))
text=json.dumps(report,separators=(',',':'));assert len(text.encode())<30000
print(text)
assert all(r.get('status') in ('PASS','SUBSET_PASS') for r in rows),'Remaining baseline benchmarks incomplete; inspect saved receipts and active processes without replay; never signal occupying processes'
