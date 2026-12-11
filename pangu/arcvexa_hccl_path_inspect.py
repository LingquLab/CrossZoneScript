"""核对当前 HCCL 组件的 RoCE 引用、展开模式，并只做两机 eth0 TCP 控制探测。"""
import argparse
import concurrent.futures
import json
from pathlib import Path
import time

import arcvexa_mc2_16p as smoke

DIAG = r'''
import json,os,pathlib,re,socket
base=pathlib.Path('/usr/local/Ascend/cann-9.2.2')
roots=[base/'lib64',base/'aarch64-linux/lib64',pathlib.Path('/usr/local/Ascend/driver/lib64'),pathlib.Path('/usr/local/lib'),pathlib.Path('/usr/local/lib64')]
layouts=[];related=[];seen=set()
for root in roots:
 if not root.is_dir():continue
 real=root.resolve();layouts.append({'path':str(root),'resolved':str(real),'first_entries':sorted(p.name for p in root.iterdir())[:16]})
 for directory,dirs,names in os.walk(real,followlinks=True):
  pdir=pathlib.Path(directory)
  if len(pdir.relative_to(real).parts)>=2:dirs[:]=[]
  for name in names:
   p=pdir/name
   if '.so' not in name or not re.search(r'roce|verbs|hccp|rdma|hns|hrn',name,re.I) or not p.is_file():continue
   resolved=str(p.resolve())
   if resolved not in seen:related.append({'path':str(p),'resolved':resolved});seen.add(resolved)
refs=[]
for name in ('libhccl.so','libhccl_plf.so','libhccl_legacy.so','libhcomm.so'):
 p=base/'lib64'/name
 if not p.is_file():continue
 with p.open('rb') as stream:raw=stream.read(32000000)
 values=sorted({s.decode('ascii') for s in re.findall(rb'lib[A-Za-z0-9_.+-]*\.so(?:\.[0-9]+)*',raw)
                if re.search(rb'roce|verbs|hccp|rdma|urma|hns|hrn',s,re.I)})
 refs.append({'library':str(p.resolve()),'bytes':p.stat().st_size,'scanned_prefix_bytes':len(raw),'related_library_strings':values[:24]})
headers=[]
for directory in (base/'include',base/'aarch64-linux/include'):
 if not directory.is_dir():continue
 for p in list(directory.glob('hccl/*.h'))+list(directory.glob('hcomm/*.h')):
  if len(headers)>=8:break
  for i,line in enumerate(p.read_text(errors='replace').splitlines(),1):
   if re.search(r'EXPANSION|ExpansionMode|AIV_MODE|CCU_MODE|AI_CPU',line):headers.append({'path':str(p),'line':i,'declaration':line.strip()[:240]})
   if len(headers)>=8:break
logs=[]
logroot=pathlib.Path.home()/'ascend/log/run/plog'
if logroot.is_dir():
 for p in sorted(logroot.glob('plog-'+str(PID)+'_*'))[-1:]:
  matches=[{'line':i,'text':line[:550]} for i,line in enumerate(p.read_text(errors='replace').splitlines(),1)
           if re.search(r'OP_EXPANSION_MODE|opExpansionMode|[Ii]f[Nn]ame|host_cpu_roce|SOCKET_IFNAME|[Nn]et[Pp]rotocol',line)]
  logs.append({'path':str(p),'mode_and_interface_lines':matches[:18]})
print('ARCVEXA_REMOTE_RESULT '+json.dumps({'hostname':socket.gethostname(),'library_layouts':layouts,'related_libraries':related[:40],
 'component_library_references':refs,'header_mode_evidence':headers,'own_task_logs':logs}))
'''


def tcp():
    server='''import json,socket
with socket.socket() as s:
 s.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1);s.bind(("172.16.34.50",29682));s.listen(1);s.settimeout(10)
 c,a=s.accept()
 with c:
  c.settimeout(4);assert c.recv(32)==b"arcvexa-eth0";c.sendall(b"ok")
print('ARCVEXA_REMOTE_RESULT '+json.dumps({"ready":True,"peer":a[0]}))
'''
    client='''import json,socket,time
deadline=time.monotonic()+7
while True:
 try:
  with socket.create_connection(("172.16.34.50",29682),timeout=2) as s:
   s.sendall(b"arcvexa-eth0");assert s.recv(16)==b"ok"
  break
 except OSError:
  if time.monotonic()>deadline:raise
  time.sleep(0.25)
print('ARCVEXA_REMOTE_RESULT '+json.dumps({"ready":True}))
'''
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        future=pool.submit(smoke.remote,'ma-0',server,20)
        time.sleep(0.8)
        result=smoke.remote('ma-1',client,timeout=18)
        listener=future.result()
    return {'server':listener,'client':result,'ready':listener.get('ready',False) and result.get('ready',False)}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,help='Bridge 参数文件；目标为本轮失败的 ma-0/ma-1')
    parser.parse_args()
    job=Path('D:/cross_zone/ArcVexa/run/experiments/mc2-16p-20261211T113944Z-08f8ffa0')
    smoke.CAPTURE_DIR=job/'hccl-path-captures';smoke.CAPTURE_DIR.mkdir(exist_ok=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        futures={h:pool.submit(smoke.remote,h,'PID='+str(pid)+'\n'+DIAG,timeout=50,activate=True)
                 for h,pid in (('ma-0',297763),('ma-1',246468))}
        hosts={h:f.result() for h,f in futures.items()}
    result={'configuration_modified':False,'npu_collective_launched':False,'library_inspection':hosts,'eth0_tcp':tcp()}
    (job/'hccl-path-inspection.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    assert len(json.dumps(result).encode())<50000
    print(json.dumps(result))


if __name__=='__main__':
    main()
