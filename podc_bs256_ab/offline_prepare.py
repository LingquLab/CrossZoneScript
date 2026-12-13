"""Complete only offline A/B preparation and deployment; no NPU initialization."""
import contextlib,io,json
import prepare,deploy
from transport import WORK

def main():
 with contextlib.redirect_stdout(io.StringIO()):code=prepare.main()
 state=json.loads((WORK/'prepare-state.json').read_text(encoding='utf-8'))
 if code:print(json.dumps(state));return code
 with contextlib.redirect_stdout(io.StringIO()):code=deploy.main()
 result=json.loads((WORK/'deployment-state.json').read_text(encoding='utf-8'));result['builds']=state['build_result']['branches'];result['previous_old_snapshot_timer_on_runs']=state['build_result']['previous_old_snapshot_timer_on_runs']
 payload=json.dumps(result);assert len(payload.encode())<60000;print(payload);return code
if __name__=='__main__':raise SystemExit(main())
