import pathlib,json,subprocess,hashlib,os,datetime,platform,shlex
B=pathlib.Path('/root/deepep-build-validation');D=B/('polish81-private-inventory-'+HOST.rsplit('.',1)[-1]+'-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ'));D.mkdir(parents=True)
def sha(p):
 h=hashlib.sha256()
 with p.open('rb') as f:
  for data in iter(lambda:f.read(1048576),b''):h.update(data)
 return h.hexdigest()
def file(p):
 p=pathlib.Path(p)
 if not p.is_file():return None
 return dict(path=str(p),realpath=str(p.resolve()),bytes=p.stat().st_size,sha256=sha(p))
def run(args,timeout=25):
 try:
  p=subprocess.run(args,capture_output=True,text=True,timeout=timeout);return dict(exit=p.returncode,stdout=p.stdout,stderr=p.stderr[-600:])
 except Exception as e:return dict(exit=None,error=str(e)[:250])
o=dict(host=HOST,observed_UTC=datetime.datetime.now(datetime.timezone.utc).isoformat(),read_only_inventory=True,no_device_query=True,no_npu_initialization=True,report_root=str(D),system=dict(machine=platform.machine(),glibc=platform.libc_ver(),release=platform.release()))
for path in ['/etc/os-release','/usr/local/Ascend/driver/version.info','/usr/local/Ascend/firmware/version.info']:
 p=pathlib.Path(path)
 if p.is_file():o.setdefault('system_metadata',{})[path]=p.read_text(errors='replace')[:1800]
roots=[pathlib.Path('/root'),pathlib.Path('/opt'),pathlib.Path('/home'),pathlib.Path('/usr/local')]
py_paths=set();artifacts=[];cann_roots=set()
for root in roots:
 if not root.is_dir():continue
 scanned=0
 for parent,dirs,files in os.walk(root,followlinks=False):
  p=pathlib.Path(parent);depth=len(p.relative_to(root).parts);scanned+=1
  dirs[:]=[d for d in dirs if d not in ['.git','node_modules','.cache','.ssh','proc','outputs','PROF','lib','lib64','site-packages','include','__pycache__']]
  if depth>=5:dirs[:]=[]
  if scanned>18000:break
  for name in files:
   if name in ['python3.11','python'] and p.name=='bin':py_paths.add(str(p/name))
   if name=='set_env.sh' and ('cann' in str(p).lower() or 'ascend-toolkit' in str(p)):cann_roots.add(str(p))
   if name.endswith(('.whl','.run')) and any(x in name.lower() for x in ['torch','python','cann','ascend','ops','devkit']) and len(artifacts)<40:
    q=p/name
    if q.stat().st_size<4000000000:artifacts.append(file(q))
py_paths.update(p for p in ['/usr/bin/python3.11','/usr/local/bin/python3.11','/root/ep8flow/bin/python'] if pathlib.Path(p).exists())
o['python_candidates']=[]
probe="""import sys,json,sysconfig,importlib.metadata as m,importlib.util
r=dict(executable=sys.executable,version=sys.version.split()[0],soabi=sysconfig.get_config_var('SOABI'),prefix=sys.prefix,base_prefix=sys.base_prefix,packages={})
for n in ['torch','torch-npu','numpy','pip','setuptools']:
 try:
  d=m.distribution(n);r['packages'][n]=dict(version=d.version,location=str(d.locate_file('')),metadata_path=str(d._path))
 except m.PackageNotFoundError:r['packages'][n]=None
print(json.dumps(r))
"""
for py in sorted(py_paths)[:18]:
 v=run([py,'-c',probe],20)
 try:detail=json.loads(v.get('stdout','').splitlines()[-1])
 except Exception:detail=v
 o['python_candidates'].append(dict(path=py,binary=file(py),detail=detail))
# Explicit caches only; no unbounded traversal or arbitrary metadata export.
for root in ['/root/.cache/pip/wheels','/root/wheels','/tmp/wheels','/opt/wheels','/home/c00950756/packages']:
 p=pathlib.Path(root)
 if not p.is_dir():continue
 for i,q in enumerate(p.rglob('*.whl')):
  if i>=35 or len(artifacts)>=60:break
  if any(x in q.name.lower() for x in ['torch','numpy','ascend','python']):artifacts.append(file(q))
o['package_artifacts']=artifacts
cann_roots.update(p for p in ['/home/c00950756/CANN-9.3.0-B070/cann-9.3.0','/usr/local/Ascend/cann-9.3.0'] if pathlib.Path(p).is_dir())
o['cann_candidates']=[]
for root in sorted(cann_roots)[:8]:
 p=pathlib.Path(root);item=dict(root=root,metadata={},identity_files=[])
 for rel in ['compiler/version.info','version.info','runtime/version.info','opp/version.info','ops/version.info','ascend_toolkit_install.info']:
  q=p/rel
  if q.is_file():item['metadata'][rel]=q.read_text(errors='replace')[:1700]
 for rel in ['set_env.sh','lib64/libascendcl.so','lib64/libruntime.so','compiler/ccec_compiler/bin/bisheng','opp/built-in/op_impl/ai_core/tbe/config/ascend950/aic-ascend950-ops-info.json']:
  f=file(p/rel)
  if f:item['identity_files'].append(f)
 # Inventory component links and version files, not device state.
 item['top_entries']=[dict(name=q.name,realpath=str(q.resolve())) for q in list(p.iterdir())[:30]]
 o['cann_candidates'].append(item)
if HOST!='90.90.93.81':
 r=B/'ep16-2x8p-468f7adcc4b5-host79-v1'
 o['validated_source_artifacts']=[]
 if HOST.endswith('.79') and (r/'build-result.json').exists():
  build=json.loads((r/'build-result.json').read_text());o['source_build']={k:build.get(k) for k in ['revision','native_revision','wheel_sha256','cann_root','SHMEM_ROOT','python','package_selected_by_test']}
  o['validated_source_artifacts'].append(file(build['wheel']))
  sdk=pathlib.Path(build['SHMEM_ROOT']);o['sdk_files']=[file(sdk/'deepep-sdk.json')]+[file(sdk/'lib'/n) for n in ['libshmem.so','libshmem_utils.so','aclshmem_bootstrap_config_store.so','aclshmem_bootstrap_uid.so']]
  o['source_script_files']=[file(r/'source/tests/elastic'/n) for n in ['test_ep_low_latency.py','test_dispatch.py']]
 elif HOST.endswith('.188'):
  sdk=B/'frozen-A-sdk-host188-v1/shmem';o['sdk_files']=[file(sdk/'deepep-sdk.json')]+[file(sdk/'lib'/n) for n in ['libshmem.so','libshmem_utils.so','aclshmem_bootstrap_config_store.so','aclshmem_bootstrap_uid.so']]
(D/'inventory.json').write_text(json.dumps(o,indent=2));print(json.dumps(o,separators=(',',':')))
