import pathlib,json,subprocess,os,shlex,tarfile,io,hashlib,base64,traceback
REV=RESOURCE_MANIFEST['operator_revision'];R=pathlib.Path('/root/tilexr-build-validation/ep16-deepep-input-'+REV[:12]+'-host79-v1');assert not R.exists(),'Read saved build receipt before retry';R.mkdir(parents=True)
CANN=pathlib.Path('/home/c00950756/CANN-9.3.0-B070/cann-9.3.0');runtime=R/'runtime-source';operator=R/'operator-source';runtime.mkdir();operator.mkdir();install=R/'runtime-install';build=R/'operator-build';source=operator/'dispatch/dispatch-release'
s={'status':'PREPARING','root':str(R),'revision':REV,'reference_revision':'42b69e3020c0c44031280b47a6faaf44417b6a3b','runtime_revision':RESOURCE_MANIFEST['runtime_revision'],'dependency_pins':{k:v for k,v in RESOURCE_MANIFEST.items() if k.endswith('_revision')},'cann_root':str(CANN),'device_launch':False,'diagnostic_only':True,'payload_modes':['normal','pre-ready'],'runner':'tests/hardware/run_dispatch_ep16.py','phase':'extract','operator_source':str(source),'runtime_install':str(install)}
def save():(R/'build-result.json').write_text(json.dumps(s,indent=2))
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def run(phase,argv,timeout=600):
 s['phase']=phase;save()
 with (R/(phase+'.log')).open('wb') as f:p=subprocess.run(list(map(str,argv)),cwd=R,env=env,stdout=f,stderr=subprocess.STDOUT,timeout=timeout)
 assert p.returncode==0,phase+' exit '+str(p.returncode)
 return (R/(phase+'.log')).read_text(errors='replace')
