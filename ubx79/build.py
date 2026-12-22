import pathlib
import shlex
import subprocess

REMOTE = '/root/ubx79-74a12b6-KT2oHFa3'
SCRIPT = r'''
import glob,json,os,pathlib,re,signal,subprocess,time
root=pathlib.Path('/root/ubx79-74a12b6-KT2oHFa3')
assert json.loads((root/'source-revisions.json').read_text())['UBX']=='74a12b68dd199f8116328608b641586f61231299'
devices=[0,1,2,3,4,8,12]
found={}
def occupancy():
 result={}
 for device in devices:
  p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=15)
  assert p.returncode==0,'NPU query failed'
  pids=[int(v) for v in re.findall(r'Process id\s*:\s*(\d+)',p.stdout)]
  assert pids or 'No process in device' in p.stdout,'Unrecognized NPU response'
  result[device]=pids
 return result
for device,pids in occupancy().items():
 for pid in pids:
  try: found[pid]={'exe':os.readlink('/proc/'+str(pid)+'/exe'),'start':pathlib.Path('/proc/'+str(pid)+'/stat').read_text().split()[21]}
  except FileNotFoundError: pass
for pid,identity in found.items():
 try:
  assert pathlib.Path('/proc/'+str(pid)+'/stat').read_text().split()[21]==identity['start'],'PID reused'
  assert pid!=os.getpid()
  os.kill(pid,signal.SIGTERM)
 except FileNotFoundError: pass
time.sleep(3)
for pid,identity in found.items():
 try:
  if pathlib.Path('/proc/'+str(pid)+'/stat').read_text().split()[21]==identity['start']: os.kill(pid,signal.SIGKILL)
 except FileNotFoundError: pass
time.sleep(2)
after=occupancy()
print(json.dumps({'terminated':{p:v['exe'] for p,v in found.items()},'occupancy_after':after}),flush=True)
assert not any(after.values()),'Target NPUs still occupied'
for name in ['/root/ubx-ep16-urma-79-topology/hccl_rootinfo.json','/root/ubx-ep16-urma-79-topology/same_zone_across_4p-rootinfo.json','/root/urma-rootinfo79-vda9LT/rootinfo.json']:
 path=pathlib.Path(name)
 if not path.is_file(): continue
 try:
  obj=json.loads(path.read_text()); entries=[]; topology=[]
  def walk(v):
   if isinstance(v,dict):
    if 'device_id' in v: entries.append({'device_id':v.get('device_id'),'local_id':v.get('local_id')})
    for k,child in v.items():
     if 'topo' in k.lower() and isinstance(child,(str,int)): topology.append({k:child})
     walk(child)
   elif isinstance(v,list):
    for child in v: walk(child)
  walk(obj)
  print(json.dumps({'rootinfo':name,'keys':list(obj)[:12],'devices':entries[:16],'topology':topology}),flush=True)
 except Exception as error: print(json.dumps({'rootinfo':name,'error':str(error)[:150]}),flush=True)
env_result=subprocess.run(['bash','-c','source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null && env -0'],capture_output=True,timeout=20)
assert env_result.returncode==0,'CANN environment failed'
env=dict(item.split('=',1) for item in env_result.stdout.decode().split('\0') if '=' in item)
print(json.dumps({'cann_home':env.get('ASCEND_HOME_PATH'),'arch':os.uname().machine}),flush=True)
status=json.loads((root/'build-status.json').read_text()) if (root/'build-status.json').is_file() else {}
def run(stage,command,timeout=360,cwd=None):
 if status.get(stage)==0:
  print(json.dumps({'stage':stage,'previously_completed':True}),flush=True)
  return
 log=root/(stage+'.log')
 status[stage]='RUNNING'; (root/'build-status.json').write_text(json.dumps(status))
 with log.open('wb') as output:
  p=subprocess.Popen(command,cwd=cwd,env=env,stdout=output,stderr=subprocess.STDOUT,start_new_session=True)
  try: code=p.wait(timeout=timeout)
  except subprocess.TimeoutExpired:
   os.killpg(p.pid,signal.SIGTERM)
   try: p.wait(timeout=5)
   except subprocess.TimeoutExpired: os.killpg(p.pid,signal.SIGKILL); p.wait()
   code=124
 status[stage]=code; (root/'build-status.json').write_text(json.dumps(status))
 print(json.dumps({'stage':stage,'exit_code':code,'log':str(log)}),flush=True)
 if code:
  print('BUILD_ERROR_TAIL='+log.read_text(errors='replace')[-2400:],flush=True)
  raise SystemExit(code)
common=['-DCMAKE_BUILD_TYPE=Release','-DBUILD_TESTING=OFF','-DTILEXR_BUILD_TESTS=OFF','-DTILEXR_BUILD_UNITEST=OFF','-DTILEXR_BUILD_EP=OFF','-DTILEXR_BUILD_RDMA=ON']
patch=root/'UBX/dispatch/dispatch-release/tests/hardware/urma-local-switched.patch'
transport=root/'TileXR-urma/src/comm/udma/tilexr_udma_transport.cpp'
# Git for Windows archive 使用了工作树换行转换；还原 LF 后验证固定提交正文再应用补丁。
import hashlib
if status.get('urma-patch')!=0:
 for path in (patch,transport): path.write_bytes(path.read_bytes().replace(b'\r\n',b'\n'))
 expected='89403e7d94d692204e99ee2ccda5606b0ff0455caadf8cd02a61e8507201e8e5'
 assert hashlib.sha256(transport.read_bytes()).hexdigest()==expected,'Unexpected URMA source before patch'
run('urma-patch',['patch','-p1','--forward','-i',str(patch)],30,root/'TileXR-urma')
for name in ('urma','clock'):
 install=root/(name+'-install')
 options=['-DTILEXR_BUILD_DIAGNOSTICS=ON','-DTILEXR_DIAGNOSTICS_SOC_TYPE=Ascend950PR'] if name=='clock' else ['-DTILEXR_BUILD_DIAGNOSTICS=OFF']
 run(name+'-configure',['cmake','-S',str(root/('TileXR-'+name)),'-B',str(root/(name+'-build'))]+common+options+['-DCMAKE_INSTALL_PREFIX='+str(install)],120)
 run(name+'-compile',['cmake','--build',str(root/(name+'-build')),'-j4'],360)
 run(name+'-install',['cmake','--install',str(root/(name+'-build'))],60)
release=root/'UBX/dispatch/dispatch-release'; build=root/'build'
run('ubx-configure',['cmake','-S',str(release),'-B',str(build),'-DCMAKE_BUILD_TYPE=Release','-DBUILD_TESTING=OFF','-DUBX_EP_SIZE=16','-DUBX_BUILD_HARDWARE_TESTS=ON','-DUBX_BUILD_EP16_FIRST_HOP=ON','-DUBX_BUILD_CLOCK_CALIBRATOR=ON','-DTILEXR_INSTALL='+str(root/'urma-install'),'-DTILEXR_URMA_INSTALL='+str(root/'urma-install'),'-DUBX_CLOCK_TILEXR_SOURCE='+str(root/'TileXR-clock'),'-DUBX_CLOCK_TILEXR_INSTALL='+str(root/'clock-install')],120)
run('ubx-compile',['cmake','--build',str(build),'--target','ubx_ep16_first_hop','ubx_clock_calibrate','ubx_clock_wait_kernel','-j4'],360)
import hashlib
artifacts={}
for name in ('ubx_ep16_first_hop','ubx_ep16_first_hop.o','ubx_clock_calibrate','ubx_clock_wait.o'):
 path=build/name
 assert path.is_file(),name
 artifacts[name]=hashlib.sha256(path.read_bytes()).hexdigest()
(root/'build-artifacts.json').write_text(json.dumps(artifacts,indent=2))
print(json.dumps({'build_complete':True,'workspace':str(root),'artifact_sha256':artifacts}),flush=True)
'''


def main():
    stage = pathlib.Path(r'C:\Users\c00987234\AppData\Local\Temp\ubx79-74a12b6-nco1vi48')
    script = stage / 'remote-build.py'
    script.write_text(SCRIPT, encoding='utf-8')
    upload = subprocess.run(['scp', '-q', '-o', 'BatchMode=yes', script.name,
                             'root@90.90.93.79:' + REMOTE + '/build.py'],
                            cwd=stage, capture_output=True, text=True, timeout=30)
    assert upload.returncode == 0, upload.stderr[-1000:]
    with (stage / 'build-output.log').open('wb') as log:
        process = subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
                                  'root@90.90.93.79', 'python3 -u ' + shlex.quote(REMOTE + '/build.py')],
                                 stdout=log, stderr=subprocess.STDOUT, timeout=1200)
    text = (stage / 'build-output.log').read_text(encoding='utf-8', errors='replace')
    print(text[-18000:])
    raise SystemExit(process.returncode)


if __name__ == '__main__':
    main()
