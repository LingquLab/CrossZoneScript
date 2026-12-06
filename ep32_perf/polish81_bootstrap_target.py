import pathlib,json,hashlib,tarfile,io,subprocess,os,shlex,traceback,datetime,zipfile
R=pathlib.Path('/root/deepep-build-validation/polish-host81-frozenA-env-v1');P=pathlib.Path('/home/miniforge3/envs/tyf_py311/bin/python');sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
assert not R.exists(),'Private target already exists; read state before any resume'
assert sha(P)=='e47a795c8343e8282105e384ffb0fd3cdeffb2d33d6fd3d1fcce46262e0259f6';assert hashlib.sha256(ARCHIVE_BYTES).hexdigest()==ARCHIVE_SHA
R.mkdir();(R/'verified-inputs.tar').write_bytes(ARCHIVE_BYTES)
s=dict(status='PREPARING_PRIVATE',root=str(R),device_launch=False,original_environment_modified=False,rollback='Remove only this task root after confirming no owned processes; leave original Python/CANN/driver unchanged',started_UTC=datetime.datetime.now(datetime.timezone.utc).isoformat())
def save():(R/'prepare-state.json').write_text(json.dumps(s,indent=2))
try:
 with tarfile.open(fileobj=io.BytesIO(ARCHIVE_BYTES)) as t:
  for m in t.getmembers():assert m.isfile() and not pathlib.PurePosixPath(m.name).is_absolute() and '..' not in pathlib.PurePosixPath(m.name).parts
  t.extractall(R)
 manifest=json.loads((R/'artifact-manifest.json').read_text())
 for f in manifest['files']:assert sha(R/f['target'])==f['sha256'] and (R/f['target']).stat().st_size==f['bytes']
 plan=dict(python_source=str(P),python_sha256=sha(P),artifacts=manifest['files'],commands=[[str(P),'-m','venv','--system-site-packages',str(R/'runtime')],[str(R/'runtime/bin/python'),'-m','pip','install','--no-index','--no-deps','--ignore-installed',str(R/'wheel/ascend_deepep-0.1.0.dev5-cp311-cp311-linux_x86_64.whl')]],cann_boundary='Original toolkit not yet privately matched; no device launch permitted',rollback=s['rollback']);(R/'preparation-plan.json').write_text(json.dumps(plan,indent=2));save()
 env=dict(os.environ,TORCH_DEVICE_BACKEND_AUTOLOAD='0',PYTHONNOUSERSITE='1',PIP_NO_INDEX='1',PIP_DISABLE_PIP_VERSION_CHECK='1')
 for i,cmd in enumerate(plan['commands']):
  s['phase']='private-venv' if i==0 else 'fixed-wheel-install';save();p=subprocess.run(cmd,env=env,capture_output=True,text=True,timeout=120);(R/('command-'+str(i)+'.log')).write_text(p.stdout+p.stderr);assert p.returncode==0,s['phase']+' failed'
 py=R/'runtime/bin/python'
 # Read metadata only; no torch import until CANN resolution is explicit.
 probe="import sys,sysconfig,json,importlib.metadata as m;print(json.dumps(dict(python=sys.version.split()[0],soabi=sysconfig.get_config_var('SOABI'),torch=m.version('torch'),torch_npu=m.version('torch-npu'),purelib=sysconfig.get_path('purelib'))))"
 p=subprocess.run([str(py),'-c',probe],env=env,capture_output=True,text=True,timeout=20);assert p.returncode==0,p.stderr[-200:];cpu=json.loads(p.stdout);assert (cpu['python'],cpu['soabi'],cpu['torch'],cpu['torch_npu'])==('3.11.18','cpython-311-x86_64-linux-gnu','2.11.0+cpu','2.11.0.post2')
 installed=pathlib.Path(cpu['purelib'])/'deep_ep';wheel=R/'wheel/ascend_deepep-0.1.0.dev5-cp311-cp311-linux_x86_64.whl'
 with zipfile.ZipFile(wheel) as z:
  for n in z.namelist():
   if n.startswith('deep_ep/') and (n.endswith('.so') or n.endswith('_build_info.json')):assert hashlib.sha256(z.read(n)).hexdigest()==sha(pathlib.Path(cpu['purelib'])/n)
 sdk=R/'sdk';libs={n:sha(sdk/'lib'/n) for n in ['libshmem.so','libshmem_utils.so','aclshmem_bootstrap_config_store.so','aclshmem_bootstrap_uid.so']};assert {n:sha(installed/'.libs'/n) for n in libs}==libs
 headers=lambda p:{str(x.relative_to(p)):sha(x) for x in p.rglob('*') if x.is_file() and x.suffix in ['.h','.hpp','.inc']}
 expected={}
 for part in ['include','src']:
  if (sdk/part).exists():expected.update({part+'/'+n:v for n,v in headers(sdk/part).items()})
 assert expected==headers(installed/'_kernel_src/shmem') and expected
 cann=pathlib.Path('/usr/local/Ascend/cann-9.3.0');local_version=(cann/'compiler/version.info').read_text();diff=dict(original=manifest['original_cann'],host81_root=str(cann),host81_compiler_version=local_version,version_text_equal=local_version==manifest['original_cann']['compiler_version'])
 (R/'cann-comparison.json').write_text(json.dumps(diff,indent=2));(R/'cpu-package-identity.json').write_text(json.dumps(dict(cpu=cpu,wheel_sha256=sha(wheel),sdk_manifest_sha256=sha(sdk/'deepep-sdk.json'),runtime_hashes=libs,jit_header_count=len(expected)),indent=2))
 # Hash package provenance records before any runtime import.
 record_code="import importlib.metadata as m,pathlib,json,hashlib;print(json.dumps({n:{'version':m.version(n),'metadata':str(m.distribution(n)._path),'record_sha256':hashlib.sha256((pathlib.Path(m.distribution(n)._path)/'RECORD').read_bytes()).hexdigest()} for n in ['torch','torch-npu']}))"
 v=subprocess.run([str(py),'-c',record_code],env=env,capture_output=True,text=True,timeout=20);records=json.loads(v.stdout) if v.returncode==0 else {'error':v.stderr[-200:]};(R/'package-records.json').write_text(json.dumps(records,indent=2))
 s.update(status='PRIVATE_PACKAGES_PREPARED_CANN_MATCH_PENDING',phase='metadata-and-native-file-identity-verified',cpu=cpu,wheel_sha256=sha(wheel),sdk_manifest_sha256=sha(sdk/'deepep-sdk.json'),installed_native_byte_identity=True,installed_runtime_matches_A=True,jit_sdk_headers_match_A=True,jit_header_count=len(expected),package_records=records,cann_version_text_equal=diff['version_text_equal'],runtime_import_tested=False,ldd_tested=False,ready_for_device=False,manifest=str(R/'artifact-manifest.json'),plan=str(R/'preparation-plan.json'),cann_comparison=str(R/'cann-comparison.json'))
except Exception as e:
 s.update(status='PRIVATE_PREPARE_FAILED',error=type(e).__name__+': '+str(e)[:350],ready_for_device=False);(R/'first-error.txt').write_text(traceback.format_exc())
save();print(json.dumps(s,separators=(',',':')))
if s['status']=='PRIVATE_PREPARE_FAILED':raise SystemExit(1)
