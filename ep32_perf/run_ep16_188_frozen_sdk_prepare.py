import pathlib,runpy,subprocess,json,hashlib,shlex

def main():
 h=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py');pre=list(h['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
 source="""import pathlib,hashlib,tarfile,io,sys
root=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-5abd8cb157e1-host79-v1/source/third-party/shmem/install/shmem')
assert hashlib.sha256((root/'deepep-sdk.json').read_bytes()).hexdigest()=='5cd9d5fd6b8345d4464a2590c3ea829840d7f7ec28b633a52365d12978d5bcfb'
buf=io.BytesIO()
with tarfile.open(fileobj=buf,mode='w:gz',dereference=True) as tar:tar.add(root,arcname='shmem',recursive=True)
data=buf.getvalue();assert len(data)<128*1024*1024
sys.stdout.buffer.write(data)
"""
 p=subprocess.run(pre+['root@90.90.93.79',shlex.join(['/usr/bin/python3','-c',source])],capture_output=True,timeout=180)
 assert p.returncode==0 and not p.stderr,'Frozen SDK archive acquisition failed; no target build'
 data=p.stdout;assert 0<len(data)<128*1024*1024
 pathlib.Path('host188-frozen-A-sdk.tar.gz').write_bytes(data);digest=hashlib.sha256(data).hexdigest()
 target="""import pathlib,hashlib,tarfile,io,sys,json,subprocess,datetime
D=pathlib.Path('/root/deepep-build-validation/frozen-A-sdk-host188-v1');assert not D.exists(),'Existing SDK preparation; inspect before replay';D.mkdir()
data=sys.stdin.buffer.read(128*1024*1024+1);assert hashlib.sha256(data).hexdigest()==ARCHIVE_SHA
(D/'sdk.tar.gz').write_bytes(data)
with tarfile.open(fileobj=io.BytesIO(data),mode='r:gz') as tar:
 members=tar.getmembers();assert all(not pathlib.PurePosixPath(x.name).is_absolute() and '..' not in pathlib.PurePosixPath(x.name).parts and (x.isfile() or x.isdir()) for x in members)
 tar.extractall(D,members=members,filter='data')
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
"""
 target='ARCHIVE_SHA='+repr(digest)+'\n'+target
 p=subprocess.run(pre+['root@90.90.93.188',shlex.join(['/usr/bin/python3','-c',target])],input=data,capture_output=True,timeout=240)
 pathlib.Path('host188-frozen-A-sdk-prepare.transport.log').write_bytes(p.stdout+p.stderr)
 assert p.returncode==0,'Private frozen SDK preparation failed; inspect saved receipt: '+p.stderr.decode(errors='replace')[-500:]
 result=json.loads(p.stdout.splitlines()[-1]);pathlib.Path('host188-frozen-A-sdk-prepare.json').write_text(json.dumps(result,indent=2));print(json.dumps(result,separators=(',',':')))
if __name__=='__main__':main()
