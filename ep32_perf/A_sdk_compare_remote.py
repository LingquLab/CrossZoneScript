"""Compare actual SDKs and run original A admissions only; do not build wheel or call NPU."""
import datetime,hashlib,json,os,pathlib,platform,shlex,subprocess,traceback
A=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-b1d6ceb198de-host79-v1');N=pathlib.Path('/root/deepep-build-validation/lueelu-roce-896f815cf26f-host79-v1')
R=pathlib.Path('/root/deepep-build-validation/A-sdk-comparison-b1d6-896-host79-v1');assert not R.exists(),'Existing comparison; inspect before replay';R.mkdir()
REV='b1d6ceb198de86c17b5c174259d6de0755fe3213';ab=json.loads((A/'build-result.json').read_text());nb=json.loads((N/'build-result.json').read_text());assert ab['revision']==REV and nb['revision']=='896f815cf26f2ae9fca6b73208c93ee27e38c902'
assert subprocess.check_output(['git','-C',str(A/'source'),'rev-parse','HEAD'],text=True).strip()==REV
LIBS=['libshmem_utils.so','aclshmem_bootstrap_config_store.so','aclshmem_bootstrap_uid.so','libshmem.so']
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def inventory(root):
 root=pathlib.Path(root);meta=json.loads((root/'deepep-sdk.json').read_text());headers={str(p.relative_to(root)):sha(p) for p in (root/'include').rglob('*') if p.is_file()};libs={name:sha(root/'lib'/name) for name in LIBS}
 assert set(meta['build'])=={'cann_version','cann_timestamp','target','source_patches','rdma_backend','hns_1825_pi_on_chip'}
 assert meta['build']['rdma_backend']=='HNS_1825' and meta['build']['hns_1825_pi_on_chip'] in [0,1]
 return dict(root=str(root),revision=meta['revision'],build=meta['build'],manifest_sha256=sha(root/'deepep-sdk.json'),headers=headers,runtime_libraries=libs)
