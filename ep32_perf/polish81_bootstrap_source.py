import pathlib,hashlib,json,tarfile,sys,os
B=pathlib.Path('/root/deepep-build-validation');R=B/'ep16-2x8p-468f7adcc4b5-host79-v1';SDK=B/'ep16-2x8p-5abd8cb157e1-host79-v1/source/third-party/shmem/install/shmem';wheel=R/'wheels/ascend_deepep-0.1.0.dev5-cp311-cp311-linux_x86_64.whl';sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
assert sha(wheel)=='6d3b3eec51719bf6bb195fb6d88b8f6ddf117bfdf7b0e4057867c1a022a0f1e3';assert sha(SDK/'deepep-sdk.json')=='5cd9d5fd6b8345d4464a2590c3ea829840d7f7ec28b633a52365d12978d5bcfb'
files=[(wheel,'wheel/'+wheel.name)]+[(p,'sdk/'+str(p.relative_to(SDK))) for p in sorted(SDK.rglob('*')) if p.is_file()]+[(R/'source/tests/elastic'/n,'tests/'+n) for n in ['test_ep_low_latency.py','test_dispatch.py']]
assert sum(p.stat().st_size for p,n in files)<80000000
manifest=dict(source_revision='468f7adcc4b51b3183830ff9824d810820cc5d9e',files=[dict(source=str(p),target=n,bytes=p.stat().st_size,sha256=sha(p)) for p,n in files])
C=pathlib.Path('/home/c00950756/CANN-9.3.0-B070/cann-9.3.0');manifest['original_cann']=dict(root=str(C),compiler_version=(C/'compiler/version.info').read_text(),set_env_sha256=sha(C/'set_env.sh'),top_entries=[dict(name=p.name,realpath=str(p.resolve()),symlink=p.is_symlink()) for p in C.iterdir()])
manifest['original_cann']['critical_files']=[dict(path=str(p.relative_to(C)),sha256=sha(p)) for p in [C/'lib64/libascendcl.so',C/'lib64/libruntime.so'] if p.is_file()]
import io
with tarfile.open(fileobj=sys.stdout.buffer,mode='w|',dereference=True) as t:
 for p,n in files:t.add(p,arcname=n,recursive=False)
 data=json.dumps(manifest,indent=2).encode();info=tarfile.TarInfo('artifact-manifest.json');info.size=len(data);t.addfile(info,io.BytesIO(data))
