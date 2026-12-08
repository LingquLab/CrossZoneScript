"""Use the public native loader before the extra symbol probe, then run Direct."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
CODE=r'''
import hashlib,json,shlex,subprocess,time
from pathlib import Path
root=Path('/root/deepep-build-validation/ep16-wave-sparse-f2d2240-host81-bs128-v1')
p=root/'prepare-receipt.json';d=json.loads(p.read_text())
assert d['status']=='FAIL' and d['phase']=='wave-cpu-import' and not d['device_launch']
assert all(any(c['phase']==phase and c['exit_code']==0 for c in d['checks']) for phase in ['wave-wheel','wave-venv','wave-install'])
assert not (root/'benchmark-receipt.json').exists()
(root/'prepare-receipt-before-probe-fix.json').write_text(p.read_text())
cfg=json.loads((root/'config.json').read_text());py=root/'wave-runtime/bin/python'
probe='import torch,torch_npu,deep_ep,sysconfig,ctypes;from pathlib import Path;package=Path(deep_ep.__file__).resolve().parent;assert package==Path(sysconfig.get_path("purelib"))/"deep_ep";from deep_ep._native import require_native;n=require_native("sparse sdk");assert hasattr(n,"prepare_ep16_wave");lib=ctypes.CDLL(str(package/".libs/libshmem.so"));assert hasattr(lib,"aclshmemx_set_udma_peer_qp_masks");assert not torch.npu.is_initialized();print("CPU_IMPORT_AND_SPARSE_EXPORT_PASS")'
command='set -e\nsource '+shlex.quote(cfg['cann']+'/set_env.sh')+' >/dev/null 2>&1\nexport TORCH_DEVICE_BACKEND_AUTOLOAD=0\n'+shlex.join([str(py),'-c',probe])
with (root/'wave-cpu-import-corrected.log').open('wb') as out:q=subprocess.run(['bash','--noprofile','--norc','-c',command],cwd=root,stdout=out,stderr=subprocess.STDOUT,timeout=90)
d['checks'].append(dict(phase='wave-cpu-import-corrected',exit_code=q.returncode))
if q.returncode:
 d['phase']='wave-cpu-import-corrected';p.write_text(json.dumps(d,indent=2));raise RuntimeError('Public loader import failed; inspect saved corrected probe log')
old=Path('/root/deepep-build-validation/ep16-five-bench-f2d2240-host81-bs128-v1')
prior=json.loads((old/'prepare-receipt.json').read_text());sdk=json.loads(Path('/root/deepep-build-validation/ep16-compact11-sdk-4e32ddc-host81-v1/receipt.json').read_text())
wheels=list((root/'wave-wheels').glob('*.whl'));assert len(wheels)==1
d['runtimes']=dict(prior['runtimes']);d['runtimes']['wave']=dict(python=str(py),source=str(root/'wave-source'),revision=cfg['wave_revision'],wheel_sha256=hashlib.sha256(wheels[0].read_bytes()).hexdigest(),sdk_lib_sha256=sdk['sdk_lib_sha256'])
d.update(status='PREPARED',phase='complete',harness=prior['harness'],harness_revision=prior['harness_revision'])
p.write_text(json.dumps(d,indent=2));print(json.dumps(dict(status='PREPARED',device_launch=False)))
'''
ssh=find_ssh('90.90.93.81')
q=subprocess.run([*ssh,'python3 -'],input=CODE,capture_output=True,text=True,timeout=180)
Path('sparse-wave-import-resume.stdout.log').write_text(q.stdout);Path('sparse-wave-import-resume.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Corrected public-loader probe failed; inspect saved preparation receipt without replay'
assert json.loads(q.stdout)['status']=='PREPARED'
code='VERSIONS=["direct"]\nROOT='+repr('/root/deepep-build-validation/ep16-wave-sparse-f2d2240-host81-bs128-v1')+'\nCHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\n'+(HERE/'remote_run_five_bench.py').read_text()
q=subprocess.run([*ssh,'python3 -'],input=code,capture_output=True,text=True,timeout=1200)
Path('sparse-wave-direct-resume.stdout.log').write_text(q.stdout);Path('sparse-wave-direct-resume.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Direct benchmark incomplete; inspect saved benchmark receipt and active state without replay'
d=json.loads(q.stdout)
for value in d.get('correctness',{}).values():value.pop('model_errors',None)
print(json.dumps(d,separators=(',',':')))
