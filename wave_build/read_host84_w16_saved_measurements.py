"""Recover already-written measurements after SIGTERM; no device launch."""
import runpy,subprocess,json
from pathlib import Path
HERE=Path(__file__).resolve().parent
code=r'''
import json
from pathlib import Path
root=Path('/root/deepep-build-validation/ep16-gate0-step1-host84-bs256-v2/measurements-p3-w16-screen-v1/4x4-urma-w16-o6')
out=root/'results/4x4-urma-w16-o6'
r=dict(read_only=True,device_launch=False,test_reexecuted=False,run_status='FAIL_SIGTERM',aggregates=[],correctness={})
for p in out.glob('bs-*-rank-mean.json'):
 d=json.loads(p.read_text());r['aggregates'].append({k:d.get(k) for k in ('bs','world','capacity','combine_version','wave_fm','wave_tokens','wave_clos_owners','slow_mean_us','med_mean_us','slow_p99_us','mean_us','p50_us','clock_quality','route_sha256','samples')})
files=list(out.glob('rank-*/bs-*-correctness.json'));rows=[json.loads(p.read_text()) for p in files]
r['correctness']=dict(files=len(files),pass_count=sum(x.get('correctness')=='PASS' for x in rows),matching_count=sum(x.get('combine_version')=='4x4' and x.get('wave_tokens')==16 and x.get('wave_fm')=='urma' and x.get('wave_clos_owners')==6 for x in rows))
r['rank_directories']=len(list(out.glob('rank-*')))
r['saved_file_counts']={pattern:len(list(out.glob(pattern))) for pattern in ('rank-*/*clock*.json','rank-*/*perf*.json','rank-*/*tim*.json')}
log=root/'4x4-urma-w16-o6-benchmark.log'
if not log.exists():log=root/'4x4-urma-w16-o6-benchmark.log'
lines=log.read_text(errors='replace').splitlines() if log.exists() else []
r['clock_warnings']=[s[:350] for s in lines if 'unverified' in s or 'late core' in s or 'overlapping iterations' in s][:4]
r['root_cause_tail']=[s[:300] for s in lines[-25:] if any(k in s for k in ('rank','exitcode','Signal','time','Root Cause'))]
r['complete_saved_evidence']=len(r['aggregates'])==1 and r['aggregates'][0].get('clock_quality')=='aligned' and r['correctness']['pass_count']==16 and r['correctness']['matching_count']==16
text=json.dumps(r,separators=(',',':'));assert len(text.encode())<=4096;print(text)
'''
ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
q=subprocess.run([*ssh,'python3 -'],input=code,capture_output=True,text=True,timeout=120)
Path('w16-saved.stderr.log').write_text(q.stderr);assert q.returncode==0,'Saved measurement read failed'
json.loads(q.stdout);print(q.stdout.strip())
