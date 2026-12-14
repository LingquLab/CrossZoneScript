"""Test only the authorized master addresses and a bounded CPU TCPStore."""
import concurrent.futures
import json
from pathlib import Path
import shlex
import subprocess
import time
from prepare_843 import ROOT, SSH

HOSTS = ["ep64-" + str(n) for n in range(57, 65)]
RUN = "/home/codex-megamoe-ep64-843-20261214/smoke64-01"
ADDRESSES = ["192.168.0.50", "7.248.102.57", "7.248.103.57"]
SERVER = r'''
import json,socket,time
from pathlib import Path
r=Path(RUN);receipt=r/'network-listener-01.json';assert not receipt.exists()
server=socket.socket(socket.AF_INET,socket.SOCK_STREAM)
server.bind(('0.0.0.0',49831));server.listen(64);server.settimeout(1)
receipt.write_text(json.dumps(dict(listening=True,port=49831)))
deadline=time.monotonic()+100;accepted=0
while time.monotonic()<deadline:
 try:conn,peer=server.accept()
 except socket.timeout:continue
 with conn:
  conn.settimeout(2)
  try:data=conn.recv(32)
  except socket.timeout:continue
  if data==b'CZ64_NETCHECK':conn.sendall(b'Y');accepted+=1
  elif data==b'CZ64_FINISH' and peer[0]=='127.0.0.1':break
server.close();print(json.dumps(dict(accepted=accepted,stopped=True)))
'''
CLIENT = r'''
import fcntl,json,os,socket,struct
interfaces=[]
for _,name in socket.if_nameindex():
 try:
  with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as s:
   address=socket.inet_ntoa(fcntl.ioctl(s.fileno(),0x8915,struct.pack('256s',name.encode()[:15]))[20:24])
  interfaces.append(dict(name=name,ipv4=address))
 except OSError:pass
rows=[]
for address in ADDRESSES:
 for family,label in ((socket.AF_INET,'ipv4'),(socket.AF_INET6,'ipv4_mapped_ipv6')):
  try:
   with socket.socket(family,socket.SOCK_STREAM) as s:
    s.settimeout(3);s.connect((address if family==socket.AF_INET else '::ffff:'+address,49831))
    s.sendall(b'CZ64_NETCHECK');assert s.recv(1)==b'Y'
   rows.append(dict(address=address,family=label,connected=True))
  except (OSError,AssertionError) as e:rows.append(dict(address=address,family=label,connected=False,error_type=type(e).__name__))
print(json.dumps(dict(interfaces=interfaces,ld_preload=os.environ.get('LD_PRELOAD'),connections=rows)))
'''
STORE = r'''
from datetime import timedelta
import json,time
from pathlib import Path
import torch
import torch.distributed as dist
r=Path(RUN);started=r/('tcpstore-node'+str(NODE)+'-started.json')
with started.open('x') as out:json.dump(dict(node=NODE,address=ADDRESS),out)
store=dist.TCPStore(ADDRESS,49832,8,NODE==0,timeout=timedelta(seconds=45))
store.set('node'+str(NODE),'ready')
store.wait(['node'+str(n) for n in range(8)])
assert all(store.get('node'+str(n))==b'ready' for n in range(8))
if NODE==0:store.set('complete','yes');time.sleep(3)
else:assert store.get('complete')==b'yes'
result=dict(node=NODE,status='PASS',address=ADDRESS,torch=torch.__version__)
(r/('tcpstore-node'+str(NODE)+'-result.json')).write_text(json.dumps(result));print(json.dumps(result))
'''


def command(alias, code):
    return [SSH, "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=15",
            "-o", "ServerAliveCountMax=4", alias, "docker exec deepep_test python3 -c " + shlex.quote(code)]


def bind(code, **extra):
    return "\n".join(key + "=" + repr(value) for key, value in dict(RUN=RUN, ADDRESSES=ADDRESSES, **extra).items()) + "\n" + code


def query(alias, code, label, timeout=40):
    p = subprocess.run(command(alias, code), capture_output=True, timeout=timeout)
    (ROOT / (label + ".stdout")).write_bytes(p.stdout)
    (ROOT / (label + ".stderr")).write_bytes(p.stderr)
    assert p.returncode == 0, "CPU network check failed: " + label
    lines = [line for line in p.stdout.decode("utf-8", errors="replace").splitlines() if line.startswith("{")]
    assert lines, "Missing network diagnostic receipt"
    return json.loads(lines[-1])


def main():
    server_log = (ROOT / "rendezvous-echo-server.log").open("wb")
    server = subprocess.Popen(command("ep64-57", bind(SERVER)), stdin=subprocess.DEVNULL,
                              stdout=server_log, stderr=subprocess.STDOUT)
    ready_code = "import json; from pathlib import Path; p=Path(" + repr(RUN + "/network-listener-01.json") + "); print(json.dumps(dict(ready=p.exists())))"
    ready = False
    for attempt in range(8):
        assert server.poll() is None, "Scoped echo server failed; inspect its log"
        if query("ep64-57", ready_code, "rendezvous-server-ready", 15)["ready"]:
            ready = True
            break
        time.sleep(1)
    assert ready, "Scoped echo server not ready"
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        hosts = list(pool.map(lambda alias: dict(alias=alias, **query(alias, bind(CLIENT), alias + "-tcp-connectivity", 35)), HOSTS))
    stop_code = "import json,socket; s=socket.create_connection(('127.0.0.1',49831),3); s.sendall(b'CZ64_FINISH'); s.close(); print(json.dumps(dict(stop_requested=True)))"
    query("ep64-57", stop_code, "rendezvous-server-stop", 15)
    assert server.wait(timeout=110) == 0
    server_log.close()
    reachable = [address for address in ADDRESSES if all(any(row["address"] == address and row["family"] == "ipv4" and row["connected"]
                 for row in host["connections"]) for host in hosts)]
    report = dict(hosts=hosts, reachable_master_addresses=reachable, tcpstore=[], npu_workload_started=False)
    (ROOT / "rendezvous-network.json").write_text(json.dumps(report, indent=2))
    assert reachable, "No master address reachable from all eight containers; no NPU tests launched"
    address = reachable[0]
    processes = []
    for node, alias in enumerate(HOSTS):
        log = (ROOT / (alias + "-tcpstore.log")).open("wb")
        p = subprocess.Popen(command(alias, bind(STORE, NODE=node, ADDRESS=address)), stdin=subprocess.DEVNULL,
                             stdout=log, stderr=subprocess.STDOUT)
        processes.append((alias, p, log))
    deadline = time.monotonic() + 100
    while any(p.poll() is None for _, p, _ in processes):
        assert time.monotonic() < deadline, "CPU store launcher deadline exceeded; inspect receipts before replay"
        time.sleep(1)
    exits = [dict(alias=alias, exit=p.returncode) for alias, p, _ in processes]
    for _, _, log in processes:
        log.close()
    report.update(tcpstore=exits, selected_master_address=address)
    (ROOT / "rendezvous-network.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report))
    assert all(row["exit"] == 0 for row in exits), "CPU PyTorch TCPStore failed; inspect owned logs"


if __name__ == "__main__":
    main()
