"""Create a private diagnostic runtime; compile instrumented CANN units without rebuilding native."""
import hashlib,json,re,shlex,shutil,subprocess,time
from pathlib import Path
old=Path(BUILD);root=Path(ROOT)
prior=json.loads((old/'prepare-receipt.json').read_text())
assert prior['status']=='PREPARED' and prior['revision']==REV and prior['plan_abi']==3
assert not root.exists(),'Preserve existing diagnostic preparation; read its receipt'
root.mkdir();receipt=root/'prepare-receipt.json'
state=dict(prior,root=str(root),status='PREPARING_PROFILE',diagnostic_only=True,device_launch=False,checks=[])
def save():receipt.write_text(json.dumps(state,indent=2))
def run(label,args,cwd=None,timeout=300):
 state['phase']=label;save();log=root/(label+'.log');start=time.monotonic()
 with log.open('wb') as out:q=subprocess.run([str(x) for x in args],cwd=cwd,stdout=out,stderr=subprocess.STDOUT,timeout=timeout)
 row=dict(phase=label,exit_code=q.returncode,seconds=round(time.monotonic()-start,2));state['checks'].append(row)
 if q.returncode:
  row['first_errors']=[s[:300] for s in log.read_text(errors='replace').splitlines() if 'error:' in s.lower()][:3]
  save();raise RuntimeError(label+' failed')
 save()
save()
try:
 cfg=json.loads((old/'config.json').read_text());cfg.update(root=str(root),bs=256)
 (root/'config.json').write_text(json.dumps(cfg,indent=2))
 runtime=root/'wave-runtime';donor=Path(prior['runtimes']['wave']['python']).parents[1]
 shutil.copytree(donor,runtime,symlinks=True,ignore=shutil.ignore_patterns('__pycache__'))
 include=runtime/'lib/python3.11/site-packages/deep_ep/include'
 header=include/'deep_ep/impls/ep/ubx_combine_ep16_wave_kernel.hpp'
 assert header.resolve().is_relative_to(runtime.resolve())
 before=header.read_text();assert hashlib.sha256(before.encode()).hexdigest()==EXPECTED_HEADER
 ns={};exec(INSTRUMENT,ns);after=ns['instrument'](before);header.write_text(after)
 tests=root/'harness/tests';shutil.copytree(Path(prior['harness']).parents[1],tests,ignore=shutil.ignore_patterns('__pycache__'))
 entry=tests/'ubx/test_combine.py';text=entry.read_text()
 needle='            if wave is not None:\n                actual = wave.output.detach().cpu().float().reshape(-1)'
 assert text.count(needle)==1
 text=text.replace(needle,'            if wave is not None:\n                from wave_p2_profile_reader import save_profile\n                save_profile(torch, wave, args, rank)\n                actual = wave.output.detach().cpu().float().reshape(-1)')
 entry.write_text(text)
 (entry.parent/'wave_p2_profile_reader.py').write_text(READER)
 (entry.parent/'instrument_wave_p2_profile.py').write_text(INSTRUMENT)
 source=Path(prior['runtimes']['wave']['source']);sdk=Path(cfg['sdk']);cann=Path(cfg['cann'])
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
 probe='import torch,torch_npu,deep_ep,sysconfig;from pathlib import Path;assert Path(deep_ep.__file__).resolve().parent==Path(sysconfig.get_path("purelib"))/"deep_ep";assert not torch.npu.is_initialized();print("PRIVATE_PROFILE_RUNTIME_CPU_IMPORT_PASS")'
 run('profile-cpu-import',['bash','--noprofile','--norc','-c',prefix+shlex.join([str(runtime/'bin/python'),'-c',probe])],root,90)
 state['runtimes']=dict(prior['runtimes'])
 state['runtimes']['wave']=dict(prior['runtimes']['wave'],python=str(runtime/'bin/python'),diagnostic_variant='p2_stage_cycle_profile',production_header_sha256=EXPECTED_HEADER,diagnostic_header_sha256=hashlib.sha256(after.encode()).hexdigest())
 state.update(status='PREPARED',harness=str(entry),harness_revision=REV,profile_schema=2,profile_record_bytes=384)
except Exception as exc:state.update(status='FAIL',error_type=type(exc).__name__)
save()
if state['status']!='PREPARED':raise RuntimeError('Diagnostic preparation failed; read saved compiler receipt')
