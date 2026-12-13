"""Resume verification/deployment without re-extracting source or rebuilding verified Host bytes."""
from datetime import datetime,timezone
import hashlib,json
from pathlib import Path
from prepare_bastion import ROOT,HOSTS,COMMIT,container,rpc,command

def main():
    state=json.loads((ROOT/'offline-state.json').read_text());assert state['commit']==COMMIT and state['world']==32
    assert state['build']['native_sha256']=='90a433275362cbbb7a7db0f65f161f5326851631bc68d6b7542cd11ce308fb05'
    state.update(stage='resume_offline_verification',pass_=False);state.pop('error',None);state.pop('error_type',None)
    def save():
        state['observed_at_utc']=datetime.now(timezone.utc).isoformat();(ROOT/'offline-state.json').write_text(json.dumps(state,indent=2))
    save()
    try:
        command(['scp','-o','BatchMode=yes',str(ROOT/'build_server.py'),'root@'+HOSTS[0]+':'+str(ROOT)+'/'],30)
        stage='import subprocess,json\np=subprocess.run(["docker","cp",'+repr(str(ROOT/'build_server.py'))+',"deepep_test_zzy:"+'+repr(str(ROOT/'build_server.py'))+'],capture_output=True,text=True,timeout=20);assert p.returncode==0,p.stderr[-400:];print(json.dumps(dict(pass_=True)))'
        rpc(HOSTS[0],stage,30)
        source='import subprocess,sys\np=subprocess.run([sys.executable,'+repr(str(ROOT/'build_server.py'))+'],capture_output=True,text=True,timeout=200)\nsys.stdout.write(p.stdout);sys.stderr.write(p.stderr);raise SystemExit(p.returncode)'
        try:build=container(HOSTS[0],source,230)
        except Exception:build=container(HOSTS[0],'print(open('+repr(str(ROOT/'prepare-result.json'))+').read())',20)
        state['build']=build;assert build['pass_'],'Offline verification failed'
        scripts=['worker.py','profile_analysis.py','launch.py','lease.py','occupancy.py','verify_server.py','cache_tools.py','extract_prepared.py','deploy_host.py','ownership_guard.py','measurement_finished.py']
        cfg=dict(commits={'m128':COMMIT},builds=[build],script_hashes={n:hashlib.sha256((ROOT/n).read_bytes()).hexdigest() for n in scripts})
        (ROOT/'deployment-input.json').write_text(json.dumps(cfg,indent=2));state['stage']='offline_deployment';save()
        result=json.loads(command(['python3',str(ROOT/'deploy_bastion.py')],320));state['deployment']=result
        assert result['pass_'],'Offline deployment verification failed'
        state.update(stage='podb_32p_offline_ready',pass_=True)
    except Exception as exc:state.update(error_type=type(exc).__name__,error=str(exc)[-1300:])
    save();print(json.dumps(state));return 0 if state['pass_'] else 1
if __name__=='__main__':raise SystemExit(main())
