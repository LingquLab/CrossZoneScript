"""Copy known test-only Python dependencies into the private runtime, then resume preflight."""
import pathlib,runpy,shlex,subprocess,tempfile
from transport import find_ssh
SOURCE=r'''
import importlib.util,pathlib,sys,tarfile
assert importlib.util.find_spec('pytest') is not None, 'Tested donor runtime must contain pytest'
names=['pytest','_pytest','pluggy','iniconfig','packaging','pygments','exceptiongroup','tomli']
with tarfile.open(fileobj=sys.stdout.buffer,mode='w|',dereference=True) as t:
 for name in names:
  spec=importlib.util.find_spec(name)
  if spec is None:continue
  p=pathlib.Path(spec.origin);p=p.parent if p.name=='__init__.py' else p
  t.add(p,arcname=p.name)
  if name=='_pytest':continue
  for metadata in p.parent.glob(name+'-*.dist-info'):t.add(metadata,arcname=metadata.name)
'''
TARGET=r'''
import json,pathlib,sys,tarfile
root=pathlib.Path('/root/deepep-build-validation/ep16-fused-rdma-a2c66dc-host188-v2');assert not (root/'bs512-noprof-v2').exists(),'Check prior test before resuming'
site=root/'runtime/lib/python3.11/site-packages';assert site.is_dir()
with tarfile.open(fileobj=sys.stdin.buffer,mode='r|') as t:t.extractall(site,filter='data')
assert (site/'pytest/__init__.py').is_file() and (site/'_pytest/__init__.py').is_file()
print(json.dumps({'private_test_dependencies':'COPIED','device_launch':False,'site':str(site)},separators=(',',':')))
'''
with tempfile.TemporaryFile() as archive:
 p=subprocess.run([*find_ssh('90.90.93.184'),'/root/deepep-build-validation/ep16-compare-a2c66dc-755a14e5-host184-v1/fixed-compare-v4/candidate-runtime/bin/python -'],input=SOURCE.encode(),stdout=archive,stderr=subprocess.PIPE,timeout=60)
 assert p.returncode==0,'Dependency archive failed'
 assert archive.tell()<30*1024*1024,'Dependency archive too large';archive.seek(0)
 p=subprocess.run([*find_ssh('90.90.93.188'),'python3 -c '+shlex.quote(TARGET)],stdin=archive,capture_output=True,text=True,timeout=90)
 if p.returncode:raise RuntimeError(p.stderr[-700:])
 print(p.stdout.strip(),flush=True)
runpy.run_path(str(pathlib.Path(__file__).with_name('run_alternate188_v2.py')),run_name='__main__')
