import pathlib,hashlib,tarfile,io,sys,json,subprocess,datetime
D=pathlib.Path('/root/deepep-build-validation/frozen-A-sdk-host188-v1');assert D.is_dir() and (D/'sdk.tar.gz').is_file() and not (D/'shmem').exists() and not (D/'preparation.json').exists(),'Unexpected partial effects; inspect without replay'
data=(D/'sdk.tar.gz').read_bytes();assert 0<len(data)<128*1024*1024;ARCHIVE_SHA=hashlib.sha256(data).hexdigest()
with tarfile.open(fileobj=io.BytesIO(data),mode='r:gz') as tar:
 members=tar.getmembers();assert all(not pathlib.PurePosixPath(x.name).is_absolute() and '..' not in pathlib.PurePosixPath(x.name).parts and (x.isfile() or x.isdir()) for x in members)
 manifest_member=tar.extractfile('shmem/deepep-sdk.json');assert manifest_member is not None
 manifest_bytes=manifest_member.read();assert hashlib.sha256(manifest_bytes).hexdigest()=='5cd9d5fd6b8345d4464a2590c3ea829840d7f7ec28b633a52365d12978d5bcfb'
 inventory=json.loads(manifest_bytes)
 for name,digest in inventory['sha256'].items():
  member=tar.extractfile('shmem/'+name);assert member is not None and hashlib.sha256(member.read()).hexdigest()==digest,'Archive content differs: '+name

 for member in members:
  dest=D/member.name
  assert str(dest.resolve()).startswith(str(D.resolve())+'/'),'Unsafe member path'
  if member.isdir():dest.mkdir(parents=True,exist_ok=True)
  else:
   dest.parent.mkdir(parents=True,exist_ok=True)
   source=tar.extractfile(member);assert source is not None
   with dest.open('xb') as stream:
    import shutil
    shutil.copyfileobj(source,stream)
   dest.chmod(member.mode & 0o777)

SDK=D/'shmem';manifest=SDK/'deepep-sdk.json';assert hashlib.sha256(manifest.read_bytes()).hexdigest()=='5cd9d5fd6b8345d4464a2590c3ea829840d7f7ec28b633a52365d12978d5bcfb'
s=json.loads(manifest.read_text());assert s['revision']=='b41a8fa560b03ddfd9001052cd6002c6a28de809'
for name,digest in s['sha256'].items():assert hashlib.sha256((SDK/name).read_bytes()).hexdigest()==digest,name
libs={n:hashlib.sha256((SDK/'lib'/n).read_bytes()).hexdigest() for n in ['libshmem.so','libshmem_utils.so','aclshmem_bootstrap_config_store.so','aclshmem_bootstrap_uid.so']}
expected={'libshmem.so':'2d72cabfe7b7ca37304ccaeee8fafa6f58a08d613c60583d94040610b68d83bb','libshmem_utils.so':'248153a6e17274986775f4712325b6770b82be8323a23122c1ee318d06d13c97','aclshmem_bootstrap_config_store.so':'f70c93ae8abefe3b82435f6a9bd2b7c32423f5fb582c5d3cec9957ab9412f96e','aclshmem_bootstrap_uid.so':'3876c294f237fd15cbe82424008682c47209331191603aa3f2b6c884f1e79c74'};assert libs==expected
seed=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-6b254ec584c3-host188-cann93-v1/source');assert (seed/'.git').exists()
assert pathlib.Path('/root/ep8flow/bin/python').exists()
for dep in ['deep_jit','fmt']:assert (seed/'third-party'/dep/'.git').exists()
result=dict(status='FROZEN_A_SDK_PREPARED',host='90.90.93.188',root=str(D),SHMEM_ROOT=str(SDK),manifest_sha256=hashlib.sha256(manifest.read_bytes()).hexdigest(),runtime_hashes=libs,sdk_build=s['build'],archive_sha256=ARCHIVE_SHA,source_seed=str(seed),no_sdk_rebuild=True,no_device_launch=True,observed_UTC=datetime.datetime.now(datetime.timezone.utc).isoformat())
(D/'preparation.json').write_text(json.dumps(result,indent=2));print(json.dumps(result,separators=(',',':')))
