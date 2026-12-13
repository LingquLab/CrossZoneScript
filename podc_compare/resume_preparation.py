"""Resume only the unfinished offline build; reuse verified source archives."""
from datetime import datetime,timezone
import json
from pathlib import Path
from transport import WORK,ROOT,COMMITS,put_file,rpc,inside

def main():
 state=json.loads((WORK/'prepare-state.json').read_text(encoding='utf-8'))
 assert state['commits']==COMMITS and state['stage']=='offline_failed'
 # Prior evidence proves transfer finished and no NPU kernel was launched.
 for name in ['build_server.py','offline_cache.py']:
  dst=ROOT+'/'+name;put_file('7.248.102.57',Path(__file__).parent/name,dst)
  source='import subprocess,json\np=subprocess.run(["docker","cp",'+repr(dst)+',"deepep_test:"+'+repr(dst)+'],capture_output=True,text=True,timeout=60);assert p.returncode==0,p.stderr[-700:]\nprint(json.dumps(dict(pass_=True)))\n'
  rpc('7.248.102.57',source,75)
 state.update(stage='offline_build',resumed_without_refetch=True,observed_at_utc=datetime.now(timezone.utc).isoformat())
 (WORK/'prepare-state.json').write_text(json.dumps(state,indent=2),encoding='utf-8')
 code='import subprocess,sys\np=subprocess.run([sys.executable,'+repr(ROOT+'/build_server.py')+'],capture_output=True,text=True,timeout=1550)\nsys.stdout.write(p.stdout)\nsys.stderr.write(p.stderr)\nraise SystemExit(p.returncode)\n'
 result=inside('7.248.102.57',code,1580)
 state.update(stage='offline_ready' if result['pass_'] else 'offline_failed',build_result=result,pass_=result['pass_'],observed_at_utc=datetime.now(timezone.utc).isoformat())
 (WORK/'prepare-state.json').write_text(json.dumps(state,indent=2),encoding='utf-8');print(json.dumps(state))
 return 0 if state['pass_'] else 1

if __name__=='__main__':raise SystemExit(main())
