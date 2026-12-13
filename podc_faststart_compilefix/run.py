"""Run the prepared 3-case fast-start performance matrix; no compilation or staging."""
import json
from transport import WORK,ROOT,COMMITS,jump

def main():
 deployment=json.loads((WORK/'deployment-state.json').read_text(encoding='utf-8'))
 assert deployment['pass_'] and deployment['commits']==COMMITS and len(deployment['nodes'])==8
 source='import json,subprocess,sys\np=subprocess.run(["python3",'+repr(ROOT+'/controller.py')+'],capture_output=True,text=True,timeout=8200)\nresult=json.loads(p.stdout)\nresult["controller_exit_code"]=p.returncode\nprint(json.dumps(result))\n'
 result=jump(source,8250)
 (WORK/'benchmark-state.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
 export=json.loads(json.dumps(result))
 for case in export.get('cases',[]):
  case.pop('round_max_us',None);case.pop('node_logs',None)
  call=case.get('reference_measured_call',{})
  if call:call.get('profile',{}).pop('families',None)
 export['pc_state_path']=str(WORK/'benchmark-state.json');export['green_results_root']=ROOT+'/results'
 payload=json.dumps(export);assert len(payload.encode())<60000,'Select a smaller saved summary'
 print(payload);return 0 if result['pass_'] else 1

if __name__=='__main__':raise SystemExit(main())
