"""Read-only host qualification; raw captures remain green-local."""
import pathlib,subprocess,json,runpy,shlex
REMOTE=r'''
import pathlib,subprocess,json,os,platform,hashlib,ipaddress,xml.etree.ElementTree as ET
out={'identity':{'hostname':platform.node(),'arch':platform.machine(),'uid':os.getuid()},'commands':{},'files':{},'rdma':[]}
def cmd(k,a,t=15):
 try:
  r=subprocess.run(a,capture_output=True,text=True,timeout=t);out['commands'][k]={'rc':r.returncode,'stdout':r.stdout[:24000],'stderr':r.stderr[:1000]};return r.stdout if r.returncode==0 else ''
 except Exception as e: out['commands'][k]={'error':type(e).__name__};return ''
cmd('memory',['free','-b']);cmd('disk',['df','-B1','/root','/tmp'])
cmd('npu_list',['npu-smi','info','-l']);cmd('npu_table',['npu-smi','info'])
import re
cards=[int(x) for x in re.findall(r'NPU ID\s*:\s*(\d+)',out['commands'].get('npu_list',{}).get('stdout',''))]
out['enumerated_cards']=cards
for i in cards[:32]:
 cmd('health_'+str(i),['npu-smi','info','-t','health','-i',str(i)])
 cmd('fault_'+str(i),['npu-smi','info','-t','board','-i',str(i)])
 cmd('proc_mem_'+str(i),['npu-smi','info','-t','proc-mem','-i',str(i)])
for name in ['/usr/local/Ascend/driver/version.info','/usr/local/Ascend/cann-9.3.0','/usr/local/Ascend/ascend-toolkit/latest']:
 p=pathlib.Path(name);v={'exists':p.exists(),'realpath':str(p.resolve())}
 if p.is_file():v['version_text']=p.read_text(errors='replace')[:2000]
 if p.is_dir():
  v['bisheng']=[str(x) for x in p.glob('**/bin/bisheng')][:5]
  v['version_metadata']=[{'path':str(x),'text':x.read_text(errors='replace')[:1200]} for x in list(p.glob('**/ascend_toolkit_install.info'))[:3]]
 out['files'][name]=v
for name in ['/var/run/ascend-topologyd/virtualTopology.xml','/etc/hccl_rootinfo.json']:
 p=pathlib.Path(name);v={'exists':p.is_file()}
 if p.is_file():
  b=p.read_bytes();v.update(bytes=len(b),sha256=hashlib.sha256(b).hexdigest())
  try:
   if name.endswith('.xml'):
    x=ET.fromstring(b);v['parse_ok']=True;v['element_count']=sum(1 for _ in x.iter())
   else:
    x=json.loads(b);v['parse_ok']=True;v['server_count']=len(x.get('server_list',[]));v['device_count']=sum(len(s.get('device',[])) for s in x.get('server_list',[]))
  except Exception:v['parse_ok']=False
 out['files'][name]=v
cmd('nic',['ip','-j','address']);cmd('route',['ip','-j','route','get','90.90.93.86']);cmd('listeners',['ss','-H','-lnt'])
for h in pathlib.Path('/sys/class/infiniband').glob('*'):
 for port in (h/'ports').glob('*'):
  gids=[]
  for p in (port/'gids').glob('*'):
   try:
    val=p.read_text().strip();ip=ipaddress.IPv6Address(val)
    if int(ip):gids.append({'index':int(p.name),'ipv6':str(ip)})
   except Exception:pass
  out['rdma'].append({'hca':h.name,'port':port.name,'state':(port/'state').read_text().strip(),'gids':gids})
py=cmd('python_candidates',['sh','-c','command -v python3.11; ls /root/*/bin/python3.11 /root/*/*/bin/python3.11 2>/dev/null | head -8'])
for p in dict.fromkeys(py.splitlines()):
 if pathlib.Path(p).is_file():cmd('python_'+p,[p,'-c',"import json,torch,torch_npu;print(json.dumps({'torch':torch.__version__,'torch_npu':torch_npu.__version__,'npu_initialized':torch.npu.is_initialized()}))"],25)
out['existing_build_roots']=[str(p) for p in pathlib.Path('/root/deepep-build-validation').glob('*')][:30]
print(json.dumps(out))
'''
def main():
 s=pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829')
 m=runpy.run_path(str(s/'productfa10-performance-driver.py'))
 r=subprocess.run(list(m['PRE'])+['-o','BatchMode=yes','-o','ConnectTimeout=10','-o','ConnectionAttempts=1','root@90.90.93.188','python3 -'],input=REMOTE,capture_output=True,text=True,timeout=420)
 pathlib.Path('host188-raw-stdout.log').write_text(r.stdout,encoding='utf-8');pathlib.Path('host188-raw-stderr.log').write_text(r.stderr,encoding='utf-8')
 if r.returncode:
  print(json.dumps({'status':'BLOCKED','boundary':'SSH_OR_REMOTE_INSPECTION','exit_code':r.returncode,'auth_failed':'Permission denied' in r.stderr}));return
 d=json.loads(r.stdout.strip().splitlines()[-1]);pathlib.Path('host188-evidence.json').write_text(json.dumps(d),encoding='utf-8')
 # Conservative: software/native SDK, topology semantics and peer fabric require correlation before pair admission.
 brief={'status':'NEEDS_PREPARATION','identity':d['identity'],'enumerated_cards':d['enumerated_cards'],'rdma_ports':d['rdma'],'files':d['files'],'existing_build_roots':d['existing_build_roots'],'commands':{k:v for k,v in d['commands'].items() if k in ['memory','disk','npu_list','npu_table','route'] or k.startswith('python_')},'pending':['peer86 reverse route and fabric correlation','topology/rootinfo semantic mapping','per-card health/occupancy interpretation','verified CANN93 SDK and native builds on host188']}
 print(json.dumps(brief))
if __name__=='__main__':main()
