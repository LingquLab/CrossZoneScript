import pathlib,json,subprocess,os,shlex,hashlib,socket,time,datetime,traceback,re,runpy
REV='b0406146962cdc8c4cf4dea23f2d35d471a40b20';NATIVE='896f815cf26f2ae9fca6b73208c93ee27e38c902';WHEEL='c40c77ed6d6af9313a52b37e01e243f1bd4a8ab0ca2812e8a8cb636bf11d44e0'
P=pathlib.Path('/root/deepep-build-validation/lueelu-roce-896f815cf26f-host79-v1');R=P
T=pathlib.Path('/root/tilexr-build-validation/ep16-deepep-input-b0406146962c-host79-v1');b=json.loads((T/'build-result.json').read_text());assert b['revision']==REV and b['status']=='BUILT_NO_DEVICE'
native=json.loads((P/'build-result.json').read_text());assert native['status']=='WHEEL_BUILT_INSTALLED_CPU_VERIFIED' and native['revision']==NATIVE and native['wheel_sha256']==WHEEL and hashlib.sha256(pathlib.Path(native['wheel']).read_bytes()).hexdigest()==WHEEL
state=R/'capture-state.json';assert not state.exists(),'Read capture receipt before replay';D=R/'same-input-capture';D.mkdir(exist_ok=False);dataset=R/'same-input-logical-inputs';s={'status':'PREPARING','operator_revision':REV,'native_revision':NATIVE,'native_wheel_sha256':WHEEL,'root':str(R),'performance_measured':False,'phase':'preflight','process_started':False}
def save():state.write_text(json.dumps(s,indent=2))
def idle(name):
 p=subprocess.run(['/usr/bin/python3',str(P/'check_npu_status.py'),str(P/'env_list.json'),'--wait-timeout','120','--interval','5'],capture_output=True,text=True,timeout=135);(D/(name+'.json')).write_text(p.stdout);assert p.returncode==0 and json.loads(p.stdout)['safe_to_use'],'Occupancy unknown or busy: '+name
