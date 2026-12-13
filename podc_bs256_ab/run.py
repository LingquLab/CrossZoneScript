"""Execute one already-staged experiment and return bounded native observations."""
import json
from transport import ROOT,WORK,COMMITS,jump

def run_case(case_name):
 assert case_name in ['a_profile','b_baseline','c_baseline','b_profile']
 deployment=json.loads((WORK/'deployment-state.json').read_text(encoding='utf-8'));assert deployment['pass_'] and deployment['commits']==COMMITS
 source='import json,subprocess\np=subprocess.run(["python3",'+repr(ROOT+'/controller.py')+','+repr(case_name)+'],capture_output=True,text=True,timeout=1500)\nr=json.loads(p.stdout);r["controller_exit_code"]=p.returncode\nprint(json.dumps(r))\n'
 result=jump(source,1530);(WORK/(case_name+'-state.json')).write_text(json.dumps(result,indent=2),encoding='utf-8')
 export=json.loads(json.dumps(result))
 for case in export.get('cases',[]):
  case.pop('round_max_us',None);case.pop('node_logs',None)
  if 'reference_measured_call' in case:case['reference_measured_call']['profile'].pop('families',None)
 payload=json.dumps(export)
 if len(payload.encode())>55000:
  for case in export.get('cases',[]):
   details=case.get('native_details',{});timeline=details.pop('aiv1_core0_timeline',[])
   details['timeline_events_saved_for_separate_return']=len(timeline)
  payload=json.dumps(export)
 assert len(payload.encode())<60000
 print(payload);return 0 if result['pass_'] else 1
