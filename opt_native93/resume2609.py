"""Read-only cleanup proof and five-minute idle polling, then at most one launch."""
import pathlib,json,hashlib,runpy,uuid,time,concurrent.futures,sys,traceback,subprocess

def main():
 assets=pathlib.Path(__file__).resolve().parent
 manifest=json.loads((assets/'files.sha256.json').read_text())
 for name,sha in manifest.items():assert hashlib.sha256((assets/name).read_bytes()).hexdigest()==sha,name
 state=pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829');series=state/'cann93-deepep-f958288f'
 audit=series/('native2609-cleanup-idle-resume-'+uuid.uuid4().hex[:12]);audit.mkdir()
 claim=series/'native-opt93-2609-cleanup-idle-resume-once.json'
 with claim.open('x') as f:json.dump({'status':'READ_ONLY_CLEANUP_AUDIT','archive':str(audit),'device_launch':False},f)
 old=series/'native-opt93-2609-correctness-once.json';original=old.read_bytes();prior=json.loads(original)
 root='/root/deepep-test-validation/native-opt93-2609-correctness-b98a0237c036';assert prior['root']==root and prior['status']=='RESULT_CAPTURED'
 (audit/'old-claim.json').write_bytes(original)
 m=runpy.run_path(str(state/'productfa10-performance-driver.py'))
 agents={v['host']:v['result'] for v in json.loads((series/'monitor-deployment.json').read_text())}
 def read(host,probe):
  code='OLD_ROOT='+repr(root)+'\nPROBE_IDLE='+repr(probe)+'\n'+(assets/'cleanup_and_idle_remote.py').read_text()
  outer='import subprocess\np=subprocess.run(['+repr(agents[host]['agent_python'])+',"-S","-c",'+repr(code)+'],capture_output=True,text=True,timeout=40)\nassert p.returncode==0,p.stderr[-800:]\nprint(p.stdout)\n'
  try:return {'host':host,'evidence':m['remote'](host,outer,50)}
  except Exception as exc:return {'host':host,'error':type(exc).__name__+': '+str(exc)[-500:]}
 def pair(probe):
  with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:return list(pool.map(lambda host:read(host,probe),['90.90.93.83','90.90.93.86']))
 cleanup=pair(False);(audit/'cleanup-now.json').write_text(json.dumps(cleanup,indent=2))
 assert len(cleanup)==2 and all(v.get('evidence',{}).get('cleanup_confirmed_now') is True for v in cleanup),'Old nonce/session cleanup unconfirmed; no launch'
 assert old.read_bytes()==original,'Old claim changed'
 deadline=time.monotonic()+1800;poll=0;idle=False
 while True:
  poll+=1;began=time.monotonic();rows=pair(True)
  record={'poll':poll,'utc_epoch':time.time(),'interval_seconds':300,'hosts':rows,'device_launch':False}
  (audit/('occupancy-'+str(poll).zfill(3)+'.json')).write_text(json.dumps(record,indent=2));(audit/'latest-monitor.json').write_text(json.dumps(record))
  if not all(v.get('evidence',{}).get('cleanup_confirmed_now') is True for v in rows):raise RuntimeError('Cleanup/query became unverifiable; no launch')
  idle=all(v['evidence'].get('occupancy',{}).get('available') is True for v in rows)
  claim.write_text(json.dumps({'status':'IDLE_PRECHECK_PASSED' if idle else 'WAITING_IDLE_5MIN','archive':str(audit),'poll':poll,'latest_monitor':str(audit/'latest-monitor.json'),'occupied_pid_counts':{v['host']:v['evidence'].get('occupancy',{}).get('occupied_pid_count') for v in rows},'device_launch':False}))
  if idle or time.monotonic()>=deadline:break
  target=min(deadline,began+300)
  while time.monotonic()<target:time.sleep(min(30,target-time.monotonic()))
 if not idle:
  print(json.dumps({'status':'NOT_LAUNCHED_WAIT','device_launch':False,'cleanup_confirmed_now':True,'polls':poll,'archive':str(audit),'interval_seconds':300}));raise SystemExit(1)
 # No automatic device retry: one stable30s admission/arm and one run_attempt only.
 sys.path.insert(0,str(assets));import resume2609_run
 claim.write_text(json.dumps({'status':'STABLE_ADMISSION_ONCE','archive':str(audit),'polls':poll,'device_launch':'not yet confirmed'}))
 resume2609_run._execute()
if __name__=='__main__':
 try:main()
 except SystemExit:raise
 except Exception as exc:
  print(json.dumps({'status':'STOPPED_NO_REPLAY','error':type(exc).__name__+': '+str(exc)[-700:],'device_launch':'not inferred','replay_allowed':False}));raise SystemExit(1)
