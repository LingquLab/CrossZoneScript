import pathlib,subprocess,sys,json,concurrent.futures

def main():
 here=pathlib.Path(__file__).parent;logs=pathlib.Path('ep16-79-p3-hidden-test-scales-build');logs.mkdir(exist_ok=False)
 actions=[('Hidden_BS32','run_ep16_79_fixed_candidate_bs32.py','P3Hidden',1700),('Scales_build','run_ep16_79_next_candidate_build.py','P3Scales',2600)]
 def run(action):
  name,entry,stage,limit=action;argfile=(logs/(name+'.args.json')).resolve();argfile.write_text(json.dumps({'stage':stage,'concurrent_build_policy':'Scales independent build scheduled on CPUs252-255 nice15 during Hidden test; memory/IO contention possible'}))
  p=subprocess.run([sys.executable,str(here/entry),'--args-file',str(argfile)],capture_output=True,text=True,timeout=limit)
  (logs/(name+'.transport.log')).write_text(p.stdout+p.stderr)
  obj=json.loads(p.stdout.splitlines()[-1]) if p.stdout.strip() else {'status':'NO_SUMMARY','error':p.stderr[-400:]};(logs/(name+'.result.json')).write_text(json.dumps(obj,indent=2))
  brief={k:v for k,v in obj.items() if k in ['revision','root','run_root','status','wheel_sha256','error','first_errors']}
  if 'run' in obj:brief['run']={k:v for k,v in obj['run'].items() if k in ['status','correctness','exit','post_idle','statistics','clock_acceptance','error','first_errors']}
  return name,{'process_exit':p.returncode,**brief}
 with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:results=dict(pool.map(run,actions))
 result={'host':'90.90.93.79',**results,'build_cpu_affinity':[252,253,254,255],'build_nice':15,'device_tests_serial':True,'concurrent_build':'isolated CPU affinity; shared memory/IO contention not excluded; formal gain requires later confirmation','logs':str(logs.resolve())}
 text=json.dumps(result,separators=(',',':'));assert len(text.encode())<3900;print(text)
 assert all(x['process_exit']==0 for x in results.values()),'P3 stage stopped; inspect saved receipts before retry'
if __name__=='__main__':main()
