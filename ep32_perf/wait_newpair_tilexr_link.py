"""Wait again only for verified prelaunch admission loss; never replay device failure."""
import pathlib,sys,time,json,contextlib
HERE=pathlib.Path(__file__).resolve().parent

def main():
 sys.path.insert(0,str(HERE))
 from pidfd_compat import patch_guard
 source=(HERE/'run_newpair_tilexr_link.py').read_text().replace("guard=(HERE/'guard_finish_on_foreign.py').read_text()","guard=patch_guard((HERE/'guard_finish_on_foreign.py').read_text())").replace("agent_python='/usr/bin/python3'","agent_python='/root/ep8flow/bin/python'").replace('newpair-tilexr-link-status.json','newpair-tilexr-link-v3-status.json')
 deadline=time.monotonic()+5400
 for attempt in range(1,31):
  ns={'__name__':'admitted_link','__file__':str(HERE/'run_newpair_tilexr_link.py'),'patch_guard':patch_guard};exec(compile(source,'admitted-link.py','exec'),ns)
  failure=None
  with pathlib.Path('newpair-link-v3-attempt-'+str(attempt)+'.log').open('x',encoding='utf-8') as log:
   try:
    with contextlib.redirect_stdout(log):ns['main']()
   except AssertionError as exc:failure=exc
  state=json.loads(pathlib.Path('newpair-tilexr-link-v3-status.json').read_text());result=state.get('result',{})
  if failure is None:
   print(json.dumps({'attempt':attempt,'result':result}));return
  if result.get('execution_status')!='NOT_LAUNCHED_WAIT':raise failure
  assert all(not x['evidence'].get('samples') for x in result['hosts'])
  print(json.dumps({'attempt':attempt,'status':'WAITING_IDLE','reason':result.get('reason')}),flush=True)
  assert time.monotonic()<deadline,'Admission waiting budget exhausted; no test result'
  time.sleep(30)
 raise RuntimeError('Admission repeatedly lost; no device test completed')

if __name__=='__main__':main()
