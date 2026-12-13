"""Complete offline preparation and all-host preflight; never claim or initialize NPUs."""
import contextlib,io,json
import prepare,deploy
from transport import WORK

def main():
 with contextlib.redirect_stdout(io.StringIO()):code=prepare.main()
 state=json.loads((WORK/'prepare-state.json').read_text(encoding='utf-8'))
 if code:
  print(json.dumps(state));return code
 with contextlib.redirect_stdout(io.StringIO()):code=deploy.main()
 result=json.loads((WORK/'deployment-state.json').read_text(encoding='utf-8'))
 result['builds']=state['build_result']['branches']
 print(json.dumps(result));return code

if __name__=='__main__':raise SystemExit(main())
