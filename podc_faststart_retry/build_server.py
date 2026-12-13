"""Reuse exact formal 6ed077d source and equivalent verified kernel artifacts, CPU only."""
import hashlib,json,re,shutil,tarfile,time
from pathlib import Path
import cache_tools
from offline_cache import prepare
ROOT=Path(__file__).parent
FORMAL=Path('/home/hzy/test-runs/pr43-urma-bs256-ab-6ed077d-2141ad2-20261213/a')
OLD=Path('/home/hzy/test-runs/pr43-fast-start-ec797c0-compilefix-64p-20261213/faststart')
CANN=Path('/usr/local/Ascend/cann-9.3.0.P257')
COMMIT='6ed077d7fc75c46ca328fd1b08f9997caa4ca719'

def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()

def main():
    r=dict(branch='faststart',commit=COMMIT,stage='verify_reusable_artifacts',pass_=False,source_modified=False,source_patch=None,npu_initialized=False)
    task=ROOT/'faststart';snapshot=task/'snapshot';task.mkdir(exist_ok=True);began=time.monotonic()
    try:
        manifest=json.loads((FORMAL/'snapshot/source-manifest.json').read_text());old_manifest=json.loads((OLD/'snapshot/source-manifest.json').read_text());old_ready=json.loads((OLD/'jit/prepared.json').read_text())
        assert manifest['commit']==COMMIT and not manifest.get('source_modified') and manifest.get('source_patch') is None
        assert manifest['files']==old_manifest['files'],'Formal source differs from the verified compile-fix snapshot'
        for name,digest in manifest['files'].items():
            assert sha(FORMAL/'snapshot'/name)==digest,name
            assert sha(OLD/'snapshot'/name)==digest,name
        formal_ready=json.loads((FORMAL/'jit/prepared.json').read_text());native=next((FORMAL/'snapshot/deep_gemm').glob('_C*.so'))
        assert sha(native)==formal_ready['extension_sha256']==old_ready['extension_sha256']
        if not snapshot.exists():shutil.copytree(FORMAL/'snapshot',snapshot,ignore=shutil.ignore_patterns('build','__pycache__'))
        for name,digest in manifest['files'].items():assert sha(snapshot/name)==digest,name
        assert sha(next((snapshot/'deep_gemm').glob('_C*.so')))==sha(native)
        layout=(snapshot/'deep_gemm/include/deep_gemm/layout/mega_moe.hpp').read_text()
        for name,value in [('PRE_PACKETS',8),('SEND_CORES',32),('EXPERTS',1),('CHUNKS',1)]:assert re.search(r'#define DEEP_GEMM_DISPATCH_FAST_'+name+r'\s+'+str(value)+r'(?:\s|$)',layout),name
        info=cache_tools.compiler_info(CANN);copied=[]
        if info==old_ready['compiler_info']:
            for entry in old_ready['entries']:
                old=OLD/'jit/cache'/entry['entry'];target=task/'jit/cache'/entry['entry'];meta=json.loads((old/'meta.json').read_text())
                assert entry['native_cache_key_verified'] and (old/'.committed').is_file() and sha(old/'kernel.o')==entry['sha256']
                assert cache_tools.cache_key((old/'kernel.asc').read_bytes().decode(),meta)==entry['entry'].split('.',1)[1]
                if not target.exists():target.parent.mkdir(parents=True,exist_ok=True);shutil.copytree(old,target)
                meta['config']['python_library_root']=str(snapshot/'deep_gemm');meta['config']['include_dirs']=[str(snapshot/'deep_gemm/include')];meta['reused_from_equivalent_snapshot']=str(old)
                assert cache_tools.cache_key((target/'kernel.asc').read_bytes().decode(),meta)==entry['entry'].split('.',1)[1]
                (target/'meta.json').write_text(json.dumps(meta,indent=2));copied.append(entry['entry'])
        r['stage']='verify_or_prepare_device_cache';ready=prepare(task,CANN)
        for entry in ready['entries']:
            folder=task/'jit/cache'/entry['entry'];meta=json.loads((folder/'meta.json').read_text());meta['config']['python_library_root']=str(snapshot/'deep_gemm');meta['config']['include_dirs']=[str(snapshot/'deep_gemm/include')]
            (folder/'meta.json').write_text(json.dumps(meta,indent=2))
            assert cache_tools.cache_key((folder/'kernel.asc').read_bytes().decode(),meta)==entry['entry'].split('.',1)[1]
            entry['reused_from_equivalent_snapshot']=entry['entry'] in copied
        ready['default_fast_start']=dict(pre_packets=8,send_cores=32,experts=1,chunks=1);(task/'jit/prepared.json').write_text(json.dumps(ready,indent=2))
        archive=ROOT/'faststart-prepared.tar.gz'
        with tarfile.open(archive,'w:gz',compresslevel=2) as out:
            out.add(snapshot,arcname='faststart/snapshot',filter=lambda i:None if '/build/' in i.name or '/__pycache__/' in i.name else i)
            out.add(task/'jit/prepared.json',arcname='faststart/jit/prepared.json');out.add(task/'jit/runtime-cann',arcname='faststart/jit/runtime-cann')
            for e in ready['entries']:out.add(task/'jit/cache'/e['entry'],arcname='faststart/jit/cache/'+e['entry'])
        r.update(stage='offline_prepared',pass_=True,host_extension_reused=True,native_sha256=sha(native),prepared_cache=ready,source_equivalent_to_old_compile_fix=True,files_verified=len(manifest['files']),reused_device_kernel_count=sum(e['entry'] in copied for e in ready['entries']),archive_sha256=sha(archive),archive_bytes=archive.stat().st_size)
    except Exception as exc:
        r.update(error_type=type(exc).__name__,error=str(exc)[-1200:])
        r['first_errors']=[line[:850] for p in [task/'workspace-build.log',task/'native-cache-key-build.log',*sorted((task/'jit').glob('offline-*/build.log'))] if p.is_file() for line in p.read_text(errors='replace').splitlines() if 'error:' in line][:5]
    r['seconds']=round(time.monotonic()-began,3);(ROOT/'prepare-result.json').write_text(json.dumps(r,indent=2));print(json.dumps(r));return 0 if r['pass_'] else 1
if __name__=='__main__':raise SystemExit(main())
