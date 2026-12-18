"""查询 pod3 八台主机的 NPU 占用和既有主机锁；不初始化设备或启动测试。"""
import json
from pathlib import Path
import shlex
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / 'pod2_32')]
import tilexr1216_ep16 as driver
from preload_build import OPTS

OUTPUT = Path('D:/1-code/261209_mega/profiling/1218_pod3_occupancy')

NODE = '''import datetime,fcntl,json,os,re,subprocess as sp
devices={'idle':[],'busy':[],'unknown':[]}
for device in range(8):
 state='unknown'
 try:
  result=sp.run(['timeout','7s','npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=9)
  if result.returncode==0:
   if re.search(r'Process id\\s*:\\s*\\d+',result.stdout,re.I):state='busy'
   elif 'No process in device.' in result.stdout:state='idle'
 except (OSError,sp.TimeoutExpired):pass
 devices[state].append(device)
descriptor=None
try:
 descriptor=os.open('/tmp/megamoe-eight-npu.lock',os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
 try:fcntl.flock(descriptor,fcntl.LOCK_EX|fcntl.LOCK_NB);lock='available'
 except BlockingIOError:lock='held'
except FileNotFoundError:lock='absent'
except OSError:lock='unknown'
finally:
 if descriptor is not None:os.close(descriptor)
print(json.dumps(dict(node=node,host='7.248.102.'+str(node),checked_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
 idle=len(devices['idle']),busy=len(devices['busy']),unknown=len(devices['unknown']),devices=devices,host_lock=lock,
 all_devices_idle=len(devices['idle'])==8,available_now=len(devices['idle'])==8 and lock in ('available','absent'))),flush=True)
'''

PROGRAM = '''import concurrent.futures as cf,datetime,json,shlex,subprocess as sp
def one(node):
 try:
  source='node='+str(node)+'\\n'+node_source
  result=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),'python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())')],
   input=source,capture_output=True,text=True,timeout=100)
  rows=[json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
  if result.returncode==0 and len(rows)==1:return rows[0]
  error='SSH_OR_QUERY_FAILED'
 except (OSError,sp.TimeoutExpired):error='QUERY_TIMEOUT_OR_TRANSPORT_ERROR'
 return dict(node=node,host='7.248.102.'+str(node),idle=0,busy=0,unknown=8,host_lock='unknown',
  all_devices_idle=False,available_now=False,error_code=error)
with cf.ThreadPoolExecutor(max_workers=8) as pool:nodes=list(pool.map(one,range(57,65)))
print(json.dumps(dict(stage='POD3_CURRENT_OCCUPANCY',checked_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
 nodes=nodes,fully_idle_nodes=[row['node'] for row in nodes if row['all_devices_idle']],
 available_nodes=[row['node'] for row in nodes if row['available_now']],
 new_npu_tests=0,controllers_started=0,processes_stopped=0,lock_files_created=0)),flush=True)
'''


def main():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    driver.OUTPUT = OUTPUT
    source = 'opts=' + repr(OPTS) + '\nnode_source=' + repr(NODE) + '\n' + PROGRAM
    code, rows = driver.relay('python3 -c ' + shlex.quote('import sys;exec(sys.stdin.read())'),
                               source=source, timeout=140, label='pod3-current-occupancy')
    assert code == 0 and len(rows) == 1 and len(rows[0]['nodes']) == 8
    assert all(row['idle'] + row['busy'] + row['unknown'] == 8 for row in rows[0]['nodes'])
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
