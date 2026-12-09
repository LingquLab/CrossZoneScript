"""Private b9eaad1 cycle profiling runtime; reuse the validated native wheel."""
import hashlib,json,re,shlex,shutil,subprocess,time
from pathlib import Path
old=Path(BUILD);root=Path(ROOT);prior=json.loads((old/'prepare-receipt.json').read_text())
assert prior['status']=='PREPARED' and prior['revision']==REV and prior['plan_abi']==4
assert not root.exists(),'Preserve existing profiling preparation'
root.mkdir();receipt=root/'prepare-receipt.json'
state=dict(prior,root=str(root),status='PREPARING_PROFILE',diagnostic_only=DIAGNOSTIC,device_launch=False,checks=[],profile_schema=4)
def save():receipt.write_text(json.dumps(state,indent=2))
def run(label,args,cwd=None,timeout=300):
 state['phase']=label;save();start=time.monotonic()
 with (root/(label+'.log')).open('wb') as f:q=subprocess.run([str(x) for x in args],cwd=cwd,stdout=f,stderr=subprocess.STDOUT,timeout=timeout)
 state['checks'].append(dict(phase=label,exit_code=q.returncode,seconds=round(time.monotonic()-start,2)));save()
 assert q.returncode==0,label+' failed; inspect saved log'
