"""Reuse existing Pod-C dependency wheel files as isolated test artifacts, then verify Pod-B."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import hashlib,json
from prepare_bastion import ROOT,HOSTS,COMMIT,container,rpc,command

def main():
    state=json.loads((ROOT/'offline-state.json').read_text());assert state['build']['pass_'] and state['build']['prepared_cache']['native_cache_key_check']=='PASS'
    state.update(stage='prepare_existing_dependency_artifacts',pass_=False)
    def save():state['observed_at_utc']=datetime.now(timezone.utc).isoformat();(ROOT/'offline-state.json').write_text(json.dumps(state,indent=2))
    save()
    try:
        command(['scp','-o','BatchMode=yes',str(ROOT/'pack_dependencies.py'),'root@7.248.102.57:'+str(ROOT)+'/'],30)
        stage='import subprocess,json\np=subprocess.run(["docker","cp",'+repr(str(ROOT/'pack_dependencies.py'))+',"deepep_test:"+'+repr(str(ROOT/'pack_dependencies.py'))+'],capture_output=True,text=True,timeout=20);assert p.returncode==0;print(json.dumps(dict(pass_=True)))'
        rpc('7.248.102.57',stage,30)
        source='import subprocess,sys\np=subprocess.run([sys.executable,'+repr(str(ROOT/'pack_dependencies.py'))+'],capture_output=True,text=True,timeout=150)\nsys.stdout.write(p.stdout);sys.stderr.write(p.stderr);raise SystemExit(p.returncode)'
        dep=container('7.248.102.57',source,170);state['dependency_artifact']=dep
        for name in ['dependencies-prepared.tar.gz','dependency-manifest.json']:
            command(['ssh','-o','BatchMode=yes','root@7.248.102.57','docker cp deepep_test:'+str(ROOT/name)+' '+str(ROOT/name)],60)
            command(['scp','-o','BatchMode=yes','root@7.248.102.57:'+str(ROOT/name),str(ROOT/name)],90)
        assert hashlib.sha256((ROOT/'dependencies-prepared.tar.gz').read_bytes()).hexdigest()==dep['archive_sha256']
        (ROOT/'dependency-result.json').write_text(json.dumps(dep,indent=2))
        cfg=json.loads((ROOT/'deployment-input.json').read_text())
        for name in ['launch.py','verify_server.py']:cfg['script_hashes'][name]=hashlib.sha256((ROOT/name).read_bytes()).hexdigest()
        (ROOT/'deployment-input.json').write_text(json.dumps(cfg,indent=2));state['stage']='verify_dependency_artifacts_on_podb';save()
        def one(host):
            try:
                files=['launch.py','verify_server.py','deployment-input.json','deploy_dependencies.py','dependencies-prepared.tar.gz','dependency-manifest.json','dependency-result.json']
                command(['scp','-o','BatchMode=yes',*[str(ROOT/n) for n in files],'root@'+host+':'+str(ROOT)+'/'],100)
                return dict(host=host,**json.loads(command(['ssh','-T','-o','BatchMode=yes','root@'+host,'python3 '+str(ROOT/'deploy_dependencies.py')],200)))
            except Exception as exc:return dict(host=host,pass_=False,error_type=type(exc).__name__,error=str(exc)[-2200:])
        with ThreadPoolExecutor(max_workers=4) as pool:nodes=list(pool.map(one,HOSTS))
        result=dict(stage='all_podb_32p_offline_deployment_verified',pass_=all(r['pass_'] for r in nodes),commits=cfg['commits'],nodes=nodes,npu_operator_launched=False,occupancy_checked=False,observed_at_utc=datetime.now(timezone.utc).isoformat())
        state['deployment']=result;(ROOT/'deployment-state.json').write_text(json.dumps(result,indent=2));assert result['pass_'],'Dependency/runtime import verification failed'
        state.update(stage='podb_32p_offline_ready',pass_=True);state.pop('error',None);state.pop('error_type',None)
    except Exception as exc:state.update(error_type=type(exc).__name__,error=str(exc)[-1600:])
    save();print(json.dumps(state));return 0 if state['pass_'] else 1
if __name__=='__main__':raise SystemExit(main())
