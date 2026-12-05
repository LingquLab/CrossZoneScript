import pathlib,json,hashlib,subprocess,datetime,re,concurrent.futures
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-f134d22173c6-host188-frozenA-v1');s=json.loads((R/'build-result.json').read_text());assert s['revision']=='f134d22173c643f102a355575cb4bed6fb6bdb41' and s['status']=='WHEEL_BUILT_INSTALLED_CPU_VERIFIED'
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
assert sha(pathlib.Path(s['wheel']))==s['wheel_sha256'];SDK=pathlib.Path(s['SHMEM_ROOT']);manifest=sha(SDK/'deepep-sdk.json');assert manifest=='5cd9d5fd6b8345d4464a2590c3ea829840d7f7ec28b633a52365d12978d5bcfb'
libs={'libshmem_utils.so':'248153a6e17274986775f4712325b6770b82be8323a23122c1ee318d06d13c97','aclshmem_bootstrap_config_store.so':'f70c93ae8abefe3b82435f6a9bd2b7c32423f5fb582c5d3cec9957ab9412f96e','aclshmem_bootstrap_uid.so':'3876c294f237fd15cbe82424008682c47209331191603aa3f2b6c884f1e79c74','libshmem.so':'2d72cabfe7b7ca37304ccaeee8fafa6f58a08d613c60583d94040610b68d83bb'}
installed=pathlib.Path(s['package_selected_by_test']).parent
assert {k:sha(SDK/'lib'/k) for k in libs}=={k:sha(installed/'.libs'/k) for k in libs}==libs
headers=lambda root:{str(p.relative_to(root)):sha(p) for p in root.rglob('*') if p.is_file() and p.suffix in ['.h','.hpp','.inc']}
expected={}
for part in ['include','src']:
 root=SDK/part
 if root.exists():expected.update({part+'/'+k:v for k,v in headers(root).items()})
assert expected and headers(installed/'_kernel_src/shmem')==expected
q=subprocess.run(['/usr/bin/python3',str(R/'check_npu_status.py'),str(R/'env_list.json'),'--wait-timeout','120','--interval','5'],capture_output=True,text=True,timeout=135)
(R/'post-build-idle-recovery.json').write_text(q.stdout)
try:occupancy=json.loads(q.stdout)
except ValueError:occupancy={}
ready=q.returncode==0 and occupancy.get('safe_to_use') is True
health=[]
if ready:
 def one(i):
  p=subprocess.run(['npu-smi','info','-t','health','-i',str(i)],capture_output=True,text=True,timeout=15)
  return dict(board=i,exit=p.returncode,ok=p.returncode==0 and bool(re.search(r'Health Status\s*:\s*OK',p.stdout)))
 with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:health=list(pool.map(one,range(16)))
 ready=all(x['ok'] for x in health)
r=dict(host='90.90.93.188',status='EXISTING_BUILD_READY' if ready else 'WAITING_RESOURCE',no_rebuild=True,no_device_launch=True,revision=s['revision'],root=str(R),wheel_sha256=s['wheel_sha256'],original_A_sdk_verified=True,installed_runtime_matches_A=True,jit_sdk_headers_match_A=True,sdk_manifest_sha256=manifest,current_occupancy={k:occupancy.get(k) for k in ['safe_to_use','status','summary']},health=health,observed_UTC=datetime.datetime.now(datetime.timezone.utc).isoformat())
if ready:
 s.update(host='90.90.93.188',original_A_sdk_verified=True,installed_runtime_matches_A=True,jit_sdk_headers_match_A=True,sdk_manifest_sha256=manifest,source_parent='3bcc45d9a1601d7e46a472120f4a5128f084d2b8',production_parent='3bcc45d9a1601d7e46a472120f4a5128f084d2b8',pre_build_idle=True,post_build_idle=True,post_build_idle_recovered_UTC=r['observed_UTC'],reference_profile_enabled=False)
 (R/'build-result.json').write_text(json.dumps(s,indent=2))
(R/'existing-build-finalization.json').write_text(json.dumps(r,indent=2));print(json.dumps(r,separators=(',',':')))
