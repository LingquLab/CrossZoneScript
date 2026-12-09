"""Download test-only wheels on authorized .188, transfer inside green, inspect .84 startup."""
import concurrent.futures,hashlib,json,pathlib,shlex,subprocess
from transport import find_ssh

def remote(host,code,timeout=90):
 p=subprocess.run([*find_ssh(host),'python3 -'],input=code,text=True,capture_output=True,timeout=timeout)
 pathlib.Path('via188-'+host+'.stdout.log').write_text(p.stdout,encoding='utf-8')
 pathlib.Path('via188-'+host+'.stderr.log').write_text(p.stderr,encoding='utf-8')
 if p.returncode:raise RuntimeError('Remote phase failed on '+host+': '+p.stderr[-1100:])
 return json.loads(p.stdout)

DIAG=r'''
import json,pathlib,re
root=pathlib.Path('/root/deepep-build-validation/ep16-fused-rdma-a2c66dc-host84-v1/ll-st-bs32-m256-clock-v1')
r=json.loads((root/'test-receipt.json').read_text());assert r['status']=='FAIL'
logs={name:(root/name).read_text(errors='replace').splitlines() for name in ['test.stdout.log','test.stderr.log']}
selected=[]
for name,lines in logs.items():
 for i,line in enumerate(lines):
  if re.search(r'HOST_STORE|LL ST|Traceback|Error:|Address already|EADDRINUSE|Process 0|server|rank=0',line,re.I):
   selected.append({'file':name,'line':i+1,'text':line[:380]})
print(json.dumps({'host':'90.90.93.84','read_only':True,'startup_evidence':selected[:28],'last_errors':selected[-4:]}))
'''
DOWNLOAD=r'''
import hashlib,json,pathlib,subprocess,tarfile
root=pathlib.Path('/root/deepep-build-validation/ep16-fused-rdma-testdeps-a2c66dc-v1');root.mkdir(exist_ok=True)
receipt=root/'download-receipt.json'
if receipt.exists():
 r=json.loads(receipt.read_text());assert r['status']=='DOWNLOADED','Inspect partial download instead of replay'
 assert hashlib.sha256(pathlib.Path(r['archive']).read_bytes()).hexdigest()==r['sha256']
 print(json.dumps(r));raise SystemExit
py=None
for path in ['/root/miniforge3/envs/py311_luya/bin/python','/home/miniforge3/envs/tyf_py311/bin/python','/root/miniforge3/bin/python','/usr/bin/python3']:
 if not pathlib.Path(path).is_file():continue
 q=subprocess.run([path,'-m','pip','--version'],capture_output=True,timeout=20)
 if q.returncode==0:py=path;break
assert py,'No existing pip interpreter found on .188'
r={'host':'90.90.93.188','status':'DOWNLOADING','python':py,'installs':False};receipt.write_text(json.dumps(r))
wheel=root/'wheels';wheel.mkdir(exist_ok=True)
args=[py,'-m','pip','download','--disable-pip-version-check','--no-input','--only-binary=:all:','--python-version','3.11','--index-url','https://pypi.org/simple','--trusted-host','pypi.org','--trusted-host','files.pythonhosted.org','--timeout','20','--retries','1','--dest',str(wheel),'pytest==8.3.5']
with (root/'download.stdout.log').open('w') as out,(root/'download.stderr.log').open('w') as err:q=subprocess.run(args,stdout=out,stderr=err,timeout=240)
if q.returncode:
 r.update(status='FAIL',exit_code=q.returncode);receipt.write_text(json.dumps(r));raise RuntimeError('pytest download failed; logs preserved on .188')
files=list(wheel.glob('*.whl'));assert files and all(p.name.endswith('-none-any.whl') for p in files)
archive=root/'testdeps.tar.gz'
with tarfile.open(archive,'w:gz') as out:
 for p in files:out.add(p,arcname=p.name)
r.update(status='DOWNLOADED',archive=str(archive),sha256=hashlib.sha256(archive.read_bytes()).hexdigest(),bytes=archive.stat().st_size,wheels=[p.name for p in files],tls='command-local pip trusted-host pypi.org/files.pythonhosted.org');receipt.write_text(json.dumps(r));print(json.dumps(r))
'''
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
 jobs={'host84':pool.submit(remote,'90.90.93.84',DIAG),'download188':pool.submit(remote,'90.90.93.188',DOWNLOAD,310)}
 results={}
 for name,job in jobs.items():
  try:results[name]=job.result()
  except Exception as exc:results[name]={'status':'FAIL','error':str(exc)[:1200]}
