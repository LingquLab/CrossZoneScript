"""Compile isolated performance candidates, then correctness-gated BS128 A/B."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
PREP=r'''
import hashlib,json,re,shlex,shutil,subprocess,time
from pathlib import Path
old=Path('/root/deepep-build-validation/ep16-wave-clockfix-772ff7d-host81-bs128-v1')
root=Path('/root/deepep-build-validation/ep16-wave-perf-ab-3be6396-host81-bs128-v1')
assert not root.exists(),'Candidate attempt exists; inspect saved state without replay'
prior=json.loads((old/'prepare-receipt.json').read_text());assert prior['status']=='PREPARED'
root.mkdir();cfg=json.loads((old/'config.json').read_text())
state=dict(status='PREPARING',device_launch=False,root=str(root),checks=[],variants={})
receipt=root/'prepare-receipt.json'
def save():receipt.write_text(json.dumps(state,indent=2))
save()
cann=Path(cfg['cann']);sdk=Path(prior['sdk'])
source=Path(prior['runtimes']['wave']['source'])
units=re.findall(r'R"\((.*?)\)"',(source/'csrc/kernels/ep/ep16_wave.hpp').read_text(),re.S)
assert len(units)==2
for name in ['join','batch']:
 dest=root/name;dest.mkdir()
 runtime=dest/'wave-runtime';shutil.copytree(Path(prior['runtimes']['wave']['python']).parents[1],runtime,symlinks=True)
 includes=runtime/'lib/python3.11/site-packages/deep_ep/include'
 header=includes/'deep_ep/impls/ep/ubx_combine_ep16_wave_kernel.hpp'
 before=hashlib.sha256(header.read_bytes()).hexdigest()
 assert before=='beb6d691097347d44d06ef4d48b7fddf929338e084e7bbc3552559912ffa7b0c'
 header.write_text(HEADERS[name]);sha=hashlib.sha256(header.read_bytes()).hexdigest()
 row=dict(revision=REVISIONS[name],header_sha256=sha,production_header_sha256=before,checks=[])
 state['variants'][name]=row;save()
 inc=[includes,source/'csrc',sdk/'include',sdk/'src',sdk/'src/device',sdk/'src/device_simt']
 inc += [cann/p for p in ['include','aarch64-linux/include','x86_64-linux/include','compiler/tikcpp','compiler/tikcpp/tikcfw','compiler/tikcpp/tikcfw/impl','compiler/tikcpp/tikcfw/interface','include/runtime','include/experiment/runtime','pkg_inc/runtime']]
 prefix='set -e\nsource '+shlex.quote(str(cann/'set_env.sh'))+' >/dev/null 2>&1\n'
 for index,code in enumerate(units):
  unit=dest/('kernel-'+str(index)+'.asc');unit.write_text(code)
  args=[cann/'bin/bisheng','-O2','-std=c++17','-xasc','--npu-arch=dav-3510','--cce-auto-infer-kernel-type=false','-fPIC','-c',unit,'-o',dest/('kernel-'+str(index)+'.o'),'-DCATLASS_ARCH=3510','-DUSE_SIMT','-DL2_CACHE_HINT','-DDEEPEP_LL_RDMA=1','-DACLSHMEMI_RDMA_K_BACKEND_HNS_1825=1','-DACLSHMEMI_HNS_1825_PI_ON_CHIP=1']
  args+=['-I'+str(p) for p in inc if p.is_dir()]
  log=dest/('compile-'+str(index)+'.log');start=time.monotonic()
  with log.open('wb') as stream:q=subprocess.run(['bash','--noprofile','--norc','-c',prefix+shlex.join([str(x) for x in args])],stdout=stream,stderr=subprocess.STDOUT,timeout=300)
  check=dict(unit=index,exit_code=q.returncode,seconds=round(time.monotonic()-start,2));row['checks'].append(check)
  if q.returncode:
   check['first_errors']=[s[:450] for s in log.read_text(errors='replace').splitlines() if 'error:' in s][:5]
   state['status']='COMPILE_FAIL';save();raise RuntimeError('Candidate CANN compile failed; read saved receipt')
  save()
 config=dict(cfg,root=str(dest),bs=128);(dest/'config.json').write_text(json.dumps(config,indent=2))
 prepared=dict(prior,root=str(dest),bs=128,device_launch=False,runtimes=dict(prior['runtimes']))
 prepared['runtimes']['wave']=dict(prior['runtimes']['wave'],python=str(runtime/'bin/python'),kernel_revision=REVISIONS[name],kernel_header_sha256=sha,native_revision=prior['runtimes']['wave']['revision'])
 (dest/'prepare-receipt.json').write_text(json.dumps(prepared,indent=2))
state['status']='PREPARED';save()
'''
code='HEADERS='+repr({v:(HERE/('perf-'+v+'-kernel.hpp')).read_text() for v in ['join','batch']})+'\nREVISIONS='+repr(json.loads((HERE/'perf-variants.json').read_text()))+'\n'+PREP
q=subprocess.run([*find_ssh('90.90.93.81'),'python3 -'],input=code,capture_output=True,text=True,timeout=1500)
Path('perf-ab-prepare.stdout.log').write_text(q.stdout);Path('perf-ab-prepare.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Candidate preparation failed; inspect saved receipt without replay'
rows=[]
for name,versions in [('join',['direct']),('batch',['direct','4x4','reduce8','pairfold'])]:
 root='/root/deepep-build-validation/ep16-wave-perf-ab-3be6396-host81-bs128-v1/'+name
 code='ROOT='+repr(root)+'\nVERSIONS='+repr(versions)+'\nCHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\n'+(HERE/'remote_run_five_bench.py').read_text()
 q=subprocess.run([*find_ssh('90.90.93.81'),'python3 -'],input=code,capture_output=True,text=True,timeout=4200)
 Path('perf-ab-'+name+'.stdout.log').write_text(q.stdout);Path('perf-ab-'+name+'.stderr.log').write_text(q.stderr)
 row=json.loads(q.stdout);row['variant']=name
 for value in row.get('correctness',{}).values():value.pop('model_errors',None)
 rows.append(row)
 if q.returncode:break
report=dict(bs=128,profiling=False,compile_status='PASS',cases=rows)
Path('perf-ab-result.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report,separators=(',',':')))
assert all(r['status'] in ('PASS','SUBSET_PASS') for r in rows) and len(rows)==2,'A/B incomplete; inspect saved state and never signal occupying processes'
