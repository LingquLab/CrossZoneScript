import pathlib
import shlex
import subprocess
import sys

REMOTE = '/root/ubx79-74a12b6-KT2oHFa3'
SCRIPT = r'''
import collections,decimal,hashlib,json,os,pathlib,re,signal,socket,statistics,subprocess,sys,time
root=pathlib.Path('/root/ubx79-74a12b6-KT2oHFa3')
release=root/'UBX/dispatch/dispatch-release'
sys.path.insert(0,str(release/'tests/hardware'))
from clock_results import correct
revision=json.loads((root/'source-revisions.json').read_text())['UBX']
assert revision=='74a12b68dd199f8116328608b641586f61231299'
artifacts=json.loads((root/'build-artifacts.json').read_text())
for name,digest in artifacts.items(): assert hashlib.sha256((root/'build'/name).read_bytes()).hexdigest()==digest
output=root/('test-'+time.strftime('%Y%m%dT%H%M%S'))
output.mkdir()
(root/'test-latest.json').write_text(json.dumps({'output':str(output),'revision':revision}))
env_result=subprocess.run(['bash','-c','source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null && env -0'],capture_output=True,timeout=20)
assert env_result.returncode==0
env=dict(item.split('=',1) for item in env_result.stdout.decode().split('\0') if '=' in item)
env={k:v for k,v in env.items() if not k.startswith('TILEXR_') and k not in ('ASCEND_VISIBLE_DEVICES','ASCEND_RT_VISIBLE_DEVICES')}
hccp=pathlib.Path('/root/selfgz182118911890/run_package/hcomm/x86_64-linux/lib64')
assert (hccp/'libra.so').is_file(),'Selected HCCP library missing'
env['LD_LIBRARY_PATH']=':'.join([str(root/'urma-install/lib'),str(root/'urma-install/lib64'),str(hccp),env.get('LD_LIBRARY_PATH','')])
# 只在测试子进程选择兼容的 HCCP；加载符号预检不执行任何 NPU 通信调用。
probe="import ctypes,json,pathlib; lib=ctypes.CDLL('libra.so'); assert hasattr(lib,'RaCtxQpUnbind') or hasattr(lib,'ra_ctx_qp_unbind'); assert hasattr(lib,'RaCtxQpBind') or hasattr(lib,'ra_ctx_qp_bind'); print(json.dumps(sorted({s.split()[-1] for s in pathlib.Path('/proc/self/maps').read_text().splitlines() if 'libra.so' in s})))"
p=subprocess.run([sys.executable,'-c',probe],env=env,capture_output=True,text=True,timeout=20)
assert p.returncode==0,'HCCP symbol preflight failed: '+p.stderr[-800:]
loaded=json.loads(p.stdout)
assert len(loaded)==1 and pathlib.Path(loaded[0]).resolve()==(hccp/'libra.so').resolve(),'Unexpected active HCCP library'
linkage=subprocess.run(['ldd',str(hccp/'libra.so')],env=env,capture_output=True,text=True,timeout=20)
assert linkage.returncode==0 and 'not found' not in linkage.stdout,'HCCP dependency unresolved: '+linkage.stdout[-900:]
runtime={'hccp_runtime':str(hccp/'libra.so'),'sha256':hashlib.sha256((hccp/'libra.so').read_bytes()).hexdigest(),'symbols_checked':['RaCtxQpBind','RaCtxQpUnbind'],'selection':'process-local LD_LIBRARY_PATH'}
(output/'runtime-selection.json').write_text(json.dumps(runtime,indent=2))
print(json.dumps(runtime),flush=True)
# 复用已去重的权威 EID 清单；只复制配置，不改变 EID、端口及其索引。
fresh_manifest=json.loads((root/'fresh-rootinfo-latest.json').read_text())
assert fresh_manifest['hardware_verified'],'Fresh RootInfo has not been hardware-verified'
rootinfo_source=pathlib.Path(fresh_manifest['rootinfo'])
rootinfo_document=json.loads(rootinfo_source.read_text())
eid_counts=[]
for rank in rootinfo_document['rank_list']:
 entries=[]
 def addresses(value):
  if isinstance(value,dict):
   if 'addr' in value: entries.append(value)
   for child in value.values(): addresses(child)
  elif isinstance(value,list):
   for child in value: addresses(child)
 addresses(rank)
 ports=[port for entry in entries for port in entry['ports']]
 assert all(ports) and len(ports)==len(set(ports)),'RootInfo duplicate or empty port'
 assert any(len(entry['ports'])==4 for entry in entries),'Four-port EID missing'
 assert all(len(entry['addr'])==32 for entry in entries),'Invalid EID'
 eid_counts.append(len(entries))
assert len(set(eid_counts))==1 and len(eid_counts)==16,'Inconsistent RootInfo devices or EIDs'
rootinfo_checked=output/'rootinfo.json'
rootinfo_checked.write_bytes(rootinfo_source.read_bytes())
print(json.dumps({'validated_rootinfo':str(rootinfo_checked),'source':str(rootinfo_source),'devices':len(eid_counts),'eids_per_device':eid_counts[0],'sha256':hashlib.sha256(rootinfo_checked.read_bytes()).hexdigest()}),flush=True)
configurations=[('same_zone_across_4p',[0,4,8,12],'port_count:4',str(rootinfo_checked),24800)]
def stats(values):
 return {'min':min(values),'mean':statistics.mean(values),'median':statistics.median(values),'max':max(values)}
def analyze(base,path,devices,tokens):
 directory=base/path/('tokens'+str(tokens))
 summary=json.loads((directory/'summary.json').read_text())
 assert summary['passed'] and summary['warmup']==10 and summary['measured']==50 and summary['token_bytes']==4096
 assert summary['forwarders_per_rank']==8 and summary['backend']=='urma'
 rows=[]; models=[]; rank_results=[]
 bytes_per_rank=tokens*4096*3
 for rank,device in enumerate(devices):
  samples=[json.loads(line) for line in (directory/('rank'+str(rank)+'.timings.jsonl')).read_text().splitlines()]
  assert len(samples)==60 and [v['round'] for v in samples]==list(range(60))
  model=json.loads((directory/('rank'+str(rank)+'.timings.jsonl.clock.json')).read_text())
  assert model['rank']==rank and model['state']==2 and model['frequency']==1000000000
  log=(directory/('rank'+str(rank)+'.log')).read_text(errors='replace')
  assert 'payload mismatch' not in log
  rows.append(samples); models.append(model)
  durations=[(s['drain_end']-s['issue_begin'])/1000 for s in samples[10:]]
  bandwidths=[bytes_per_rank/(v*1000) for v in durations]
  rank_results.append({'device':device,'duration_us':stats(durations),'send_GBps':stats(bandwidths),'wqe_to_doorbell':summary['per_rank'][str(device)]['wqe_to_doorbell'],'doorbell_to_cqe':summary['per_rank'][str(device)]['doorbell_to_cqe']})
 windows=[]; skews=[]
 with decimal.localcontext() as context:
  context.prec=40
  for round_id in range(10,60):
   assert len({samples[round_id]['clock_target'] for samples in rows})==1
   starts=[correct(model,decimal.Decimal(samples[round_id]['issue_begin'])) for model,samples in zip(models,rows)]
   ends=[correct(model,decimal.Decimal(samples[round_id]['drain_end'])) for model,samples in zip(models,rows)]
   windows.append(float(max(ends)-min(starts))/1000)
   skews.append(float(max(starts)-min(starts))/1000)
 total_bytes=bytes_per_rank*4
 system_bandwidth=[total_bytes/(window*1000) for window in windows]
 result={'path':path,'tokens_per_peer':tokens,'token_bytes':4096,'warmup':10,'measured':50,'devices':devices,'bytes_per_rank':bytes_per_rank,'total_send_bytes':total_bytes,'system_duration_us':stats(windows),'system_send_GBps':stats(system_bandwidth),'start_skew_us':stats(skews),'per_rank':rank_results,'payload_verified':True,'worker_exit_checked':True,'directory':str(directory),'timing_window':'calibrated earliest issue_begin through latest drain_end; payload TX counted once','revision':revision}
 (directory/'common-window-summary.json').write_text(json.dumps(result,indent=2))
 return result
# 仅补测未通过的跨 4P；此前组内三档的完整校验结果按原样保留。
previous=root/'test-20261222T153559/verified-results.json'
results=json.loads(previous.read_text())
assert len(results)==3 and {v['tokens_per_peer'] for v in results}=={8,16,32}
assert all(v['path']=='within_4p' and v['revision']==revision and v['payload_verified'] and v['worker_exit_checked'] and v['warmup']==10 and v['measured']==50 for v in results)
for result in results:
 result['retained_from_previous_verified_run']=True
 result['rootinfo_backup']=str(pathlib.Path(fresh_manifest['backup'])/'previous-test-rootinfo.json')
print(json.dumps({'retained_verified_cases':[{'path':v['path'],'tokens':v['tokens_per_peer'],'directory':v['directory']} for v in results]}),flush=True)
cross_previous=root/'test-20261222T155003/same_zone_across_4p'
for tokens in (8,16):
 result=analyze(cross_previous,'same_zone_across_4p',[0,4,8,12],tokens)
 result['retained_from_previous_verified_run']=True
 results.append(result)
 print(json.dumps(result),flush=True)
for path,devices,route,rootinfo,port in configurations:
 occupants={}
 for device in devices:
  p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=15)
  assert p.returncode==0,'NPU query failed: '+str(device)+' '+p.stdout[-300:]+p.stderr[-300:]
  pids=[int(v) for v in re.findall(r'Process id\s*:\s*(\d+)',p.stdout)]
  assert pids or 'No process in device' in p.stdout,'Unrecognized NPU response: '+p.stdout[-400:]
  for pid in pids:
   try: occupants[pid]={'exe':os.readlink('/proc/'+str(pid)+'/exe'),'start':pathlib.Path('/proc/'+str(pid)+'/stat').read_text().split()[21]}
   except FileNotFoundError: pass
 for pid,identity in occupants.items():
  try:
   assert pathlib.Path('/proc/'+str(pid)+'/stat').read_text().split()[21]==identity['start'],'PID reused'
   os.kill(pid,signal.SIGTERM)
  except FileNotFoundError: pass
 if occupants: time.sleep(3)
 for pid,identity in occupants.items():
  try:
   if pathlib.Path('/proc/'+str(pid)+'/stat').read_text().split()[21]==identity['start']: os.kill(pid,signal.SIGKILL)
  except FileNotFoundError: pass
 if occupants: time.sleep(2)
 print(json.dumps({'path':path,'terminated_occupants':{pid:v['exe'] for pid,v in occupants.items()}}),flush=True)
 for device in devices:
  p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=15)
  assert p.returncode==0 and 'No process in device' in p.stdout,'Device still occupied or unrecognized: '+str(device)+' '+p.stdout[-400:]
 obj=json.loads(pathlib.Path(rootinfo).read_text())
 assert pathlib.Path(obj['topo_file_path']).is_file(),'RootInfo topology missing'
 assert {int(v['device_id']) for v in obj['rank_list']}>=set(devices),'RootInfo missing device'
 for candidate in range(port,port+500):
  with socket.socket() as probe:
   try: probe.bind(('127.0.0.1',candidate))
   except OSError: raise RuntimeError('Selected test port occupied: '+str(candidate))
 case_env=env.copy(); case_env['TILEXR_UDMA_ROOTINFO_PATH']=rootinfo; case_env['UBX_EP16_URMA_QP_ROUTE']=route
 base=output/path
 command=[sys.executable,str(release/'tests/hardware/run_ep16_first_hop.py'),'--build',str(root/'build'),'--output',str(base),'--exchange','--forwarders','8','--urma','--clock-install',str(root/'clock-install'),'--path',path,'--tokens','32','--token-bytes','4096','--warmup','10','--measured','50','--port',str(port)]
 record={'path':path,'route':route,'rootinfo':rootinfo,'controller_log':str(output/(path+'.log')),'state':'RUNNING','output':str(output)}
 (output/(path+'-receipt.json')).write_text(json.dumps(record,indent=2))
 with (output/(path+'.log')).open('wb') as log:
  process=subprocess.Popen(command,env=case_env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
  try: code=process.wait(timeout=600)
  except subprocess.TimeoutExpired:
   os.killpg(process.pid,signal.SIGTERM)
   try: process.wait(timeout=10)
   except subprocess.TimeoutExpired: os.killpg(process.pid,signal.SIGKILL); process.wait()
   code=124
 record.update(state='EXITED',exit_code=code); (output/(path+'-receipt.json')).write_text(json.dumps(record,indent=2))
 print(json.dumps(record),flush=True)
 if code:
  print('CONTROLLER_ERROR='+ '\n'.join((output/(path+'.log')).read_text(errors='replace').splitlines()[-8:])[-2000:],flush=True)
  for log in sorted((base/path/'tokens32').glob('rank*.log')):
   print(json.dumps({'rank_log':str(log),'tail':'\n'.join(log.read_text(errors='replace').splitlines()[-4:])[-800:]}),flush=True)
  raise SystemExit(code)
 for tokens in (32,):
  result=analyze(base,path,devices,tokens)
  results.append(result)
  print(json.dumps(result),flush=True)
 (output/'verified-results.json').write_text(json.dumps(results,indent=2))
assert len(results)==6
print(json.dumps({'all_six_cases_passed':True,'result_directory':str(output),'revision':revision}),flush=True)
'''


def main():
    stage = pathlib.Path(r'C:\Users\c00987234\AppData\Local\Temp\ubx79-74a12b6-nco1vi48')
    script = stage / 'remote-test.py'
    script.write_text(SCRIPT, encoding='utf-8')
    upload = subprocess.run(['scp', '-q', '-o', 'BatchMode=yes', script.name,
                             'root@90.90.93.79:' + REMOTE + '/test.py'],
                            cwd=stage, capture_output=True, text=True, timeout=30)
    assert upload.returncode == 0, upload.stderr[-1000:]
    with (stage / 'test-output.log').open('wb') as log:
        process = subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
                                  'root@90.90.93.79', 'python3 -u ' + shlex.quote(REMOTE + '/test.py')],
                                 stdout=log, stderr=subprocess.STDOUT, timeout=1250)
    text = (stage / 'test-output.log').read_text(encoding='utf-8', errors='replace')
    assert len(text.encode('utf-8')) < 24000, 'Return bounded recovery summary from saved test output'
    print(text)
    if process.returncode:
        sys.stderr.write('Saved test failure excerpt: ' + text[-2500:])
    raise SystemExit(process.returncode)


if __name__ == '__main__':
    main()
