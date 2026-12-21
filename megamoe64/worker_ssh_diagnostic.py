"""Locate the current job's reachable worker SSH endpoints and classify failures."""
import json
import os
import subprocess
from pathlib import Path

REMOTE = r'''
import concurrent.futures, json, os, socket, subprocess, shlex
JOB='ma-job-4a055577-8d4d-4c2e-a34c-d063605b2f9b'
assert os.environ.get('MA_JOB_NAME')==JOB and os.environ.get('VC_TASK_INDEX')=='0'
NODES=[('10.129.106.45',30087),('10.129.107.64',30088),('10.129.107.153',30091),('10.129.108.218',30092),('10.129.105.119',30096),('10.129.105.85',30097),('10.129.105.57',30098),('10.129.110.246',30099)]
def banner(ip,port,timeout):
 try:
  with socket.create_connection((ip,port),timeout=timeout) as s:
   s.settimeout(timeout)
   try:return 'ssh_banner' if s.recv(128).startswith(b'SSH-') else 'other_banner'
   except socket.timeout:return 'banner_timeout'
 except OSError as exc:return type(exc).__name__
def check(i,port,config):
 host=NODES[i][0]
 args=['ssh','-vv','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','-o','ConnectionAttempts=1','-o','StrictHostKeyChecking=accept-new']
 if config=='direct':args+=['-F','/dev/null']
 probe="import os,json;print(json.dumps([os.environ.get('MA_JOB_NAME'),os.environ.get('VC_TASK_INDEX')]))"
 args+=['-p',str(port),'root@'+host,'python3 -c '+shlex.quote(probe)]
 try:
  p=subprocess.run(args,stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=15)
  exit=p.returncode;out=p.stdout;err=p.stderr
 except subprocess.TimeoutExpired as exc:
  exit=None;out=(exc.stdout or b'').decode(errors='replace');err=(exc.stderr or b'').decode(errors='replace')
 ok=exit==0 and json.dumps([JOB,str(i)]) in out.splitlines()
 phase='before_connect'
 for pattern,label in [('Connection established','tcp_connected'),('Remote protocol version','banner_received'),('SSH2_MSG_KEXINIT received','key_exchange'),('Authenticated to','authenticated'),('Sending command:','command_sent'),('Exit status','command_exited')]:
  if pattern in err:phase=label
 return {'port':port,'config':config,'ok':ok,'exit':exit,'phase':phase}
def first(i):
 ip,port=NODES[i]
 b=banner(ip,port,3)
 return {'worker':i,'ip':ip,'old_port':port,'old_port_probe':b}
with concurrent.futures.ThreadPoolExecutor(max_workers=7) as ex:
 rows=list(ex.map(first,range(1,8)))
def scan(ports,indices):
 def query(job):
  i,p=job
  return (i,p) if banner(NODES[i][0],p,.3)=='ssh_banner' else None
 with concurrent.futures.ThreadPoolExecutor(max_workers=64) as ex:
  return [v for v in ex.map(query,((i,p) for i in indices for p in ports)) if v]
found={r['worker']:[r['old_port']] if r['old_port_probe']=='ssh_banner' else [] for r in rows}
missing=[i for i,v in found.items() if not v]
if missing:
 for i,p in scan(range(30000,30201),missing):found[i].append(p)
missing=[i for i,v in found.items() if not v]
if missing:
 for i,p in scan(range(30201,31001),missing):found[i].append(p)
def verify(row):
 i=row['worker'];row['discovered_ports']=found[i][:8];attempts=[]
 for p in found[i][:4] or [row['old_port']]:
  for config in ['default','direct']:
   attempt=check(i,p,config);attempts.append(attempt)
   if attempt['ok']:
    row.update(ok=True,ssh_port=p,config=config,handshake=attempts);return row
 row.update(ok=False,handshake=attempts[:4]);return row
with concurrent.futures.ThreadPoolExecutor(max_workers=7) as ex:
 rows=list(ex.map(verify,rows))
print(json.dumps({'gateway_ok':True,'workers':rows,'all_workers_reached':all(r['ok'] for r in rows),'npu_started':False},separators=(',',':')))
'''

def main():
    ssh=Path(os.environ.get('SystemRoot','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    argv=[str(ssh),'-o','BatchMode=yes','-o','IdentitiesOnly=yes','-o','ConnectTimeout=10','-o','StrictHostKeyChecking=accept-new','-i','C:/Users/d00943142/.ssh/public_huabei3_fp8.pem','-p','31139','root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com','python3 -']
    try:
        p=subprocess.run(argv,input=REMOTE,capture_output=True,text=True,timeout=230)
    except subprocess.TimeoutExpired:
        print(json.dumps({'gateway_ok':None,'status':'SSH diagnostic timeout','npu_started':False}))
        return 0
    rows=[json.loads(s) for s in p.stdout.splitlines() if s.startswith('{"gateway_ok"')]
    if rows:print(json.dumps(rows[-1],separators=(',',':')))
    else:print(json.dumps({'gateway_ok':False,'ssh_exit':p.returncode,'error':p.stderr[-250:],'npu_started':False}))
    return 0

if __name__=='__main__':raise SystemExit(main())