if results['download188'].get('status')=='DOWNLOADED':
 d=results['download188'];payload=pathlib.Path('testdeps-via188.tar.gz')
 with payload.open('wb') as out:
  p=subprocess.run([*find_ssh('90.90.93.188'),'cat '+shlex.quote(d['archive'])],stdout=out,stderr=subprocess.PIPE,timeout=60)
 assert p.returncode==0 and payload.stat().st_size==d['bytes'] and hashlib.sha256(payload.read_bytes()).hexdigest()==d['sha256']
 receive=r'''
import hashlib,io,json,pathlib,sys,tarfile,zipfile
root=pathlib.Path('/root/deepep-build-validation/ep16-fused-rdma-a2c66dc-host184-v1/ll-st-bs32-m256-clock-v1')
assert json.loads((root/'test-receipt.json').read_text())['status']=='FAIL'
receipt=root/'testdeps-via188-receipt.json';assert not receipt.exists(),'Inspect prior transfer before repeating'
data=sys.stdin.buffer.read(8000000);assert len(data)==SIZE and hashlib.sha256(data).hexdigest()==SHA
pure=root/'runtime/lib/python3.11/site-packages';assert pure.is_dir()
assert not (pure/'pytest').exists() and not (pure/'_pytest').exists()
(root/'testdeps-via188.tar.gz').write_bytes(data)
installed=[]
with tarfile.open(fileobj=io.BytesIO(data),mode='r:gz') as archive:
 for m in archive:
  assert m.isfile() and '/' not in m.name and m.name.endswith('-none-any.whl')
  if m.name.lower().startswith('packaging-'):continue
  with zipfile.ZipFile(io.BytesIO(archive.extractfile(m).read())) as wheel:
   assert all(not n.startswith('/') and '..' not in pathlib.PurePosixPath(n).parts and not n.endswith(('.so','.pyd')) for n in wheel.namelist())
   for n in wheel.namelist():assert not (pure/n).is_file(),'Do not overwrite installed dependency files'
   wheel.extractall(pure)
  installed.append(m.name)
receipt.write_text(json.dumps({'status':'TRANSFERRED','source_host':'90.90.93.188','sha256':SHA,'task_runtime_only':True,'wheels':installed}));print(json.dumps({'status':'TRANSFERRED','wheels':installed}))
'''
 code='SIZE='+repr(d['bytes'])+'\nSHA='+repr(d['sha256'])+'\n'+receive
 with payload.open('rb') as data:
  p=subprocess.run([*find_ssh('90.90.93.184'),'python3 -c '+shlex.quote(code)],stdin=data,capture_output=True,timeout=70)
 pathlib.Path('testdeps-transfer184.stdout.log').write_bytes(p.stdout);pathlib.Path('testdeps-transfer184.stderr.log').write_bytes(p.stderr)
 if p.returncode:results['transfer184']={'status':'FAIL','error':p.stderr.decode(errors='replace')[-900:]}
 else:results['transfer184']=json.loads(p.stdout)
print(json.dumps(results,separators=(',',':')))
if results['download188'].get('status')!='DOWNLOADED' or results.get('transfer184',{}).get('status')!='TRANSFERRED':raise SystemExit(1)
