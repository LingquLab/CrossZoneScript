"""Compile and optionally run a bounded, task-private metadata visibility probe."""
import hashlib,io,json,os,subprocess,sys,tarfile,time
from pathlib import Path
ROOT=Path('/tmp/pr3-metadata-probe-20261217-v4')
COMMIT='cc1da0f8ce5f2c50aeb3962c210268d489fa40ef'
INCLUDE=Path('/tmp/pr3-recvbench-20261217-ep64-r4/candidate/deep_gemm/include')
ROOT.mkdir(exist_ok=True)
(ROOT/'tmp').mkdir(exist_ok=True)
os.environ['TMPDIR']=str(ROOT/'tmp')
if sys.argv[-1]=='build':
 raw=sys.stdin.buffer.read()
 with tarfile.open(fileobj=io.BytesIO(raw)) as tar:
  files=[m for m in tar.getmembers() if m.isfile()]
  assert len(files)==4
  for m in files:
   assert m.name.startswith('tests/recv_block_bench/') and '..' not in Path(m.name).parts
   target=ROOT/Path(m.name).name;data=tar.extractfile(m).read()
   if target.exists():assert target.read_bytes()==data
   else:target.write_bytes(data)
 cann=Path('/usr/local/Ascend/cann-9.2.1')
 commands=[('device',[str(cann/'bin/bisheng'),'-O2','--npu-arch=dav-3510','--cce-aicore-only','-mllvm','-enable-hiipu-vf-loop-unroll','-mllvm','-cce-aicore-dcpreload-args=false','--cce-disable-vf-stack-reserved-ubuf','-std=c++20','-std=c++17','-I'+str(INCLUDE),'-I'+str(cann/'aarch64-linux/asc/include/adv_api'),str(ROOT/'metadata_visibility_probe.asc'),'-o',str(ROOT/'kernel.rel.o')]),
 ('link',[str(cann/'bin/ld.lld'),'-m','aicorelinux','-Ttext','0','--no-mmap-output-file',str(ROOT/'kernel.rel.o'),'-o',str(ROOT/'kernel.o')]),
 ('host',['g++','-O2','-std=c++17','-I'+str(INCLUDE),'-I'+str(cann/'include'),str(ROOT/'metadata_visibility_probe.cpp'),'-L'+str(cann/'lib64'),'-lascendcl','-o',str(ROOT/'probe')])]
 for phase,argv in commands:
  receipt=ROOT/(phase+'.json');started=ROOT/(phase+'-started.json')
  if receipt.exists():assert json.loads(receipt.read_text())['exit']==0;continue
  assert not started.exists(),'Unknown prior compilation effects; inspect receipts'
  started.write_text(json.dumps(dict(utc=time.time(),argv=argv)))
  p=subprocess.run(argv,cwd=ROOT,capture_output=True,timeout=240)
  (ROOT/(phase+'.stdout')).write_bytes(p.stdout);(ROOT/(phase+'.stderr')).write_bytes(p.stderr)
  receipt.write_text(json.dumps(dict(exit=p.returncode)))
  if p.returncode:
   lines=p.stderr.decode(errors='replace').splitlines();indices=[i for i,s in enumerate(lines) if 'error:' in s]
   snippets=lines[max(0,indices[0]-1):indices[0]+5] if indices else lines[-5:]
   raise RuntimeError(json.dumps(dict(phase=phase,exit=p.returncode,errors=snippets)))
 result=dict(status='PASS',phase='offline-build',commit=COMMIT,kernel_sha256=hashlib.sha256((ROOT/'kernel.o').read_bytes()).hexdigest(),npu_workload_started=False)
 (ROOT/'build-result.json').write_text(json.dumps(result));print(json.dumps(result))
else:
 assert sys.argv[-1]=='run'
 device=int(sys.argv[-2]);assert 0<=device<8
 assert json.loads((ROOT/'build-result.json').read_text())['commit']==COMMIT
 assert not (ROOT/'run-started.json').exists() and not (ROOT/'run-result.json').exists(),'Do not replay probe'
 (ROOT/'run-started.json').write_text(json.dumps(dict(device=device,utc=time.time())))
 (ROOT/'plog').mkdir(exist_ok=True)
 env=os.environ.copy();env['ASCEND_PROCESS_LOG_PATH']=str(ROOT/'plog');env['ASCEND_GLOBAL_LOG_LEVEL']='1'
 p=subprocess.run([str(ROOT/'probe'),str(ROOT/'kernel.o'),str(device)],cwd=ROOT,capture_output=True,timeout=180,env=env)
 (ROOT/'run.stdout').write_bytes(p.stdout);(ROOT/'run.stderr').write_bytes(p.stderr)
 (ROOT/'run-execution.json').write_text(json.dumps(dict(exit=p.returncode)))
 assert p.returncode==0,dict(exit=p.returncode,stderr=p.stderr.decode(errors='replace')[-1000:])
 text=p.stdout.decode(errors='replace');start=text.rfind('{"status":');assert start>=0
 result,end=json.JSONDecoder().raw_decode(text[start:]);assert not text[start+end:].strip()
 assert result['status']=='OBSERVED' and len(result['configurations'])==3
 assert result['device']==device
 result.update(harness_sha256=hashlib.sha256((ROOT/'probe').read_bytes()).hexdigest(),commit=COMMIT,scope='Sequenced one-pointer SIMT publication and Scalar/MTE3 clearing contract only; not performance or EP64 proof',npu_workload_started=True)
 (ROOT/'run-result.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
