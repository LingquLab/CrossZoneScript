"""在原有 64 MiB 限额内探测 CQ 深度和数量边界，最多持有 16 个自有 CQ 并逐一回收。"""
import argparse
import concurrent.futures
import json
from pathlib import Path

import arcvexa_mc2_16p as smoke

PROBE=smoke.OCCUPANCY+r'''
import ctypes,errno,fcntl,resource,signal
def memory():return [s for s in pathlib.Path('/proc/self/status').read_text().splitlines() if s.startswith(('VmLck:','VmPin:'))]
def err():
 number=ctypes.get_errno();return {'errno':number,'error_name':errno.errorcode.get(number)}
result={'hostname':socket.gethostname(),'occupancy':occupancy(),'memlock':list(resource.getrlimit(resource.RLIMIT_MEMLOCK)),
 'limits_modified':False,'network_data_sent':False,'npu_collective_launched':False,'single_cq':[],'cq_pool':[]}
fds=[];devices=None;ctx=None;channel=None;library=None;provider=None;active=[]
def interrupted(signum,frame):raise TimeoutError('bounded CQ capacity probe timed out')
signal.signal(signal.SIGALRM,interrupted)
try:
 if not result['occupancy']['all_idle']:raise RuntimeError('Devices not confirmed idle')
 lockroot=pathlib.Path('/tmp/shmem-benchmark-npu-locks');lockroot.mkdir(exist_ok=True)
 for i in range(8):
  fd=os.open(lockroot/('npu-'+str(i)+'.lock'),os.O_RDWR|os.O_CREAT,0o600);fds.append(fd);fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
 signal.alarm(20)
 library=ctypes.CDLL('/host-lib64/libibverbs.so.1.14.50.0',mode=ctypes.RTLD_GLOBAL,use_errno=True)
 provider=ctypes.CDLL('/host-lib64/libhrn5-rdmav34.so',mode=ctypes.RTLD_GLOBAL,use_errno=True)
 signatures={
  'ibv_get_device_list':(ctypes.POINTER(ctypes.c_void_p),[ctypes.POINTER(ctypes.c_int)]),
  'ibv_get_device_name':(ctypes.c_char_p,[ctypes.c_void_p]),'ibv_open_device':(ctypes.c_void_p,[ctypes.c_void_p]),
  'ibv_create_comp_channel':(ctypes.c_void_p,[ctypes.c_void_p]),
  'ibv_create_cq':(ctypes.c_void_p,[ctypes.c_void_p,ctypes.c_int,ctypes.c_void_p,ctypes.c_void_p,ctypes.c_int]),
  'ibv_destroy_cq':(ctypes.c_int,[ctypes.c_void_p]),'ibv_destroy_comp_channel':(ctypes.c_int,[ctypes.c_void_p]),
  'ibv_close_device':(ctypes.c_int,[ctypes.c_void_p]),'ibv_free_device_list':(None,[ctypes.POINTER(ctypes.c_void_p)])}
 for name,(ret,args) in signatures.items():getattr(library,name).restype=ret;getattr(library,name).argtypes=args
 count=ctypes.c_int();devices=library.ibv_get_device_list(ctypes.byref(count));assert devices,'device list unavailable'
 selected=next((devices[i] for i in range(count.value) if library.ibv_get_device_name(devices[i])==b'hrn5_0'),None)
 assert selected,'hrn5_0 unavailable'
 ctx=library.ibv_open_device(selected);assert ctx,'context open failed'
 channel=library.ibv_create_comp_channel(ctx);assert channel,'completion channel unavailable'
 successful=[]
 for entries in (16,1024,16384,65536):
  ctypes.set_errno(0);cq=library.ibv_create_cq(ctx,entries,None,channel,0)
  row={'entries':entries,'created':bool(cq),**err(),'memory':memory()}
  if cq:
   active.append(cq);row['destroy_return']=library.ibv_destroy_cq(cq)
   if row['destroy_return']!=0:raise RuntimeError('CQ cleanup failed')
   active.pop();successful.append(entries)
  result['single_cq'].append(row)
 if successful:
  entries=max(successful);result['pool_entries']=entries
  for index in range(16):
   ctypes.set_errno(0);cq=library.ibv_create_cq(ctx,entries,None,channel,0)
   row={'index':index,'created':bool(cq),**err(),'memory':memory()}
   result['cq_pool'].append(row)
   if not cq:break
   active.append(cq)
except Exception as e:result['error']=type(e).__name__+': '+str(e)[:500]
finally:
 signal.alarm(0);cleanup={}
 if library is not None:
  cleanup['destroy_cq_returns']=[library.ibv_destroy_cq(cq) for cq in reversed(active)]
  if channel:cleanup['destroy_channel']=library.ibv_destroy_comp_channel(channel)
  if ctx:cleanup['close_context']=library.ibv_close_device(ctx)
  if devices:library.ibv_free_device_list(devices);cleanup['free_device_list']='called'
 for fd in fds:os.close(fd)
 result['cleanup']=cleanup;result['memory_after_cleanup']=memory()
print()
print('ARCVEXA_REMOTE_RESULT '+json.dumps(result))
'''


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,help='Bridge 参数文件；最多 16 个自有 CQ，不修改限额')
    parser.parse_args()
    job=Path('D:/cross_zone/ArcVexa/run/experiments/mc2-16p-20261211T113944Z-08f8ffa0')
    smoke.CAPTURE_DIR=job/'cq-capacity-captures';smoke.CAPTURE_DIR.mkdir(exist_ok=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        values=list(pool.map(lambda h:smoke.remote(h,PROBE,timeout=45,activate=True),smoke.HOSTS))
    result={'limits_modified':False,'npu_collective_launched':False,'network_data_sent':False,'hosts':dict(zip(smoke.HOSTS,values))}
    (job/'cq-capacity.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    assert len(json.dumps(result).encode())<40000
    print(json.dumps(result))


if __name__=='__main__':
    main()
