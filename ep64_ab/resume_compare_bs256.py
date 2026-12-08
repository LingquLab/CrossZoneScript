import json,logging,pathlib,runpy,time
from run_pod94_99 import parse_9499_hosts,ssh_connect_host
logging.disable(logging.CRITICAL)
u,entries=parse_9499_hosts()
h,pw=next((h,p) for h,p in entries if h=='141.61.94.103')
connected=False
for attempt in range(1,4):
 try:
  with ssh_connect_host(h,u,pw,attempts=1) as client:
   stdin,out,err=client.exec_command('true',timeout=10)
   stdin.close(); assert out.channel.recv_exit_status()==0
  connected=True
  break
 except Exception as exc:
  if type(exc).__name__!='AuthenticationException': raise
  if attempt<3: time.sleep(10)
assert connected, '94.103 authentication still unavailable after three spaced attempts; no test launched'
runpy.run_path(str(pathlib.Path(__file__).with_name('compare_bs256.py')),run_name='__main__')
