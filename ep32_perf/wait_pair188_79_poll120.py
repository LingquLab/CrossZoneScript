"""Wait again only for verified prelaunch admission loss; never replay device failure."""
import pathlib,sys,time,json,contextlib,uuid
HERE=pathlib.Path(__file__).resolve().parent

def main():
 sys.path.insert(0,str(HERE))
 from pidfd_compat import patch_guard
 run_id=uuid.uuid4().hex[:12]
 status_file=pathlib.Path("pair188-79-poll120-"+run_id+"-status.json")
 print(json.dumps({"run_id":run_id,"status_file":str(status_file)}),flush=True)
 source=(HERE/'run_newpair_tilexr_link.py').read_text().replace("guard=(HERE/'guard_finish_on_foreign.py').read_text()","guard=patch_guard((HERE/'guard_finish_on_foreign.py').read_text())").replace("agent_python='/usr/bin/python3'","agent_python='/root/ep8flow/bin/python'").replace('newpair-tilexr-link-status.json',str(status_file))
 source=source.replace("'TILEXR_RDMA_DEVICE':'hrn5_0'", "'TILEXR_RDMA_DEVICE':'hrn5_6'").replace("str(rank),'0','512'", "str(rank),'12','512'")
 source=source.replace("build+'/install/lib:/root/deepep-validation-6473-newpair-v1/comm/lib:/usr/local/Ascend/cann-9.2.T101/lib64:/usr/local/Ascend/driver/lib64/driver'", "build+'/install/lib:/usr/local/Ascend/cann-9.2.T101/lib64:/usr/local/Ascend/driver/lib64/driver'")
 source=source.replace('time.sleep(30)', 'time.sleep(120)').replace('time.monotonic()+3600', 'time.monotonic()+7200')
 deadline=time.monotonic()+7200
 for attempt in range(1,31):
  ns={'__name__':'admitted_link','__file__':str(HERE/'run_newpair_tilexr_link.py'),'patch_guard':patch_guard};exec(compile(source,'admitted-link.py','exec'),ns)
  failure=None
  with pathlib.Path('newpair-link-'+run_id+'-attempt-'+str(attempt)+'.log').open('x',encoding='utf-8') as log:
   try:
    with contextlib.redirect_stdout(log):ns['main']()
   except AssertionError as exc:failure=exc
  state=json.loads(status_file.read_text());result=state.get('result',{})
  if failure is None:
   print(json.dumps({'attempt':attempt,'result':result}));return
  if result.get('execution_status')!='NOT_LAUNCHED_WAIT':raise failure
  assert all(not x['evidence'].get('samples') for x in result['hosts'])
  print(json.dumps({'attempt':attempt,'status':'WAITING_IDLE','reason':result.get('reason')}),flush=True)
  assert time.monotonic()<deadline,'Admission waiting budget exhausted; no test result'
  time.sleep(120)
 raise RuntimeError('Admission repeatedly lost; no device test completed')

if __name__=='__main__':main()
