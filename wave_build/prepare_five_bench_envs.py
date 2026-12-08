"""Prepare the 15-case matrix; no device workload in this phase."""
import concurrent.futures,json,runpy,subprocess,tempfile
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
WAVE='f2d2240c7c3c4c1d10bb67c4a2d391226f739dd8';BASE='a58af67c438e689ee9de3e3348a3c2e519513834'
configs=[dict(host='90.90.93.81',bs=128,cann='/usr/local/Ascend/cann-9.3.0',sdk='/root/deepep-build-validation/polish-host81-frozenA-env-v1/sdk',python='/home/miniforge3/envs/tyf_py311/bin/python',third_party='/root/deepep-build-validation/baseline807-host81-6473-v1/source/third-party'),dict(host='90.90.93.79',bs=256,cann='/usr/local/Ascend/cann-9.2.T101',sdk='/root/deepep-build-validation/ep16-wave-compile-b638b01-host79-v1/sdk',python='/root/miniforge3/envs/py311_luya/bin/python',third_party='/root/deepep-build-validation/ep16-2x8p-c93976d418b9-host79-v1/source/third-party'),dict(host='90.90.93.188',bs=512,cann='/usr/local/Ascend/cann-9.2.T101',sdk='/root/deepep-build-validation/frozen-A-sdk-host188-v1/shmem',python='/root/deepep-build-validation/ubx-ep16-combine-profile-a844da6-host188-v1/build-env/bin/python',third_party='/root/deepep-build-validation/ep16-2x8p-5abd8cb157e1-host188-cann93-v1/source/third-party')]
archives={}
for label,branch,rev in [('wave','codex/ubx-ep16-largebs-urma-base',WAVE),('baseline','codex/ubx-ep16-largebs-combine-roce-latest',BASE)]:
 with tempfile.TemporaryDirectory(prefix='bench-source-') as temp:
  repo=Path(temp)/'repo'
  q=subprocess.run(['git','clone','--depth','1','--branch',branch,'https://github.com/qizhiliu0639/DeepEP.git',str(repo)],capture_output=True,timeout=120);assert q.returncode==0
  assert subprocess.check_output(['git','-C',str(repo),'rev-parse','HEAD'],text=True).strip()==rev
  archives[label]=subprocess.check_output(['git','-C',str(repo),'archive','--format=tar',rev])
remote=(HERE/'remote_prepare_five_bench.py').read_text()
def prepare(cfg):
 cfg=dict(cfg,wave_revision=WAVE,baseline_revision=BASE)
 cfg['root']='/root/deepep-build-validation/ep16-five-bench-'+WAVE[:7]+'-host'+cfg['host'].rsplit('.',1)[1]+'-bs'+str(cfg['bs'])+'-v1'
 try:
  pref=find_ssh(cfg['host'])
  q=subprocess.run([*pref,'mkdir '+cfg['root']],capture_output=True,timeout=30);assert q.returncode==0,'Fresh root creation failed; inspect before continuation'
  for label,data in archives.items():
   target=cfg['root']+'/'+label+'-source'
   q=subprocess.run([*pref,'mkdir '+target+' && tar -xf - -C '+target],input=data,capture_output=True,timeout=120);assert q.returncode==0
  code='import sys\nsys.argv=["prepare",'+repr(json.dumps(cfg))+']\n'+remote
  q=subprocess.run([*pref,'python3 -'],input=code,capture_output=True,text=True,timeout=3300)
  Path('five-bench-prepare-'+cfg['host'].rsplit('.',1)[1]+'.stdout.log').write_text(q.stdout)
  Path('five-bench-prepare-'+cfg['host'].rsplit('.',1)[1]+'.stderr.log').write_text(q.stderr)
  result=json.loads(q.stdout);result['remote_exit_code']=q.returncode;return result
 except Exception as exc:return dict(host=cfg['host'],bs=cfg['bs'],root=cfg['root'],status='FAIL',error_type=type(exc).__name__,device_launch=False)
with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:rows=list(pool.map(prepare,configs))
report=dict(device_launch=False,planned_cases=15,environments=rows)
Path('five-bench-prepare-result.json').write_text(json.dumps(report,indent=2))
text=json.dumps(report,separators=(',',':'));assert len(text.encode())<22000
print(text)
assert all(r['status']=='PREPARED' for r in rows),'Benchmark environment preparation incomplete; inspect saved receipts without replay'
