"""CPU-only repair of compiler-version identity, then offline redeployment verification."""
import json
from pathlib import Path
from transport import WORK,ROOT,CANN,put_file,rpc,inside

def main():
 state=json.loads((WORK/'prepare-state.json').read_text(encoding='utf-8'));assert state['pass_']
 for name in ['cache_tools.py','rekey_server.py']:
  dst=ROOT+'/'+name;put_file('7.248.102.57',Path(__file__).parent/name,dst)
  rpc('7.248.102.57','import subprocess,json\np=subprocess.run(["docker","cp",'+repr(dst)+',"deepep_test:"+'+repr(dst)+'],capture_output=True,text=True,timeout=30);assert p.returncode==0,p.stderr[-700:]\nprint(json.dumps(dict(pass_=True)))\n',45)
 code='import os,subprocess,sys\nenv=dict(os.environ);env["LD_LIBRARY_PATH"]='+repr(CANN+'/tools/hcc/aarch64-target-linux-gnu/lib64:')+'+env.get("LD_LIBRARY_PATH","")\np=subprocess.run([sys.executable,'+repr(ROOT+'/rekey_server.py')+'],capture_output=True,text=True,env=env,timeout=180)\nsys.stdout.write(p.stdout)\nsys.stderr.write(p.stderr)\nraise SystemExit(p.returncode)\n'
 result=inside('7.248.102.57',code,200)
 state.update(stage='offline_ready',build_result=result,pass_=result['pass_']);(WORK/'prepare-state.json').write_text(json.dumps(state,indent=2),encoding='utf-8')
 (WORK/'cache-identity-repair.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
 from deploy import main as redeploy
 return redeploy()

if __name__=='__main__':raise SystemExit(main())
