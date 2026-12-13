"""Offline CPU/compiler work only; reuse an exact source and Host extension snapshot."""
import ctypes,hashlib,json,os,shutil,subprocess,tarfile,time
from pathlib import Path
import cache_tools
from offline_cache import prepare
ROOT=Path(__file__).parent
CANN=Path('/usr/local/Ascend/cann-9.3.0.P257')
COMMIT='409f609c672d16b368ea97001daa91b7e8c94012'

def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()

def main():
    r=dict(stage='offline_build_start',pass_=False,branch='m128',commit=COMMIT,source_modified=False,npu_initialized=False)
    task=ROOT/'m128';snapshot=task/'snapshot';began=time.monotonic()
    try:
        manifest=json.loads((snapshot/'source-manifest.json').read_text());assert manifest['commit']==COMMIT
        target_info=json.loads((ROOT/'target-compiler-info.json').read_text())
        assert cache_tools.compiler_info(CANN)==target_info,'Build/runtime compiler identities differ'
        for path,digest in manifest['files'].items():assert sha(snapshot/path)==digest,path
        origin=json.loads((ROOT/'reused-host-input.json').read_text());native=next((snapshot/'deep_gemm').glob('_C*.so'))
        previous=json.loads((ROOT/'prepare-result.json').read_text()) if (ROOT/'prepare-result.json').is_file() else {}
        reused=(previous.get('commit')==COMMIT and previous.get('target_cann')==str(CANN) and previous.get('native_sha256')==sha(native))
        assert reused or sha(native)==origin['native_sha256'],'Unexpected Host extension bytes'
        r.update(host_extension_reused=reused,original_host_extension_sha256=origin['native_sha256'],target_cann=str(CANN))
        cxx=CANN/'tools/hcc/bin/aarch64-target-linux-gnu-g++'
        env=dict(os.environ,CPATH='/usr/include',CXX=str(cxx),MAX_JOBS='4',DG_USE_LOCAL_VERSION='0',PYTHONDONTWRITEBYTECODE='1')
        runtime=subprocess.check_output([str(cxx),'-print-file-name=libstdc++.so.6'],text=True).strip()
        env['LD_LIBRARY_PATH']=str(Path(runtime).resolve().parent)+':'+env.get('LD_LIBRARY_PATH','')
        r['stage']='host_extension_build'
        if not reused:
            with (task/'host-build.log').open('w') as log:
                p=subprocess.run([__import__('sys').executable,'setup.py','build_ext','--inplace','--force'],cwd=snapshot,env=env,stdout=log,stderr=subprocess.STDOUT,timeout=500)
            assert p.returncode==0,'Host extension build failed: '+str(task/'host-build.log')
        r['native_sha256']=sha(next((snapshot/'deep_gemm').glob('_C*.so')))
        with (task/'native-key-build.log').open('w') as log:
            p=subprocess.run([str(cxx),'-std=c++20','-shared','-fPIC','-I'+str(snapshot/'third-party/deep-jit/include'),str(ROOT/'native_key.cpp'),'-Wl,-rpath,'+str(Path(runtime).resolve().parent),'-ldl','-o',str(task/'native-key.so')],env=env,stdout=log,stderr=subprocess.STDOUT,timeout=60)
        assert p.returncode==0,'Native cache-key verifier build failed'
        r['stage']='offline_device_compile';ready=prepare(task,CANN)
        r['stage']='native_cache_key_verification'
        native_key=ctypes.CDLL(str(task/'native-key.so')).native_key;native_key.argtypes=[ctypes.c_char_p]*7;native_key.restype=ctypes.c_char_p
        for entry in ready['entries']:
            folder=task/'jit/cache'/entry['entry'];meta=json.loads((folder/'meta.json').read_text());cf,lf=cache_tools.flags(meta['compiler_options'])
            args=[str(folder/'kernel.asc'),str(snapshot/'deep_gemm/include'),meta['config']['extra_signature'],meta['compiler_info']['version'],meta['compiler_info']['linker_version'],' '.join(cf),' '.join(lf)]
            assert native_key(*(x.encode() for x in args)).decode()==entry['entry'].split('.',1)[1],'Native/Python cache key mismatch'
            entry['native_cache_key_verified']=True
        ready['native_cache_key_check']='PASS';(task/'jit/prepared.json').write_text(json.dumps(ready,indent=2))
        for path,digest in manifest['files'].items():assert sha(snapshot/path)==digest,'Source modified: '+path
        archive=ROOT/'m128-prepared.tar.gz'
        with tarfile.open(archive,'w:gz',compresslevel=2) as out:
            out.add(snapshot,arcname='m128/snapshot',filter=lambda i:None if '/build/' in i.name or '/__pycache__/' in i.name else i)
            out.add(task/'jit/prepared.json',arcname='m128/jit/prepared.json');out.add(task/'jit/runtime-cann',arcname='m128/jit/runtime-cann')
            for entry in ready['entries']:out.add(task/'jit/cache'/entry['entry'],arcname='m128/jit/cache/'+entry['entry'])
        r.update(stage='offline_prepared',pass_=True,prepared_cache=ready,archive_sha256=sha(archive),archive_bytes=archive.stat().st_size,source_file_count=len(manifest['files']))
    except Exception as exc:
        r.update(stage='offline_failed',error_type=type(exc).__name__,error=str(exc)[-900:])
        r['first_errors']=[line[:900] for f in [task/'host-build.log',task/'native-key-build.log',task/'workspace-build.log',*sorted((task/'jit').glob('offline-*/build.log'))] if f.is_file() for line in f.read_text(errors='replace').splitlines() if 'error:' in line][:6]
    r['seconds']=round(time.monotonic()-began,3);(ROOT/'prepare-result.json').write_text(json.dumps(r,indent=2));print(json.dumps(r));return 0 if r['pass_'] else 1
if __name__=='__main__':raise SystemExit(main())
