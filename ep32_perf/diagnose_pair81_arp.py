"""Temporary single-interface probe plus bounded peer ARP observation."""
import pathlib,runpy,subprocess,json,concurrent.futures,time
HERE=pathlib.Path(__file__).resolve().parent
CAPTURE=r'''
import socket,select,time,json
rows=[]
with socket.socket(socket.AF_PACKET,socket.SOCK_RAW,socket.htons(0x0806)) as sock:
 sock.bind(('ens100f0',0));sock.setblocking(False);deadline=time.monotonic()+18
 while time.monotonic()<deadline:
  if not select.select([sock],[],[],max(0,deadline-time.monotonic()))[0]:break
  d=sock.recv(4096)
  if len(d)<42 or d[12:14]!=b'\x08\x06':continue
  src=socket.inet_ntoa(d[28:32]);dst=socket.inet_ntoa(d[38:42])
  if src not in ['30.30.30.117','30.30.30.101'] and dst not in ['30.30.30.117','30.30.30.101']:continue
  row={'op':int.from_bytes(d[20:22],'big'),'sender':src,'target':dst,'mac':d[22:28].hex(':')}
  if row not in rows:rows.append(row)
print(json.dumps({'arp_packets':rows[:12]}))
'''
def main():
 m=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py')
 def remote(h,code):
  pre=list(m['PRE'])+['-o','ConnectTimeout=10']
  if h.endswith('.79'):pre+=['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new']
  p=subprocess.run(pre+['root@'+h,'python3 -'],input=code,capture_output=True,text=True,timeout=70)
  assert p.returncode==0,p.stderr[-400:]
  return {'host':h,'evidence':json.loads(p.stdout)}
 code=runpy.run_path(str(HERE/'configure_pair81_network.py'))['REMOTE']
 code=code.replace("names=['ens100f0','ens101f0','ens102f0','ens103f0','enP1s104f0','enP1s105f0','enP1s106f0','enP1s107f0']","names=['ens100f0']").replace('len(before)==8','len(before)==1').replace('network-configuration-once.json','arp-diagnostic-once.json')
 code=code.replace("assert p.returncode==0,dev+' peer ping failed'", "raise RuntimeError('diagnostic_complete ping_rc='+str(p.returncode)+' neighbours='+subprocess.check_output(['ip','-j','neigh','show','dev',dev],text=True)[:400])")
 with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
  capture=pool.submit(remote,'90.90.93.79',CAPTURE);time.sleep(2)
  probe=pool.submit(remote,'90.90.93.81',code)
  rows=[probe.result(),capture.result()]
 pathlib.Path('pair81-arp-diagnostic.json').write_text(json.dumps(rows));print(json.dumps({'hosts':rows}))
if __name__=='__main__':main()
