"""Pin source on green PC and finish build/deployment without requesting idle NPUs."""
from pathlib import Path
import base64,hashlib,json
from constants import ROOT,COMMITS
from transport import WORK,jump,run,ssh_program
from source_archive import source_archive


def main():
 WORK.mkdir(parents=True,exist_ok=True);state=dict(stage='source_fetch',pass_=False,commits=COMMITS,world=64,npu_initialized=False,resources_reserved=False)
 try:
  archive=source_archive('dataflag',COMMITS['dataflag']);here=Path(__file__).parent
  state['stage']='script_deployment'
  files={p.name:dict(data=base64.b64encode(p.read_bytes()).decode(),sha256=hashlib.sha256(p.read_bytes()).hexdigest()) for p in here.glob('*.py')}
  source='import base64,hashlib,pathlib,json\nroot=pathlib.Path('+repr(ROOT)+');root.mkdir(parents=True,exist_ok=True)\nfor name,item in '+repr(files)+'.items():\n data=base64.b64decode(item["data"]);assert hashlib.sha256(data).hexdigest()==item["sha256"];p=root/name\n if not p.is_file() or hashlib.sha256(p.read_bytes()).hexdigest()!=item["sha256"]:p.write_bytes(data)\nprint(json.dumps(dict(pass_=True)))'
  assert jump(source,40)['pass_']
  state['stage']='source_deployment'
  data=archive.read_bytes();digest=hashlib.sha256(data).hexdigest();target=ROOT+'/dataflag-source.tar.gz'
  code='import pathlib,sys,hashlib,json\np=pathlib.Path('+repr(target)+');data=sys.stdin.buffer.read();assert hashlib.sha256(data).hexdigest()=='+repr(digest)+'\nif not p.is_file() or hashlib.sha256(p.read_bytes()).hexdigest()!='+repr(digest)+':p.write_bytes(data)\nprint(json.dumps(dict(pass_=True)))'
  raw=run([ssh_program(),'-T','-o','BatchMode=yes','-o','ConnectTimeout=8','-p','8120','root@7.221.134.132','python3 -B -c '+__import__('shlex').quote(code)],120,input=data)
  assert json.loads(raw)['pass_']
  state['stage']='offline_build_and_deployment'
  source='import subprocess,sys,json\np=subprocess.run(["python3","-B",'+repr(ROOT+'/prepare_bastion.py')+'],capture_output=True,text=True,timeout=4200)\nassert p.stdout.strip(),"No offline summary: "+p.stderr[-1000:]\nresult=json.loads(p.stdout);print(json.dumps(result))'
  state=jump(source,4240)
 except Exception as exc:state.update(error_type=type(exc).__name__,error=str(exc)[-2000:])
 (WORK/'offline-state.json').write_text(json.dumps(state,indent=2),encoding='utf-8');print(json.dumps(state));return 0 if state.get('pass_') else 1

if __name__=='__main__':raise SystemExit(main())
