"""在确认空闲的 ma-0/ma-1 上探测 hrn5_0 小 CQ 的创建与回收；无网络发送、无 NPU collective。"""
import argparse
import concurrent.futures
import json
from pathlib import Path

import arcvexa_mc2_16p as smoke

PROBE = smoke.OCCUPANCY + r'''
import ctypes,errno,fcntl,resource,signal
state=occupancy()
result={'hostname':socket.gethostname(),'occupancy':state,'memlock':list(resource.getrlimit(resource.RLIMIT_MEMLOCK)),
        'device':'hrn5_0','cq_entries':16,'network_data_sent':False,'npu_collective_launched':False,'attempts':[]}
held=[];devices=None;context=None;channel=None;cq=None;lib=None;provider=None
def interrupted(signum,frame):raise TimeoutError('bounded CQ probe exceeded 15 seconds')
signal.signal(signal.SIGALRM,interrupted)
def error_state():
 e=ctypes.get_errno()
 return {'errno':e,'error_name':errno.errorcode.get(e),'error_text':os.strerror(e) if e else None}
def memory_state():
 return [line for line in pathlib.Path('/proc/self/status').read_text().splitlines() if line.startswith(('VmLck:','VmPin:'))]
try:
 if not state['all_idle']:raise RuntimeError('Devices not confirmed idle; probe skipped')
 lock_root=pathlib.Path('/tmp/shmem-benchmark-npu-locks');lock_root.mkdir(exist_ok=True)
 for i in range(8):
  fd=os.open(lock_root/('npu-'+str(i)+'.lock'),os.O_RDWR|os.O_CREAT,0o600)
  held.append(fd);fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
 signal.alarm(15)
 name='/host-lib64/libibverbs.so.1.14.50.0'
 provider_name='/host-lib64/libhrn5-rdmav34.so'
 assert pathlib.Path(name).is_file() and pathlib.Path(provider_name).is_file(),'Observed native HCCL libraries not present'
 result['library_path']=name;result['provider_path']=provider_name
 lib=ctypes.CDLL(name,mode=ctypes.RTLD_GLOBAL,use_errno=True)
 provider=ctypes.CDLL(provider_name,mode=ctypes.RTLD_GLOBAL,use_errno=True)
 result['memory_before_context']=memory_state()
 signatures={
  'ibv_get_device_list':(ctypes.POINTER(ctypes.c_void_p),[ctypes.POINTER(ctypes.c_int)]),
  'ibv_get_device_name':(ctypes.c_char_p,[ctypes.c_void_p]),
  'ibv_open_device':(ctypes.c_void_p,[ctypes.c_void_p]),
  'ibv_create_comp_channel':(ctypes.c_void_p,[ctypes.c_void_p]),
  'ibv_create_cq':(ctypes.c_void_p,[ctypes.c_void_p,ctypes.c_int,ctypes.c_void_p,ctypes.c_void_p,ctypes.c_int]),
  'ibv_destroy_cq':(ctypes.c_int,[ctypes.c_void_p]),
  'ibv_destroy_comp_channel':(ctypes.c_int,[ctypes.c_void_p]),
  'ibv_close_device':(ctypes.c_int,[ctypes.c_void_p]),
  'ibv_free_device_list':(None,[ctypes.POINTER(ctypes.c_void_p)])}
 for symbol,(restype,argtypes) in signatures.items():
  func=getattr(lib,symbol);func.restype=restype;func.argtypes=argtypes
 count=ctypes.c_int();ctypes.set_errno(0);devices=lib.ibv_get_device_list(ctypes.byref(count))
 result['device_count']=count.value
 if not devices:raise RuntimeError('ibv_get_device_list failed: '+str(error_state()))
 selected=None
 for i in range(count.value):
  if lib.ibv_get_device_name(devices[i]).decode()=='hrn5_0':selected=devices[i];break
 if selected is None:raise RuntimeError('hrn5_0 was not returned by libibverbs')
 ctypes.set_errno(0);context=lib.ibv_open_device(selected)
 result['open_context']={'success':bool(context),**error_state()}
 result['memory_after_context']=memory_state()
 if not context:raise RuntimeError('RDMA context open failed')
 ctypes.set_errno(0);channel=lib.ibv_create_comp_channel(context)
 result['completion_channel']={'success':bool(channel),**error_state()}
 modes=[('without_channel',None)]+([('with_channel',channel)] if channel else [])
 for mode,notify in modes:
  ctypes.set_errno(0);cq=lib.ibv_create_cq(context,16,None,notify,0)
  entry={'mode':mode,'created':bool(cq),**error_state()}
  entry['memory_at_attempt']=memory_state()
  if cq:
   entry['destroy_return']=lib.ibv_destroy_cq(cq)
   if entry['destroy_return']!=0:raise RuntimeError('CQ destroy failed; preserve diagnostic state')
   cq=None
  result['attempts'].append(entry)
except Exception as e:result['error']=type(e).__name__+': '+str(e)[:600]
finally:
 signal.alarm(0)
 cleanup={}
 if lib is not None:
  if cq:cleanup['destroy_cq']=lib.ibv_destroy_cq(cq)
  if channel:cleanup['destroy_channel']=lib.ibv_destroy_comp_channel(channel)
  if context:cleanup['close_context']=lib.ibv_close_device(context)
  if devices:lib.ibv_free_device_list(devices);cleanup['free_device_list']='called'
 for fd in held:os.close(fd)
 result['cleanup']=cleanup
 result['loaded_verbs_libraries']=sorted({line.rsplit(None,1)[-1] for line in pathlib.Path('/proc/self/maps').read_text().splitlines()
                                          if any(v in line.lower() for v in ('ibverbs','hrn5','hiroce','hns','hisdk'))})[:20]
print()
print('ARCVEXA_REMOTE_RESULT '+json.dumps(result))
'''


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,help='Bridge 参数文件；固定探测两台已授权主机的 hrn5_0')
    parser.parse_args()
    job=Path('D:/cross_zone/ArcVexa/run/experiments/mc2-16p-20261211T113944Z-08f8ffa0')
    smoke.CAPTURE_DIR=job/'cq-vendor-probe-captures'
    smoke.CAPTURE_DIR.mkdir(exist_ok=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        hosts=list(pool.map(lambda h:smoke.remote(h,PROBE,timeout=35,activate=True),smoke.HOSTS))
    result={'temporary_rdma_resource_probe':True,'npu_collective_launched':False,
            'network_data_sent':False,'hosts':dict(zip(smoke.HOSTS,hosts))}
    (job/'cq-vendor-probe.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    assert len(json.dumps(result).encode())<40000
    print(json.dumps(result))


if __name__=='__main__':
    main()