save()
try:
 assert subprocess.check_output(['git','-C',str(P/'source'),'rev-parse','HEAD'],text=True).strip()==NATIVE
 assert not subprocess.check_output(['git','-C',str(P/'source'),'diff','HEAD','--name-only'],text=True),'Reference ST tracked source dirty'
 source=pathlib.Path(b['operator_source']);capture=source/'tests/hardware/capture_deepep_inputs.py'
 for name,digest in {'capture_deepep_inputs.py': '73651a9f844863b6a7c71f81d6ec1915478c06dc16cefdb76512951b44cace65', 'logical_inputs.py': '766807acb00599b7c71f3acb53354b54f9aff9742a4c698ffab62e20272a4d51'}.items():assert hashlib.sha256((source/'tests/hardware'/name).read_bytes()).hexdigest()==digest,'Fixed capture helper changed: '+name
 s.update(test_revision=REV,reference_script_revision=NATIVE,capture_helper_sha256={'capture_deepep_inputs.py': '73651a9f844863b6a7c71f81d6ec1915478c06dc16cefdb76512951b44cace65', 'logical_inputs.py': '766807acb00599b7c71f3acb53354b54f9aff9742a4c698ffab62e20272a4d51'});save()
 raw=subprocess.check_output(['bash','--noprofile','--norc','-c','source '+shlex.quote(str(P/'environment-installed.sh'))+' >/dev/null\nenv -0']);env=dict(x.split('=',1) for x in raw.decode().split('\0') if '=' in x)
 for k in ['RANK','WORLD_SIZE','LOCAL_RANK','LOCAL_WORLD_SIZE','DEEPEP_LL_INIT_TRACE','ASCEND_RT_VISIBLE_DEVICES','ASCEND_VISIBLE_DEVICES','NPU_VISIBLE_DEVICES','ASCEND_DEVICE_ID','DEEPEP_UBX_RDMA_GID_INDEX']:env.pop(k,None)
 cache=D/'jit-cache';cache.mkdir();env.update(EP_JIT_CACHE_DIR=str(cache),PYTHONPATH=str(D),OMP_NUM_THREADS='1',MKL_NUM_THREADS='1',ASCEND_PROF_SK_ON='0',ASCEND_LAUNCH_BLOCKING='0',debug_op_exec_trace='0',PYTHONFAULTHANDLER='1',PYTHONUNBUFFERED='1')
 assert 'cann-9.2.T101' not in env.get('LD_LIBRARY_PATH','')
 affinity=sorted(os.sched_getaffinity(0));assert len(affinity)>=24;os.sched_setaffinity(0,affinity[:-4]);s['cpu_affinity']=affinity[:-4];save()
 idle('pre-idle')
 sockets=[]
 for _ in range(2):
  sock=socket.socket();sock.bind(('0.0.0.0',0));sockets.append(sock)
 master,shmem=[x.getsockname()[1] for x in sockets]
 for sock in sockets:sock.close()
 name='deepep-native-input-oracle-'+str(time.time_ns());output=D/'outputs';out=output/name
 args=[native['python'],str(capture),'--reference-script',str(P/'source/tests/elastic/test_ep_low_latency.py'),'--dataset',str(dataset),'--backend','rdma','--group-backend','tcpstore','--num-processes','16','--num-nodes','1','--node-rank','0','--master-addr','90.90.93.79','--master-port',str(master),'--shmem-ip-port','tcp://90.90.93.79:'+str(shmem),'--num-tokens','32','--num-max-tokens-per-rank','256','--hidden','3584','--num-topk','8','--num-experts','384','--dtype','fp8','--fp8-scale-dtype','int32','--route','normal','--seed','0','--do-cpu-sync','0','--dispatch-only','--skip-perf-test','--correctness-repeats','1','--output-dir',str(output),'--run-name',name]
 (D/'command.json').write_text(json.dumps({'argv':args,'operator_revision':REV,'reference_native_revision':NATIVE,'reference_wheel_sha256':WHEEL},indent=2));s.update(status='RUNNING',phase='native_capture_and_correctness',process_started=True,output=str(out),started_UTC=datetime.datetime.now(datetime.timezone.utc).isoformat());save();start=time.monotonic()
 with (D/'process.stdout').open('wb') as stdout,(D/'process.stderr').open('wb') as stderr:
  p=subprocess.run(['bash','--noprofile','--norc','-c','ulimit -Sn 65536\nexec '+shlex.join(['timeout','--signal=TERM','--kill-after=30s','1200s',*args])],cwd=D,env=env,stdout=stdout,stderr=stderr,timeout=1240)
 s.update(exit=p.returncode,wall_seconds=time.monotonic()-start);save();idle('post-idle');s['post_idle']=True;save();assert p.returncode==0,'Native correctness capture failed; do not start graph perf'
 report=json.loads((out/'summary.json').read_text());assert report['status']=='completed' and report['world_size']==16 and report['results'][0]['correctness']=='passed' and report['results'][0].get('dispatch') is None
 logical=runpy.run_path(str(source/'tests/hardware/logical_inputs.py'))['verify'](dataset)
 assert logical['logical_sha256']=='53c4d760eeed2dcb56bbc94748707b0907dd353539cf262bc428dabc82460de9','Actual native bytes differ from fixed logical fixture'
 assert all(x['native_calls']==1 and x['installed_package']==native['package_selected_by_test'] for x in logical['ranks'])
 s.update(status='CAPTURE_PASS_DEEPEP_CORRECT',phase='complete',logical_sha256=logical['logical_sha256'],dataset=str(dataset),manifest=str(dataset/'manifest.json'),native_calls=16,ranks=16);save()
 brief={k:v for k,v in s.items() if k!='cpu_affinity'};brief.update(files=logical['files'],logs=str(D),limitation='Preflight native-byte proof only: one checked native call per rank, original verify retained; separate unchanged-source/parameters graph perf remains gated on exact hash; no D2H injected into perf')
except Exception as e:
 s.update(status='STOPPED',error=type(e).__name__+': '+str(e)[:350]);(D/'error.txt').write_text(traceback.format_exc());log=(D/'process.stderr').read_text(errors='replace') if (D/'process.stderr').exists() else '';s['first_errors']=[x[:280] for x in log.splitlines() if re.search(r'Error:|AssertionError|RuntimeError',x)][:4];save();brief=s
t=json.dumps(brief,separators=(',',':'));assert len(t.encode())<3900;print(t)
if s['status']!='CAPTURE_PASS_DEEPEP_CORRECT':raise SystemExit(1)
