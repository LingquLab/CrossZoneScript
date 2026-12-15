"""Read-only NPU and communication-resource occupancy on the requested server."""
import argparse,json,runpy,subprocess,sys
from pathlib import Path
remote_code=r"""
import json,pathlib,socket,subprocess
assert socket.gethostname()=='root-184'
resources={};owners=set()
for kind in ('qp','cq','mr','ctx'):
 r=subprocess.run(['rdma','-j','resource','show',kind],capture_output=True,text=True,timeout=15)
 if r.returncode:
  resources[kind]={'status':'unknown'};continue
 data=json.loads(r.stdout);pids=set();count=0
 def walk(obj,nic=None):
  global count
  if isinstance(obj,list):
   for x in obj:walk(x,nic)
  elif isinstance(obj,dict):
   nic=obj.get('ifname',obj.get('dev',nic))
   if str(nic).startswith('hrn5_') and int(obj.get('pid',0))>0:
    count+=1;pids.add(int(obj['pid']))
   for v in obj.values():
    if isinstance(v,(dict,list)):walk(v,nic)
 walk(data);owners.update(pids)
 resources[kind]={'status':'known','user_entries':count,'pids':sorted(pids)[:64]}
processes=[]
for pid in sorted(owners)[:64]:
 p=pathlib.Path('/proc')/str(pid)
 try:
  st=(p/'stat').read_text().rsplit(') ',1)[1].split()
  processes.append({'pid':pid,'ppid':int(st[1]),'exe':(p/'exe').resolve(strict=True).name})
 except OSError:pass
print(json.dumps({'host':'90.90.93.184','resources':resources,'processes':processes},separators=(',',':')))
"""
def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',required=True);p.parse_args()
 here=Path(__file__).resolve().parent
 inventory={'version':1,'defaults':{'user':'root','devices':list(range(16)),'probe_timeout_seconds':30},'environments':[{'name':'server184','host':'90.90.93.184'}]}
 path=Path('server184-env-list.json');path.write_text(json.dumps(inventory))
 r=subprocess.run([sys.executable,str(here/'npu_status_check.py'),str(path)],capture_output=True,text=True,timeout=65)
 assert r.returncode in (0,1,3),'status checker failed'
 npu=json.loads(r.stdout)
 remote=runpy.run_path(str(here/'operator_full_run.py'))['remote']
 r=remote('root@90.90.93.184',['python3','-c',remote_code],timeout=80)
 Path('status184-resource.log').write_bytes(r.stderr)
 out={'read_only':True,'npu':npu,'resource_query_exit':r.returncode}
 if r.returncode==0:out['communication']=json.loads(r.stdout)
 else:out['communication']={'status':'unknown'}
 value=json.dumps(out,separators=(',',':'));assert len(value.encode())<14000
 print(value)
if __name__=='__main__':main()
