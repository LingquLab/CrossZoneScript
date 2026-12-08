import contextlib,json,pathlib,runpy,time
from concurrent.futures import ThreadPoolExecutor
import run_pod94_99 as transport
user,entries=transport.parse_9499_hosts()
connect=transport.ssh_connect_host
clients={}
def one(item):
 host,password=item
 for attempt in range(1,4):
  try:
   client=connect(host,user,password,attempts=1)
   return host,client,None
  except Exception as exc:
   if type(exc).__name__!='AuthenticationException' or attempt==3:
    return host,None,type(exc).__name__
   time.sleep(10)
with ThreadPoolExecutor(max_workers=8) as pool:
 results=list(pool.map(one,entries))
for host,client,error in results:
 if client is not None: clients[host]=client
print(json.dumps({'phase':'ssh_preflight','hosts':[{'host':h,'authenticated':c is not None,'error_type':e} for h,c,e in results],'npu_work_started':False}),flush=True)
@contextlib.contextmanager
def borrowed(host,username,password,attempts=3):
 assert host in clients and username==user
 client=clients[host]
 assert client.get_transport() is not None and client.get_transport().is_active(), 'SSH transport lost; inspect execution state before rerun: '+host
 yield client
try:
 assert len(clients)==8,'SSH preflight incomplete; no workload launched'
 transport.ssh_connect_host=borrowed
 runpy.run_path(str(pathlib.Path(__file__).with_name('validate_remaining_then_perf.py')),run_name='__main__')
finally:
 for client in clients.values():client.close()
