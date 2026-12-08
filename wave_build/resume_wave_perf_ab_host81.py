"""Resume never-launched candidate benchmarks using preserved compiled runtimes."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
rows=[]
for name,versions in [('join',['direct']),('batch',['direct','4x4','reduce8','pairfold'])]:
 root='/root/deepep-build-validation/ep16-wave-perf-ab-3be6396-host81-bs128-v1/'+name
 code='ROOT='+repr(root)+'\nVERSIONS='+repr(versions)+'\nCHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\n'+(HERE/'remote_run_five_bench.py').read_text()
 q=subprocess.run([*find_ssh('90.90.93.81'),'python3 -'],input=code,capture_output=True,text=True,timeout=4200)
 Path('perf-ab-'+name+'.stdout.log').write_text(q.stdout);Path('perf-ab-'+name+'.stderr.log').write_text(q.stderr)
 row=json.loads(q.stdout);row['variant']=name
 for value in row.get('correctness',{}).values():value.pop('model_errors',None)
 rows.append(row)
 if q.returncode:break
report=dict(bs=128,profiling=False,compile_status='PASS',cases=rows)
Path('perf-ab-result.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report,separators=(',',':')))
assert all(r['status'] in ('PASS','SUBSET_PASS') for r in rows) and len(rows)==2,'A/B incomplete; inspect saved state and never signal occupying processes'
