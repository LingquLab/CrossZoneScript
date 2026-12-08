"""Isolated exact-revision compilation on three hosts; all artifacts remain green."""
import concurrent.futures,hashlib,json,runpy,subprocess,tempfile
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
REV='b638b01403bb10292dda72cfd42f17de948612b3'
configs=[dict(host='90.90.93.81',cann='/usr/local/Ascend/cann-9.3.0',sdk='/root/deepep-build-validation/polish-host81-frozenA-env-v1/sdk',python='/home/miniforge3/envs/tyf_py311/bin/python',third_party='/root/deepep-build-validation/baseline807-host81-6473-v1/source/third-party'),dict(host='90.90.93.79',cann='/usr/local/Ascend/cann-9.2.T101',sdk=None,python='/root/miniforge3/envs/py311_luya/bin/python',third_party='/root/deepep-build-validation/ep16-2x8p-c93976d418b9-host79-v1/source/third-party'),dict(host='90.90.93.188',cann='/usr/local/Ascend/cann-9.2.T101',sdk='/root/deepep-build-validation/frozen-A-sdk-host188-v1/shmem',python='/root/deepep-build-validation/ubx-ep16-combine-profile-a844da6-host188-v1/build-env/bin/python',third_party='/root/deepep-build-validation/ep16-2x8p-5abd8cb157e1-host188-cann93-v1/source/third-party')]
with tempfile.TemporaryDirectory(prefix='wave-source-') as tmp:
 repo=Path(tmp)/'repo'
 q=subprocess.run(['git','clone','--depth','1','--branch','codex/ubx-ep16-largebs-urma-base','https://github.com/qizhiliu0639/DeepEP.git',str(repo)],capture_output=True,timeout=120)
 assert q.returncode==0,'Pinned source acquisition failed'
 assert subprocess.check_output(['git','-C',str(repo),'rev-parse','HEAD'],text=True).strip()==REV
 archive=subprocess.check_output(['git','-C',str(repo),'archive','--format=tar',REV])
# The .79 host has no SHMEM installation. Keep the SDK transfer entirely green
# and unpack only into the fresh task directory; never modify a shared SDK.
sdk_source='/root/deepep-build-validation/frozen-A-sdk-host188-v1/shmem'
sdk_query=subprocess.run([*find_ssh('90.90.93.188'),'tar -C '+sdk_source+' -czf - .'],capture_output=True,timeout=120)
assert sdk_query.returncode==0 and 0<len(sdk_query.stdout)<256*(1<<20),'Private SDK archive acquisition failed'
sdk_archive=sdk_query.stdout
remote=(HERE/'remote_compile.py').read_text()
def build(cfg):
 cfg=dict(cfg);cfg['revision']=REV;cfg['root']='/root/deepep-build-validation/ep16-wave-compile-'+REV[:7]+'-host'+cfg['host'].rsplit('.',1)[1]+'-v1'
 try:
  pref=find_ssh(cfg['host'])
  q=subprocess.run([*pref,'mkdir '+cfg['root']+' && mkdir '+cfg['root']+'/source && tar -xf - -C '+cfg['root']+'/source'],input=archive,capture_output=True,timeout=120)
  assert q.returncode==0,'Fresh root upload failed; inspect state before continuation'
  if cfg['host'].endswith('.79'):
   cfg['sdk']=cfg['root']+'/sdk'
   q=subprocess.run([*pref,'mkdir '+cfg['sdk']+' && tar -xzf - -C '+cfg['sdk']],input=sdk_archive,capture_output=True,timeout=120)
   assert q.returncode==0,'Private SDK upload failed; inspect state before continuation'
   cfg['sdk_copy_source_host']='90.90.93.188'
  code='import sys\nsys.argv=["remote_compile",'+repr(json.dumps(cfg))+']\n'+remote
  q=subprocess.run([*pref,'python3 -'],input=code,capture_output=True,text=True,timeout=1800)
  Path('wave-compile-host'+cfg['host'].rsplit('.',1)[1]+'.stdout.log').write_text(q.stdout)
  Path('wave-compile-host'+cfg['host'].rsplit('.',1)[1]+'.stderr.log').write_text(q.stderr)
  report=json.loads(q.stdout);report['remote_exit_code']=q.returncode;return report
 except Exception as exc:return dict(host=cfg['host'],root=cfg['root'],revision=REV,status='INCOMPLETE',error_type=type(exc).__name__,device_launch=False)
with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:rows=list(pool.map(build,configs))
report=dict(revision=REV,source_archive_sha256=hashlib.sha256(archive).hexdigest(),device_launch=False,environments=rows)
Path('wave-three-host-compile-result.json').write_text(json.dumps(report,indent=2))
text=json.dumps(report,separators=(',',':'));assert len(text.encode())<28000
print(text)
assert all(r.get('status')=='PASS' for r in rows),'Compile matrix incomplete; inspect saved per-host receipts without replay; never signal occupying processes'
