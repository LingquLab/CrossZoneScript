import pathlib,json,tarfile,hashlib,os,subprocess,shlex,traceback,datetime
R=pathlib.Path('/root/deepep-build-validation/polish-host81-frozenA-env-v1');C=R/'cann-frozenA';A=R/'cann-frozenA.tar.gz';sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
s=json.loads((R/'prepare-state.json').read_text());assert s['status']=='PRIVATE_PACKAGES_PREPARED_CANN_MATCH_PENDING' and not C.exists(),'Existing CANN preparation must be inspected, not overwritten';assert sha(A)==ARCHIVE_SHA
plan=dict(source_root='/home/c00950756/CANN-9.3.0-B070/cann-9.3.0',target=str(C),archive_sha256=ARCHIVE_SHA,action='Extract verified original toolkit into private task root, verify every regular-file hash, process-local environment only; no kernel build',rollback='Only remove task-owned CANN directory/archive after no owned work; preserve all original environments and driver',driver_difference='Host81 driver25.9.0.2 vs source25.9.0; both reported ascendhal7.35.23. Not identical driver environment; CPU import is not hardware compatibility proof')
(R/'cann-private-plan.json').write_text(json.dumps(plan,indent=2));s.update(phase='private-original-cann-extraction',status='PRIVATE_CANN_PREPARING');(R/'prepare-state.json').write_text(json.dumps(s,indent=2))
try:
 C.mkdir()
 with tarfile.open(A,'r:gz') as t:
  members=t.getmembers()
  for m in members:
   p=pathlib.PurePosixPath(m.name);assert not p.is_absolute() and '..' not in p.parts
   assert m.isfile() or m.isdir() or m.issym() or m.islnk(),'Unsupported archive node'
   if m.issym():
    target=pathlib.Path(m.linkname);resolved=target if target.is_absolute() else pathlib.Path(os.path.normpath(str(C/p.parent/target)))
    assert resolved==C or C in resolved.parents or str(resolved).startswith(('/usr/local/Ascend/driver/','/usr/lib/','/lib/','/usr/bin/','/bin/')),'Link outside qualified destinations'
  for m in members:
   parent=(C/m.name).parent.resolve();assert parent==C or C in parent.parents,'Archive member through external link'
   t.extract(m,C)
 manifest=json.loads((C/'.frozen-cann-manifest.json').read_text());n=0
 for x in manifest['entries']:
  p=C/x['path']
  if x['type']=='file':assert p.is_file() and p.stat().st_size==x['bytes'] and sha(p)==x['sha256'];n+=1
  else:assert p.is_symlink() and os.readlink(p)==x['target']
 assert sha(C/'compiler/version.info')==manifest['compiler_version_sha256']
 py=R/'runtime/bin/python';sdk=R/'sdk'
 exports=dict(SHMEM_ROOT=str(sdk),PYTHONNOUSERSITE='1',TORCH_DEVICE_BACKEND_AUTOLOAD='0',DEEPEP_LL_RUN_REVISION='468f7adcc4b51b3183830ff9824d810820cc5d9e',ASCEND_PROF_SK_ON='0',ASCEND_LAUNCH_BLOCKING='0',debug_op_exec_trace='0',OMP_NUM_THREADS='1',MKL_NUM_THREADS='1')
 script='source '+shlex.quote(str(C/'set_env.sh'))+' >/dev/null\n'+''.join('export '+k+'='+shlex.quote(v)+'\n' for k,v in exports.items())
 script+="export LD_LIBRARY_PATH=/home/miniforge3/envs/tyf_py311/lib/python3.11/site-packages/torch/lib:/home/miniforge3/envs/tyf_py311/lib/python3.11/site-packages/torch_npu/lib:$LD_LIBRARY_PATH\n"
 (R/'environment.sh').write_text(script)
 raw=subprocess.check_output(['bash','--noprofile','--norc','-c',script+'env -0']);env=dict(x.split('=',1) for x in raw.decode().split('\0') if '=' in x)
 assert str(C) in env.get('LD_LIBRARY_PATH','') and '/cann-9.2' not in env.get('LD_LIBRARY_PATH','')
 pure=pathlib.Path(s['cpu']['purelib']);native=pure/'deep_ep';probe="import pathlib,json,torch,torch_npu;assert not torch.npu.is_initialized();import deep_ep;from deep_ep._native import require_native;n=require_native('private CPU identity');assert not n.low_latency_reference_profile_enabled;assert str(pathlib.Path(deep_ep.__file__).resolve()).startswith("+repr(str(native))+ ");assert not torch.npu.is_initialized();print(json.dumps(dict(torch=torch.__version__,torch_npu=torch_npu.__version__,package=deep_ep.__file__,npu_initialized=torch.npu.is_initialized())))"
 p=subprocess.run([str(py),'-c',probe],env=env,capture_output=True,text=True,timeout=90);(R/'cpu-native-import.log').write_text(p.stdout+p.stderr);assert p.returncode==0,'CPU native import failed: '+p.stderr[-350:];import_result=json.loads(p.stdout.splitlines()[-1]);assert import_result['torch']=='2.11.0+cpu' and import_result['torch_npu']=='2.11.0.post2'
 deps=[]
 candidates=list(native.glob('*.so'))+list((native/'.libs').glob('*.so'))+[pathlib.Path('/home/miniforge3/envs/tyf_py311/lib/python3.11/site-packages/torch_npu/_C.cpython-311-x86_64-linux-gnu.so')]
 for file in candidates:
  if not file.is_file():continue
  p=subprocess.run(['ldd',str(file)],env=env,capture_output=True,text=True,timeout=30);deps.append(dict(path=str(file),exit=p.returncode,missing=[x.strip() for x in p.stdout.splitlines() if 'not found' in x]));assert p.returncode==0 and 'not found' not in p.stdout,'Unresolved native dependency '+str(file)
 (R/'ldd-results.json').write_text(json.dumps(deps,indent=2));s.update(status='PRIVATE_CPU_ENV_VERIFIED',phase='original-cann-file-identity-and-cpu-native-import',cann_root=str(C),cann_archive_sha256=ARCHIVE_SHA,cann_regular_files_verified=n,cann_regular_bytes=manifest['regular_bytes'],cann_manifest_sha256=sha(C/'.frozen-cann-manifest.json'),runtime_import_tested=True,ldd_tested=True,cpu_import=import_result,environment_script=str(R/'environment.sh'),device_launch=False,ready_for_device=False,ready_for_resource_admission=True,driver_difference=plan['driver_difference'],finished_UTC=datetime.datetime.now(datetime.timezone.utc).isoformat())
except Exception as e:
 s.update(status='PRIVATE_CANN_CPU_FAILED',error=type(e).__name__+': '+str(e)[:400],ready_for_device=False);(R/'cann-cpu-first-error.txt').write_text(traceback.format_exc())
(R/'prepare-state.json').write_text(json.dumps(s,indent=2));print(json.dumps({k:v for k,v in s.items() if k not in ['package_records','rollback']},separators=(',',':')))
if s['status']=='PRIVATE_CANN_CPU_FAILED':raise SystemExit(1)
