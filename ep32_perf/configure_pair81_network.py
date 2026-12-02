"""Configure isolated test interfaces, ARP-check addresses, roll back on failure."""
import pathlib,runpy,subprocess,json
REMOTE=r'''
import socket,struct,time,pathlib,subprocess,json,select
names=['ens100f0','ens101f0','ens102f0','ens103f0','enP1s104f0','enP1s105f0','enP1s106f0','enP1s107f0']
r=pathlib.Path('/root/deepep-validation-6473-pair79-81');r.mkdir(exist_ok=True)
links=json.loads(subprocess.check_output(['ip','-j','addr','show'],text=True));before={x['ifname']:x for x in links if x['ifname'] in names}
assert len(before)==8 and all(not any(a['scope']=='global' for a in x.get('addr_info',[])) for x in before.values())
ledger=r/'network-configuration-once.json'
with ledger.open('x') as f:json.dump({'before':before,'status':'CLAIMED'},f)
added=[]
def cmd(args):subprocess.run(args,check=True,capture_output=True,timeout=10)
def free(dev,ip):
 mac=bytes.fromhex((pathlib.Path('/sys/class/net')/dev/'address').read_text().strip().replace(':',''))
 target=socket.inet_aton(ip)
 packet=b'\xff'*6+mac+b'\x08\x06'+struct.pack('!HHBBH',1,0x0800,6,4,1)+mac+b'\x00'*4+b'\x00'*6+target
 with socket.socket(socket.AF_PACKET,socket.SOCK_RAW,socket.htons(0x0806)) as sock:
  sock.bind((dev,0));sock.setblocking(False)
  for _ in range(2):
   sock.send(packet);deadline=time.monotonic()+1
   while time.monotonic()<deadline:
    if not select.select([sock],[],[],max(0,deadline-time.monotonic()))[0]:break
    data=sock.recv(4096)
    if len(data)>=42 and data[12:14]==b'\x08\x06' and data[22:28]!=mac and data[28:32]==target:return False
 return True
try:
 for dev in names:cmd(['ip','link','set','dev',dev,'mtu','4200','up'])
 time.sleep(3)
 rows=[]
 for i,dev in enumerate(names):
  assert (pathlib.Path('/sys/class/net')/dev/'carrier').read_text().strip()=='1',dev+' no carrier'
  ip='30.30.30.'+str(117+i);assert free(dev,ip),'ARP conflict '+ip
  cmd(['ip','addr','add',ip+'/24','dev',dev]);added.append((dev,ip))
  peer='30.30.30.'+str(101+i)
  p=subprocess.run(['ping','-I',dev,'-c','2','-W','2',peer],capture_output=True,text=True,timeout=8)
  assert p.returncode==0,dev+' peer ping failed'
  rows.append({'dev':dev,'local':ip,'peer':peer,'ping_pass':True})
 result={'status':'CONFIGURED','links':rows,'before':before}
except BaseException as exc:
 for dev,ip in added:subprocess.run(['ip','addr','del',ip+'/24','dev',dev],capture_output=True,timeout=10)
 for dev,x in before.items():subprocess.run(['ip','link','set','dev',dev,'mtu',str(x['mtu']),'up' if 'UP' in x['flags'] else 'down'],capture_output=True,timeout=10)
 result={'status':'ROLLED_BACK','error':str(exc)[:300]}
ledger.write_text(json.dumps(result));print(json.dumps({k:v for k,v in result.items() if k!='before'}))
'''
def main():
 shared=pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829');m=runpy.run_path(str(shared/'productfa10-performance-driver.py'))
 p=subprocess.run(list(m['PRE'])+['-o','ConnectTimeout=10','root@90.90.93.81','python3 -'],input=REMOTE,capture_output=True,text=True,timeout=150)
 assert p.returncode==0,p.stderr[-300:]
 result=json.loads(p.stdout);print(json.dumps(result));assert result['status']=='CONFIGURED'
if __name__=='__main__':main()