clean={k:v for k,v in os.environ.items() if not k.startswith(('ASCEND_','HCCL_','GE_','TILEXR_')) and k not in ['LD_LIBRARY_PATH','LD_PRELOAD','PYTHONPATH','PYTHONHOME']}
raw=subprocess.check_output(['bash','--noprofile','--norc','-c','source '+shlex.quote(str(CANN/'set_env.sh'))+' >/dev/null\nenv -0'],env=clean);env=dict(x.split('=',1) for x in raw.decode().split('\0') if '=' in x);env.update(OMP_NUM_THREADS='1',MKL_NUM_THREADS='1',ASCEND_PROF_SK_ON='0',ASCEND_LAUNCH_BLOCKING='0',debug_op_exec_trace='0')
aff=sorted(os.sched_getaffinity(0));os.sched_setaffinity(0,aff[-4:]);os.nice(15);s['build_cpu_affinity']=aff[-4:];s['nice']=15;save()
try:
 for name,item in RESOURCE_MANIFEST['resources'].items():
  data=base64.b64decode(RESOURCE_BYTES[name]);assert len(data)==item['bytes'] and hashlib.sha256(data).hexdigest()==item['sha256']
  target=runtime if name.startswith('tilexr-runtime') else operator
  with tarfile.open(fileobj=io.BytesIO(data),mode='r:gz') as archive:
   for member in archive:
    assert not pathlib.PurePosixPath(member.name).is_absolute() and '..' not in pathlib.PurePosixPath(member.name).parts and not member.issym() and not member.islnk()
   archive.extractall(target)
 s['resource_manifest']=RESOURCE_MANIFEST;s['cann_version']=(CANN/'compiler/version.info').read_text();save()
 assert 'cann-9.2.T101' not in env.get('LD_LIBRARY_PATH','')
 msprof=CANN/'tools/profiler/bin/msprof'
 p=subprocess.run([str(msprof),'--help'],capture_output=True,text=True,env=env,timeout=30);(R/'msprof-help.log').write_text(p.stdout+p.stderr)
 s['profiler']={'path':str(msprof),'help_exit':p.returncode,'errors':(p.stderr+p.stdout)[:350] if p.returncode else '', 'relevant_help':[line[:180] for line in (p.stdout+p.stderr).splitlines() if any(t in line.lower() for t in ['application','task-time','runtime-api','ascendcl'])][:8]};save()
 run('runtime-configure',['cmake','-S',runtime,'-B',R/'runtime-build','-DCMAKE_BUILD_TYPE=Release','-DCMAKE_INSTALL_PREFIX='+str(install),'-DTILEXR_BUILD_UNITEST=OFF','-DBUILD_TESTING=OFF','-DTILEXR_BUILD_TESTS=OFF','-DTILEXR_BUILD_RDMA=OFF'])
 run('runtime-build',['cmake','--build',R/'runtime-build','-j','4'],1200)
 run('runtime-install',['cmake','--install',R/'runtime-build'])
 for name in ['tilexr_api.h','comm_args.h','tilexr_rdma.h','tilexr_sdma_types.h','tilexr_rdma_device_types.h','tilexr_udma_fullmesh.h']:
  assert (install/'include'/name).read_bytes().replace(b'\r\n',b'\n')==(source/'third_party/TileXR/include'/name).read_bytes().replace(b'\r\n',b'\n'),'Pinned runtime public ABI header mismatch: '+name
 run('operator-configure',['cmake','-S',source,'-B',build,'-DCMAKE_BUILD_TYPE=Release','-DTILEXR_INSTALL='+str(install),'-DUBX_EP_SIZE=16','-DUBX_BUILD_HARDWARE_TESTS=ON','-DUBX_RDMA_DEBUG=OFF','-DBUILD_TESTING=OFF'])
 run('operator-build',['cmake','--build',build,'-j','4'],1200)
 libraries=[x for x in [install/'lib/libtile-comm.so',install/'lib64/libtile-comm.so'] if x.exists()];assert len(libraries)==1
 artifacts=[build/name for name in ['ubx_dispatch_ep16.o','libubx_dispatch_host.so','ubx_dispatch_hardware_ep16','ubx_dispatch_round_barrier.o']]+libraries
 s['artifacts']=[{'path':str(p),'bytes':p.stat().st_size,'sha256':sha(p)} for p in artifacts]
 env['LD_LIBRARY_PATH']=str(build)+':'+str(libraries[0].parent)+':'+env.get('LD_LIBRARY_PATH','')
 (R/'environment.json').write_text(json.dumps(env,indent=2));(R/'environment.sh').write_text('source '+shlex.quote(str(CANN/'set_env.sh'))+'\nexport LD_LIBRARY_PATH='+shlex.quote(env['LD_LIBRARY_PATH'])+'\nexport OMP_NUM_THREADS=1 MKL_NUM_THREADS=1\nulimit -Sn 65536\n')
 s.update(status='BUILT_NO_DEVICE',phase='complete',build=str(build),runtime_library_sha256=sha(libraries[0]),clock_calibrator_used=False,private_inputs_captured=False);save()
except Exception as e:
 s.update(status='BUILD_FAILED_NO_DEVICE',error=type(e).__name__+': '+str(e)[:350]);(R/'error.txt').write_text(traceback.format_exc());log=R/(s.get('phase','')+'.log');s['first_errors']=[line[:240] for line in log.read_text(errors='replace').splitlines() if any(x in line.lower() for x in ['error:','fatal error','cmake error','not found'])][:4] if log.exists() else [];save()
brief={k:s[k] for k in ['status','root','revision','reference_revision','runtime_revision','phase','device_launch','build_cpu_affinity']};brief.update(profiler=s.get('profiler'),runtime_library_sha256=s.get('runtime_library_sha256'),error=s.get('error'),first_errors=s.get('first_errors'),artifacts=[{'name':pathlib.Path(x['path']).name,'sha256':x['sha256']} for x in s.get('artifacts',[])])
t=json.dumps(brief,separators=(',',':'));assert len(t.encode())<3900;print(t)
if s['status']!='BUILT_NO_DEVICE':raise SystemExit(1)
