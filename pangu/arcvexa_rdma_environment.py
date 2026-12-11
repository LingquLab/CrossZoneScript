"""只读采集 MC2 任务所用宿主进程限额、RDMA 设备权限和通信库来源，不创建 CQ 或启动 collective。"""
import argparse
import concurrent.futures
import json
from pathlib import Path

import arcvexa_mc2_16p as smoke

DIAG = r'''
import json,os,pathlib,resource,shutil,socket,subprocess,sys
def read(p,limit=500):
 try:return pathlib.Path(p).read_text(errors='replace').strip()[:limit]
 except OSError:return None
data={'hostname':socket.gethostname(),'user_id':os.getuid(),'group_ids':os.getgroups(),
 'python':sys.executable,'limits':{name:list(resource.getrlimit(getattr(resource,name))) for name in ('RLIMIT_MEMLOCK','RLIMIT_NOFILE','RLIMIT_NPROC')}}
data['memory']=[line for line in pathlib.Path('/proc/meminfo').read_text().splitlines() if line.startswith(('MemTotal:','MemAvailable:','SwapFree:'))]
data['process_locked_memory']=[line for line in pathlib.Path('/proc/self/status').read_text().splitlines() if line.startswith('VmLck:')]
device_root=pathlib.Path('/dev/infiniband');data['device_nodes']=[]
if device_root.is_dir():
 for p in sorted(device_root.iterdir())[:32]:
  s=p.stat();data['device_nodes'].append({'path':str(p),'mode':oct(s.st_mode&0o777),'uid':s.st_uid,'gid':s.st_gid,'readable':os.access(p,os.R_OK),'writable':os.access(p,os.W_OK)})
sysroot=pathlib.Path('/sys/class/infiniband');data['rdma_devices']=[]
if sysroot.is_dir():
 for p in sorted(sysroot.iterdir())[:16]:
  item={'name':p.name,'driver':str((p/'device/driver').resolve()) if (p/'device/driver').exists() else None,
        'net_devices':[n.name for n in (p/'device/net').iterdir()] if (p/'device/net').is_dir() else [],'ports':[]}
  if (p/'ports').is_dir():
   for port in sorted((p/'ports').iterdir())[:4]:
    item['ports'].append({'port':port.name,**{n:read(port/n) for n in ('state','phys_state','link_layer','active_mtu')}})
  data['rdma_devices'].append(item)
data['tools']={name:shutil.which(name) for name in ('ibv_devices','ibv_devinfo','rdma','prlimit')}
data['libraries']=[]
site=pathlib.Path(sys.executable).resolve().parents[1]/'lib/python3.11/site-packages/torch_npu/lib/libtorch_npu.so'
for lib in (site,pathlib.Path('/usr/local/Ascend/cann-9.2.2/lib64/libhccl.so')):
 if not lib.is_file():continue
 p=subprocess.run(['ldd',str(lib)],capture_output=True,text=True,timeout=10)
 selected=[s.strip() for s in p.stdout.splitlines() if any(x in s.lower() for x in ('hccl','hcomm','ibverbs','rdma','hns','urma','ascend_hal','not found'))]
 data['libraries'].append({'path':str(lib),'resolved':str(lib.resolve()),'ldd_exit':p.returncode,'communication_dependencies':selected[:24]})
data['driver_version']=read('/usr/local/Ascend/driver/version.info',1500)
data['verbs_provider_configs']=[]
providers=pathlib.Path('/etc/libibverbs.d')
if providers.is_dir():
 for p in sorted(providers.glob('*.driver'))[:12]:data['verbs_provider_configs'].append({'name':p.name,'declaration':read(p,300)})
print()
print('ARCVEXA_REMOTE_RESULT '+json.dumps(data))
'''


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,help='Bridge 参数文件；只读检查 ma-0/ma-1')
    parser.parse_args()
    job=Path('D:/cross_zone/ArcVexa/run/experiments/mc2-16p-20261211T113944Z-08f8ffa0')
    smoke.CAPTURE_DIR=job/'rdma-environment-captures'
    smoke.CAPTURE_DIR.mkdir(exist_ok=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        values=list(pool.map(lambda host:smoke.remote(host,DIAG,timeout=40,activate=True),smoke.HOSTS))
    result={'read_only':True,'workloads_launched':False,'cq_creation_attempted':False,'hosts':dict(zip(smoke.HOSTS,values))}
    (job/'rdma-environment.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    assert len(json.dumps(result).encode())<50000
    print(json.dumps(result))


if __name__=='__main__':
    main()