save()
try:
 cfg=json.loads((old/'config.json').read_text());cfg.update(root=str(root),bs=256);(root/'config.json').write_text(json.dumps(cfg,indent=2))
 donor=Path(prior['runtimes']['wave']['python']).parents[1];runtime=root/'wave-runtime'
 shutil.copytree(donor,runtime,symlinks=True,ignore=shutil.ignore_patterns('__pycache__'))
 package=runtime/'lib/python3.11/site-packages/deep_ep';include=package/'include'
 kernel=include/'deep_ep/impls/ep/ubx_combine_ep16_wave_kernel.hpp';transport=include/'deep_ep/impls/ep/ubx_combine_ep16_wave_transport.hpp'
 assert kernel.resolve().is_relative_to(runtime.resolve()) and transport.resolve().is_relative_to(runtime.resolve())
 before=kernel.read_text();assert hashlib.sha256(before.encode()).hexdigest()==MANIFEST['production_kernel_sha256']
 assert hashlib.sha256(transport.read_bytes()).hexdigest()==MANIFEST['production_transport_sha256']
 assert hashlib.sha256(CANDIDATE['transport'].encode()).hexdigest()==CANDIDATE['transport_sha256']
 transport.write_text(CANDIDATE['transport'])
 assert hashlib.sha256(CANDIDATE['kernel'].encode()).hexdigest()==CANDIDATE['kernel_sha256']
 before='#define DEEPEP_WAVE_READY_REPLICAS '+str(REPLICAS)+'\n#define DEEPEP_WAVE_READY_PUBLISH_FENCE '+str(PUBLISH_FENCE)+'\n'+CANDIDATE['kernel']
 ns={};exec(INSTRUMENT,ns);after=ns['instrument'](before) if DIAGNOSTIC else before;kernel.write_text(after)
 if DIAGNOSTIC:transport.write_text(ns['instrument_transport'](transport.read_text()))
 tests=root/'harness/tests';shutil.copytree(Path(prior['harness']).parents[1],tests,ignore=shutil.ignore_patterns('__pycache__'))
 entry=tests/'ubx/test_combine.py';text=entry.read_text();needle='            if wave is not None:\n                actual = wave.output.detach().cpu().float().reshape(-1)';assert text.count(needle)==1
 text=text.replace(needle,'            if wave is not None:\n                from wave_p3_gate0_reader import save_profile\n                save_profile(torch,wave,args,rank)\n                actual = wave.output.detach().cpu().float().reshape(-1)');compile(text,str(entry),'exec');entry.write_text(text)
 (entry.parent/'wave_p3_gate0_reader.py').write_text(READER);(entry.parent/'instrument_wave_p3_gate0.py').write_text(INSTRUMENT)
 source=Path(prior['runtimes']['wave']['source']);sdk=Path(cfg['sdk']);cann=Path(cfg['cann'])
 assert hashlib.sha256((sdk/'lib/libshmem.so').read_bytes()).hexdigest()=='8c703e123bf3981836ee067d598a0957acca8a8d00e8ef7ef8783f08b5516cb8'
 prefix='set -e\nsource '+shlex.quote(str(cann/'set_env.sh'))+' >/dev/null 2>&1\n'
 for key,value in dict(ASCEND_HOME_PATH=str(cann),SHMEM_ROOT=str(sdk),TORCH_DEVICE_BACKEND_AUTOLOAD='0').items():prefix+='export '+key+'='+shlex.quote(value)+'\n'
 inc=[include,source/'deep_ep/include',source/'csrc',sdk/'include',sdk/'src',sdk/'src/device',sdk/'src/device_simt']
 inc += [cann/p for p in ['include','aarch64-linux/include','x86_64-linux/include','compiler/tikcpp','compiler/tikcpp/tikcfw','compiler/tikcpp/tikcfw/impl','compiler/tikcpp/tikcfw/interface','include/runtime','include/experiment/runtime','pkg_inc/runtime']]
 units=re.findall(r'R"\((.*?)\)"',(source/'csrc/kernels/ep/ep16_wave.hpp').read_text(),re.S);assert len(units)==2
 for index,code in enumerate(units):
  unit=root/('profile-kernel-'+str(index)+'.asc');unit.write_text(code)
  args=[cann/'bin/bisheng','-O2','-std=c++17','-xasc','--npu-arch=dav-3510','--cce-auto-infer-kernel-type=false','-fPIC','-c',unit,'-o',root/('profile-kernel-'+str(index)+'.o'),'-DCATLASS_ARCH=3510','-DUSE_SIMT','-DL2_CACHE_HINT','-DDEEPEP_LL_RDMA=1','-DACLSHMEMI_RDMA_K_BACKEND_HNS_1825=1','-DACLSHMEMI_HNS_1825_PI_ON_CHIP=1']
  args+=['-I'+str(p) for p in inc if p.is_dir()]
  run('cann-profile-'+str(index),['bash','--noprofile','--norc','-c',prefix+shlex.join([str(x) for x in args])],source)
 # Validate pytest as well as the native clock ABI before any torchrun launch.
 probe='import torch,torch_npu,pytest,deep_ep,sysconfig;from pathlib import Path;from deep_ep._native import require_native;n=require_native("P3 Gate0");assert n.low_latency_clock_alignment_version==2;assert Path(deep_ep.__file__).resolve().parent==Path(sysconfig.get_path("purelib"))/"deep_ep";assert not torch.npu.is_initialized();print("GATE0_PROFILE_CPU_IMPORT_PASS")'
 run('profile-cpu-import',['bash','--noprofile','--norc','-c',prefix+shlex.join([str(runtime/'bin/python'),'-c',probe])],root,90)
 state['runtimes']=dict(prior['runtimes']);state['runtimes']['wave']=dict(prior['runtimes']['wave'],python=str(runtime/'bin/python'),diagnostic_variant='b9eaad1_wave_ready_probe',production_header_sha256=MANIFEST['production_kernel_sha256'],diagnostic_header_sha256=hashlib.sha256(after.encode()).hexdigest())
 state.update(candidate_revision=CANDIDATE['revision'],ready_replicas=REPLICAS,publish_fence=PUBLISH_FENCE,diagnostic_only=DIAGNOSTIC)
 state.update(status='PREPARED',harness=str(entry),harness_revision=REV,profile_record_bytes=1664 if DIAGNOSTIC else 0)
except Exception as exc:state.update(status='FAIL',error_type=type(exc).__name__)
save()
if state['status']!='PREPARED':raise RuntimeError('Gate0 profiling preparation failed; inspect saved receipt')