s=dict(status='CHECKING',source_revision=REV,root=str(R),device_launch=False,wheel_build=False,source_modified=False)
def save():(R/'comparison-state.json').write_text(json.dumps(s,indent=2))
save()
try:
 old=inventory(ab['SHMEM_ROOT']);new=inventory(nb['SHMEM_ROOT']);assert new['manifest_sha256']=='3c2e0abea9d72e0f1a61a77ebee053bdff3b3c57d138e910e85a31f7a5bc1092'
 assert old['revision']==new['revision']=='b41a8fa560b03ddfd9001052cd6002c6a28de809'
 (R/'sdk-inventories.json').write_text(json.dumps(dict(old=old,new=new),indent=2))
 raw=subprocess.check_output(['bash','--noprofile','--norc','-c','source '+shlex.quote(str(A/'environment-installed.sh'))+' >/dev/null\nenv -0']);env=dict(x.split('=',1) for x in raw.decode().split('\0') if '=' in x)
 validation='import json,pathlib,runpy,sys; root=pathlib.Path(sys.argv[1]); funcs=runpy.run_path(str(root/"build_support.py")); lock=json.loads((root/"dependencies.lock.json").read_text()); funcs["validate_shmem_sdk"](pathlib.Path(sys.argv[2]),lock["shmem"]); print("ORIGINAL_A_VALIDATE_SHMEM_SDK_PASS")'
 admissions=[]
 for label,item in [('old',old),('new',new)]:
  proc=subprocess.run([ab['python'],'-c',validation,str(A/'source'),item['root']],env=env,cwd=R,capture_output=True,text=True,timeout=60)
  (R/(label+'-python-admission.log')).write_text(proc.stdout+proc.stderr);assert proc.returncode==0,label+' original A validate_shmem_sdk failed'
  d=R/(label+'-cmake-admission');d.mkdir()
  cmake='cmake_minimum_required(VERSION 3.20)\nproject(SDKAdmission NONE)\nset(ASCEND_HOME_PATH '+json.dumps('/home/c00950756/CANN-9.3.0-B070/cann-9.3.0')+')\nset(SHMEM_ROOT '+json.dumps(item['root'])+')\nset(DEEPEP_HOST_PROCESSOR '+json.dumps(platform.machine())+')\ninclude('+json.dumps(str(A/'source/cmake/Dependencies.cmake'))+')\n'
  (d/'CMakeLists.txt').write_text(cmake)
  proc=subprocess.run(['cmake','-S',str(d),'-B',str(d/'build')],env=env,capture_output=True,text=True,timeout=60)
  (R/(label+'-cmake-admission.log')).write_text(proc.stdout+proc.stderr);assert proc.returncode==0,label+' original A Dependencies.cmake admission failed'
  admissions.append(dict(sdk=label,original_python_validator=True,original_cmake_dependencies=True,no_native_compilation=True))
 # Check existing wheels' bundled closure against the SDKs they were built from, without loading libraries.
 bundles=[]
 for label,built,item in [('old_A',ab,old),('upstream_896',nb,new)]:
  package=pathlib.Path(built['package_selected_by_test']).parent;info=json.loads((package/'_build_info.json').read_text());bundled={name:sha(package/'.libs'/name) for name in LIBS}
  assert bundled==item['runtime_libraries'] and bundled==info['shmem_runtime'],label+' wheel bundled runtime differs from declared SDK'
  bundles.append(dict(wheel=label,package=str(package),bundled_hashes=bundled))
 (R/'wheel-bundle-proof.json').write_text(json.dumps(bundles,indent=2))
 header_differences=[name for name in sorted(set(old['headers'])|set(new['headers'])) if old['headers'].get(name)!=new['headers'].get(name)]
 library_differences=[name for name in LIBS if old['runtime_libraries'][name]!=new['runtime_libraries'][name]]
 build_equal=old['build']==new['build'];equivalent=build_equal and not header_differences and not library_differences
 flags={}
 for label,item in [('old',old),('new',new)]:
  source=pathlib.Path(item['root']).parents[1];rows=[]
  for path in (source/'build').rglob('flags.make'):
   for line in path.read_text(errors='replace').splitlines():
    if line.startswith(('CXX_DEFINES','CXX_FLAGS','C_DEFINES','C_FLAGS')):rows.append(dict(path=str(path),flags=line))
  flags[label]=rows
 (R/'sdk-compile-flags.json').write_text(json.dumps(flags,indent=2))
 s.update(status='SDK_EQUIVALENT_NO_SWITCH_VARIABLE' if equivalent else 'SDK_DIFFERENT_COMPATIBLE',observed_UTC=datetime.datetime.now(datetime.timezone.utc).isoformat(),sdk_revision=old['revision'],old_sdk_root=old['root'],new_sdk_root=new['root'],old_build=old['build'],new_build=new['build'],build_equal=build_equal,old_manifest_sha256=old['manifest_sha256'],new_manifest_sha256=new['manifest_sha256'],old_header_count=len(old['headers']),new_header_count=len(new['headers']),header_difference_count=len(header_differences),header_differences=header_differences[:12],old_runtime_hashes=old['runtime_libraries'],new_runtime_hashes=new['runtime_libraries'],library_differences=library_differences,admissions=admissions,existing_wheel_bundles_match=True,raw_evidence=str(R/'sdk-inventories.json'),flags_evidence=str(R/'sdk-compile-flags.json'),manifest_path_or_time_is_not_switch_variable=True)
 save()
except Exception as error:
 s.update(status='SDK_COMPARISON_STOPPED',error=type(error).__name__+': '+str(error)[:350]);(R/'error.txt').write_text(traceback.format_exc());save()
print(json.dumps(s,separators=(',',':')))
if s['status']=='SDK_COMPARISON_STOPPED':raise SystemExit(1)
