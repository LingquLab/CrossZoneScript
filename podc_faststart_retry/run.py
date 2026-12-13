"""Run the already-deployed 64P formal fast-start performance cases without additional preparation."""
import json
from prepare import ROOT,WORK,jump

def main():
    state=json.loads((WORK/'offline-state.json').read_text(encoding='utf-8'));assert state['pass_'] and state['world']==64 and state['commit']=='6ed077d7fc75c46ca328fd1b08f9997caa4ca719'
    source='import subprocess,sys\np=subprocess.run(["python3",'+repr(ROOT+'/controller.py')+'],capture_output=True,text=True,timeout=3000)\nsys.stdout.write(p.stdout);sys.stderr.write(p.stderr);raise SystemExit(p.returncode)'
    result=jump(source,3030);(WORK/'benchmark-state.json').write_text(json.dumps(result,indent=2),encoding='utf-8');print(json.dumps(result));return 0 if result.get('pass_') else 1
if __name__=='__main__':raise SystemExit(main())
