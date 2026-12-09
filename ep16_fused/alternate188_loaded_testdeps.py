"""Copy the import-verified pytest module closure, no distribution metadata assumptions."""
import pathlib,runpy,shlex,subprocess,tempfile
from transport import find_ssh
SOURCE=r'''
import importlib.util,pathlib,sys,tarfile
import pytest
roots={name.split('.')[0] for name,m in list(sys.modules.items()) if getattr(m,'__file__',None) and 'site-packages' in str(m.__file__)}
assert 'pytest' in roots and '_pytest' in roots
paths={}
for name in roots:
 spec=importlib.util.find_spec(name)
 if not spec or not spec.origin or spec.origin in ('built-in','frozen'):continue
 p=pathlib.Path(spec.origin)
 if 'site-packages' not in str(p):continue
 if p.name=='__init__.py':p=p.parent
 paths[p.name]=p
with tarfile.open(fileobj=sys.stdout.buffer,mode='w|',dereference=True) as archive:
 for name,p in paths.items():archive.add(p,arcname=name)
'''
TARGET=r'''
import json,pathlib,sys,tarfile
root=pathlib.Path('/root/deepep-build-validation/ep16-fused-rdma-a2c66dc-host188-v2');assert not (root/'bs512-noprof-v2').exists()
d=root/'test-deps-v2';assert not d.exists();d.mkdir()
with tarfile.open(fileobj=sys.stdin.buffer,mode='r|') as tar:tar.extractall(d,filter='data')
assert (d/'pytest/__init__.py').is_file() and (d/'_pytest/__init__.py').is_file()
print(json.dumps({'device_launch':False,'import_verified_dependency_copy':'PASS','private_target':str(d),'module_count':len(list(d.iterdir()))},separators=(',',':')))
'''
with tempfile.TemporaryFile() as archive:
 p=subprocess.run([*find_ssh('90.90.93.184'),'/root/deepep-build-validation/ep16-compare-a2c66dc-755a14e5-host184-v1/fixed-compare-v4/candidate-runtime/bin/python -'],input=SOURCE.encode(),stdout=archive,stderr=subprocess.PIPE,timeout=90)
 if p.returncode:raise RuntimeError('Import-verified donor archive failed: '+p.stderr.decode(errors='replace')[-900:])
 assert archive.tell()<50*1024*1024;archive.seek(0)
 p=subprocess.run([*find_ssh('90.90.93.188'),'python3 -c '+shlex.quote(TARGET)],stdin=archive,capture_output=True,text=True,timeout=120)
 if p.returncode:raise RuntimeError(p.stderr[-800:])
 print(p.stdout.strip(),flush=True)
runpy.run_path(str(pathlib.Path(__file__).with_name('run_alternate188_v4.py')),run_name='__main__')
