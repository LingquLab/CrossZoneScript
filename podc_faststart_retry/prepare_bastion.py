"""Stage the fixed baseline and prepared commands before any NPU resource checks."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import hashlib,json,pathlib,subprocess
ROOT=pathlib.Path(__file__).parent
HOSTS=['7.248.102.'+str(n) for n in range(57,65)]
COMMIT='6ed077d7fc75c46ca328fd1b08f9997caa4ca719'
CANN='/usr/local/Ascend/cann-9.3.0.P257'

def command(argv,timeout=60,**kwargs):
    p=subprocess.run(argv,capture_output=True,text=True,timeout=timeout,**kwargs);assert p.returncode==0,p.stderr[-1500:];return p.stdout

def rpc(host,source,timeout=60):
    return json.loads(command(['ssh','-T','-o','BatchMode=yes','-o','UpdateHostKeys=no','-o','ConnectTimeout=8','root@'+host,'python3 -'],timeout,input=source))

def container(host,source,timeout=60):
    wrapper='import subprocess,sys\np=subprocess.run('+repr(['docker','exec','-i','deepep_test','bash','-c','. '+CANN+'/set_env.sh >/dev/null 2>&1 && exec python3 -'])+',input='+repr(source)+',capture_output=True,text=True,timeout='+str(timeout)+')\nsys.stdout.write(p.stdout);sys.stderr.write(p.stderr);raise SystemExit(p.returncode)'
    return rpc(host,wrapper,timeout+15)

def main():
    state=dict(stage='offline_environment_check',pass_=False,commit=COMMIT,world=64,batch_sizes=[256,512,1024],source_modified=False,npu_initialized=False,occupancy_checked=False)
    def save():state['observed_at_utc']=datetime.now(timezone.utc).isoformat();(ROOT/'offline-state.json').write_text(json.dumps(state,indent=2))
    save()
    try:
        probe='import json,subprocess\nc=json.loads(subprocess.check_output(["docker","inspect","deepep_test"],text=True))[0];assert c["State"]["Running"] and c["HostConfig"]["NetworkMode"]=="host";print(json.dumps(dict(container=c["Id"],running=True,network_mode="host")))'
        with ThreadPoolExecutor(max_workers=8) as pool:state['environments']=list(pool.map(lambda h:dict(host=h,**rpc(h,probe)),HOSTS))
        files=['build_server.py','offline_cache.py','cache_tools.py','native_key.py']
        command(['ssh','-o','BatchMode=yes','root@7.248.102.57','mkdir -p '+str(ROOT)],20)
        command(['scp','-o','BatchMode=yes',*[str(ROOT/n) for n in files],'root@7.248.102.57:'+str(ROOT)+'/'],45)
        stage='import pathlib,subprocess,json\nroot=pathlib.Path('+repr(str(ROOT))+');subprocess.run(["docker","exec","deepep_test","mkdir","-p",str(root)],capture_output=True,check=True)\nfor name in '+repr(files)+':subprocess.run(["docker","cp",str(root/name),"deepep_test:"+str(root/name)],capture_output=True,check=True,timeout=20)\nprint(json.dumps(dict(pass_=True)))'
        rpc(HOSTS[0],stage,100);state['stage']='offline_cache_verification';save()
        source='import subprocess,sys,os\nenv=dict(os.environ);env["LD_LIBRARY_PATH"]='+repr(CANN+'/tools/hcc/aarch64-target-linux-gnu/lib64:')+'+env.get("LD_LIBRARY_PATH","")\np=subprocess.run([sys.executable,'+repr(str(ROOT/'build_server.py'))+'],capture_output=True,text=True,timeout=1000,env=env)\nsys.stdout.write(p.stdout);sys.stderr.write(p.stderr);raise SystemExit(p.returncode)'
        try:build=container(HOSTS[0],source,1030)
        except Exception:build=container(HOSTS[0],'print(open('+repr(str(ROOT/'prepare-result.json'))+').read())',20)
        state['build']=build;assert build['pass_'],'Offline artifact verification failed'
        names=['worker.py','profile_analysis.py','native_profile.py','launch.py','lease.py','occupancy.py','verify_server.py','cache_tools.py','extract_prepared.py','deploy_host.py','ownership_guard.py','measurement_finished.py']
        cfg=dict(commits={'faststart':COMMIT},builds=[build],script_hashes={n:hashlib.sha256((ROOT/n).read_bytes()).hexdigest() for n in names})
        (ROOT/'deployment-input.json').write_text(json.dumps(cfg,indent=2));state['stage']='offline_deployment';save()
        result=json.loads(command(['python3',str(ROOT/'deploy_bastion.py')],320));state['deployment']=result;assert result['pass_'],'Offline deployment verification failed'
        state.update(stage='podc_faststart_64p_offline_ready',pass_=True)
    except Exception as exc:state.update(error_type=type(exc).__name__,error=str(exc)[-1700:])
    save();print(json.dumps(state));return 0 if state['pass_'] else 1
if __name__=='__main__':raise SystemExit(main())
