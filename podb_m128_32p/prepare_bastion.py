"""Reuse verified pinned m128 source, build 32P offline, deploy on existing Pod-B containers."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import hashlib,json,pathlib,subprocess,sys
ROOT=pathlib.Path(__file__).parent
OLD='/home/hzy/test-runs/pr43-m256-m128-64p-20261213'
HOSTS=['7.248.102.'+str(n) for n in range(65,69)]
BUILDER='7.248.102.57'
COMMIT='409f609c672d16b368ea97001daa91b7e8c94012'
CANN='/usr/local/Ascend/cann-9.3.0.P257'

def command(argv,timeout=60,**kwargs):
    p=subprocess.run(argv,capture_output=True,text=True,timeout=timeout,**kwargs)
    assert p.returncode==0,p.stderr[-1200:];return p.stdout

def rpc(host,source,timeout=60):
    return json.loads(command(['ssh','-T','-o','BatchMode=yes','-o','UpdateHostKeys=no','-o','ConnectTimeout=8','root@'+host,'python3 -'],timeout,input=source))

def container(host,source,timeout=60):
    selected='deepep_test' if host=='7.248.102.57' else 'openeuler-vllm-ascend-26.3.0.B063'
    cann='/usr/local/Ascend/cann-9.3.0.P257' if host=='7.248.102.57' else CANN
    wrapper='import subprocess,sys\np=subprocess.run('+repr(['docker','exec','-i',selected,'bash','-c','. '+cann+'/set_env.sh >/dev/null 2>&1 && exec python3 -'])+',input='+repr(source)+',capture_output=True,text=True,timeout='+str(timeout)+')\nsys.stdout.write(p.stdout);sys.stderr.write(p.stderr);raise SystemExit(p.returncode)'
    return rpc(host,wrapper,timeout+15)

def main():
    if (ROOT/'offline-state.json').is_file():
        (ROOT/('offline-state-before-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'.json')).write_bytes((ROOT/'offline-state.json').read_bytes())
    state=dict(stage='offline_environment_check',pass_=False,commit=COMMIT,world=32,batch_sizes=[256,1024],source_modified=False,npu_initialized=False,occupancy_checked=False)
    def save():
        state['observed_at_utc']=datetime.now(timezone.utc).isoformat();(ROOT/'offline-state.json').write_text(json.dumps(state,indent=2))
    save()
    try:
        expected_ids={'7.248.102.65':'f79e1d4a24774e61e76919b20bdedcd8aa78fb15a19390e1325321df41e71364','7.248.102.66':'be293ef0c6f98b2f7e272c937f9f9ff8b8087e2a919de6793216054b677faf98','7.248.102.67':'c26d50500f24858e68e4852853e86ef3278cdc46d0f2c164ed86fe190377858e','7.248.102.68':'ca0b87601eb0f9edc384afb0be59df9630fdab5c8b6558ea07d6cbff4fb8e74c'}
        probe='import json,subprocess\nc=json.loads(subprocess.check_output(["docker","inspect","openeuler-vllm-ascend-26.3.0.B063"],text=True))[0];assert c["State"]["Running"] and c["HostConfig"]["NetworkMode"]=="host";print(json.dumps(dict(container=c["Id"],running=True,network_mode="host")))'
        with ThreadPoolExecutor(max_workers=4) as pool:environments=list(pool.map(lambda h:dict(host=h,**rpc(h,probe)),HOSTS))
        assert all(row['container']==expected_ids[row['host']] for row in environments),'Existing container identity changed'
        state['environments']=environments;state['build_host']=BUILDER;state['stage']='reuse_pinned_source';save()
        code='import pathlib,json,subprocess; cann=pathlib.Path('+repr(CANN)+'); print(json.dumps(dict(path=str(cann/"bin/bisheng"),linker_path=str(cann/"bin/ld.lld"),version=subprocess.check_output([str(cann/"bin/bisheng"),"--version"],text=True,stderr=subprocess.STDOUT),linker_version=subprocess.check_output([str(cann/"bin/ld.lld"),"--version"],text=True,stderr=subprocess.STDOUT))))'
        target_info=container(HOSTS[0],code,25);state['target_compiler_info']=target_info;(ROOT/'target-compiler-info.json').write_text(json.dumps(target_info,indent=2))
        pack='''import hashlib,json,pathlib,tarfile
old=pathlib.Path(OLD_VALUE);root=pathlib.Path(ROOT_VALUE);root.mkdir(parents=True,exist_ok=True)
snapshot=old/'m128/snapshot';manifest=json.loads((snapshot/'source-manifest.json').read_text());assert manifest['commit']==COMMIT_VALUE
for name,digest in manifest['files'].items():assert hashlib.sha256((snapshot/name).read_bytes()).hexdigest()==digest,name
ready=json.loads((old/'m128/jit/prepared.json').read_text());native=next((snapshot/'deep_gemm').glob('_C*.so'));assert hashlib.sha256(native.read_bytes()).hexdigest()==ready['extension_sha256']
record=dict(commit=manifest['commit'],native_sha256=ready['extension_sha256'],source_modified=False)
(root/'reused-host-input.json').write_text(json.dumps(record))
archive=root/'m128-source-snapshot.tar.gz'
with tarfile.open(archive,'w:gz',compresslevel=2) as out:out.add(snapshot,arcname='m128/snapshot',filter=lambda i:None if '/build/' in i.name or '/__pycache__/' in i.name else i)
print(json.dumps(dict(pass_=True,archive_sha256=hashlib.sha256(archive.read_bytes()).hexdigest(),**record)))
'''.replace('OLD_VALUE',repr(OLD)).replace('ROOT_VALUE',repr(str(ROOT))).replace('COMMIT_VALUE',repr(COMMIT))
        reuse=container('7.248.102.57',pack,90);state['reused_source']=reuse
        export='import pathlib,subprocess,json\nroot=pathlib.Path('+repr(str(ROOT))+');root.mkdir(parents=True,exist_ok=True)\nfor name in ["m128-source-snapshot.tar.gz","reused-host-input.json"]:subprocess.run(["docker","cp","deepep_test:"+str(root/name),str(root/name)],capture_output=True,check=True,timeout=60)\nprint(json.dumps(dict(pass_=True)))'
        rpc('7.248.102.57',export,130)
        for name in ['m128-source-snapshot.tar.gz','reused-host-input.json']:command(['scp','-o','BatchMode=yes','root@7.248.102.57:'+str(ROOT/name),str(ROOT/name)],80)
        assert hashlib.sha256((ROOT/'m128-source-snapshot.tar.gz').read_bytes()).hexdigest()==reuse['archive_sha256']
        command(['ssh','-o','BatchMode=yes','root@'+BUILDER,'mkdir -p '+str(ROOT)],20)
        files=['target-compiler-info.json','m128-source-snapshot.tar.gz','reused-host-input.json','build_server.py','offline_cache.py','cache_tools.py','native_key.cpp']
        command(['scp','-o','BatchMode=yes',*[str(ROOT/n) for n in files],'root@'+BUILDER+':'+str(ROOT)+'/'],90)
        stage='''import hashlib,json,pathlib,subprocess,tarfile
root=pathlib.Path(ROOT_VALUE);files=FILES_VALUE
subprocess.run(['docker','exec','deepep_test','mkdir','-p',str(root)],check=True,capture_output=True)
for name in files:subprocess.run(['docker','cp',str(root/name),'deepep_test:'+str(root/name)],check=True,capture_output=True,timeout=60)
source="import pathlib,tarfile; root=pathlib.Path("+repr(str(root))+"); archive=tarfile.open(root/'m128-source-snapshot.tar.gz'); archive.extractall(root,filter='data')"
subprocess.run(['docker','exec','deepep_test','python3','-c',source],capture_output=True,check=True,timeout=60)
print(json.dumps(dict(pass_=True)))
'''.replace('ROOT_VALUE',repr(str(ROOT))).replace('FILES_VALUE',repr(files))
        rpc(BUILDER,stage,160);state['stage']='offline_compilation';save()
        source='import subprocess,sys,os\nenv=dict(os.environ);env.pop("CCC_OVERRIDE_OPTIONS",None)\np=subprocess.run([sys.executable,'+repr(str(ROOT/'build_server.py'))+'],capture_output=True,text=True,timeout=1000,env=env)\nsys.stdout.write(p.stdout);sys.stderr.write(p.stderr);raise SystemExit(p.returncode)'
        # Capture a compiler failure as saved bounded evidence, and never proceed to resource checks.
        try:build=container(BUILDER,source,1040)
        except Exception:
            build=container(BUILDER,'import json; print(open('+repr(str(ROOT/'prepare-result.json'))+').read())',20)
        state['build']=build;assert build['pass_'],'Offline compilation failed'
        scripts=['worker.py','profile_analysis.py','launch.py','lease.py','occupancy.py','verify_server.py','cache_tools.py','extract_prepared.py','deploy_host.py','ownership_guard.py','measurement_finished.py']
        cfg=dict(commits={'m128':COMMIT},builds=[build],script_hashes={n:hashlib.sha256((ROOT/n).read_bytes()).hexdigest() for n in scripts})
        (ROOT/'deployment-input.json').write_text(json.dumps(cfg,indent=2));state['stage']='offline_deployment';save()
        r=json.loads(command(['python3',str(ROOT/'deploy_bastion.py')],320));state['deployment']=r;assert r['pass_'],'Deployment verification failed'
        state.update(stage='podb_32p_offline_ready',pass_=True)
    except Exception as exc:state.update(error_type=type(exc).__name__,error=str(exc)[-1300:])
    save();print(json.dumps(state));return 0 if state['pass_'] else 1
if __name__=='__main__':raise SystemExit(main())
