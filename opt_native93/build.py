"""Commit-pinned CPU build entry for 2609 / 807 / 2dac, with verified fresh93 SDK."""
import pathlib,json,hashlib,runpy,uuid,concurrent.futures,traceback

def main():
 assets=pathlib.Path(__file__).resolve().parent
 state=pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829');series=state/'cann93-deepep-f958288f'
 pins=json.loads((assets/'pins.json').read_text());tag=uuid.uuid4().hex[:12];name='cann93-native-opt-three-'+tag
 archive=series/name;archive.mkdir();root='/root/deepep-build-validation/'+name
 marker=series/'cann93-native-opt-three-active.json'
 with marker.open('x') as f:json.dump({'status':'CPU_BUILD_PREPARING','root':root,'archive':str(archive),'device_launch':False},f)
 manifest=json.loads((assets/'files.sha256.json').read_text())
 for name,sha in manifest.items():assert hashlib.sha256((assets/name).read_bytes()).hexdigest()==sha,name
 rows=json.loads((series/'cann93-all-source-5ce4548d/server86-source-resume-results-45ab0392.json').read_text())
 byhost={x['host']:x['result'] for x in rows};hosts=['90.90.93.83','90.90.93.86']
 assert all(byhost[h]['status']=='FRESH_CANN93_SHMEM_NATIVE_RUNTIME_CPU_PASS' and byhost[h]['CPU']['CANN']['version']=='9.3.0' for h in hosts)
 expected=byhost[hosts[0]]['CPU']['bundled_libraries'];assert len(expected)==4 and expected==byhost[hosts[1]]['CPU']['bundled_libraries']
 deployment={x['host']:x['result'] for x in json.loads((series/'monitor-deployment.json').read_text())}
 m=runpy.run_path(str(state/'productfa10-performance-driver.py'))
 def one(host):
  values={'ROOT':root,'PINS':pins,'BASE_GUARD':deployment[host]['guard'],'EXPECTED_LIBRARIES':expected,'CPU_PROBE':(assets/'cpu_probe.py').read_text()}
  code=''.join(k+'='+repr(v)+'\n' for k,v in values.items())+(assets/'build_cpu_remote.py').read_text()
  outer='import subprocess\np=subprocess.run(['+repr(deployment[host]['agent_python'])+',"-S","-c",'+repr(code)+'],capture_output=True,text=True,timeout=5700)\nassert p.returncode==0,p.stderr[-1200:]\nprint(p.stdout)\n'
  try:return {'host':host,'result':m['remote'](host,outer,5800)}
  except Exception as exc:return {'host':host,'transport_error':type(exc).__name__+': '+str(exc)[-600:],'root':root,'replay_allowed':False}
 with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(one,hosts))
 (archive/'full-build-results.json').write_text(json.dumps(results,indent=2))
 passed=len(results)==2 and all(x.get('result',{}).get('status')=='ALL_THREE_FRESH_CANN93_CPU_PASS' for x in results)
 summary={'CPU_build_all_pass':passed,'device_launch':False,'optimization_correctness_tested':False,'performance_tested':False,'root':root,'archive':str(archive),'hosts':[]}
 for row in results:
  v=row.get('result',{});summary['hosts'].append({'host':row['host'],'status':v.get('status'),'failed_phase':v.get('failed_phase'),'error':v.get('error',row.get('transport_error')),'protected_state_unchanged':v.get('protected_state_unchanged'),'candidates':[{'label':c['label'],'revision':c['revision'],'status':c['status'],'wheel_sha256':c.get('wheel_sha256'),'python':c.get('python')} for c in v.get('candidates',[])]})
 marker.write_text(json.dumps({'status':'CPU_BUILD_COMPLETE' if passed else 'CPU_BUILD_FAILED_RECOVERY_REQUIRED','root':root,'archive':str(archive),'results':str(archive/'full-build-results.json'),'device_launch':False}))
 (archive/'terminal-summary.json').write_text(json.dumps(summary,indent=2));print(json.dumps(summary))
 if not passed:raise SystemExit(1)
if __name__=='__main__':
 try:main()
 except SystemExit:raise
 except Exception as exc:
  print(json.dumps({'CPU_build_all_pass':False,'device_launch':False,'error':type(exc).__name__+': '+str(exc)[-600:],'replay_allowed':False}));raise SystemExit(1)
