"""Read-only selection of an existing Python environment for candidate ST."""
import json,pathlib,subprocess
from transport import find_ssh
REMOTE=r'''
import json,pathlib,subprocess
build=pathlib.Path('/root/deepep-build-validation/ep16-fused-rdma-a2c66dc-host81-v1')
prior=json.loads((build/'build-receipt.json').read_text())
paths=[str(pathlib.Path(prior['python'])),'/home/miniforge3/envs/tyf_py311/bin/python','/root/deepep-build-validation/ep16-five-bench-f2d2240-host81-bs128-v1/baseline-runtime/bin/python','/home/zhangyongtao/code_gm/tmp_results/deepep-ubxo13-bs32-c75ae855-first-20261203/prompt-env/packages/bin/python']
probe=r"""
import hashlib,importlib.util,json,pathlib,sys,sysconfig
r={'python':sys.executable,'version':sys.version.split()[0],'prefix':sys.prefix,'purelib':sysconfig.get_path('purelib'),'modules':{},'deep_ep':None}
for name in ['torch','torch_npu','pybind11','wheel','setuptools']:
 s=importlib.util.find_spec(name);r['modules'][name]=str(s.origin) if s else None
s=importlib.util.find_spec('deep_ep')
if s and s.origin:
 root=pathlib.Path(s.origin).parent;h=root/'include/deep_ep/impls/ep/dispatch_ep16.hpp'
 r['deep_ep']={'origin':str(s.origin),'ep16_header_sha256':hashlib.sha256(h.read_bytes()).hexdigest() if h.is_file() else None,'native_hybrid_planner':(root/'include/deep_ep/impls/ep/ep16_hybrid_plan.hpp').is_file()}
print(json.dumps(r))
"""
rows=[]
for value in dict.fromkeys(paths):
 p=pathlib.Path(value)
 if not p.is_file():rows.append({'python':value,'exists':False});continue
 q=subprocess.run([str(p),'-c',probe],capture_output=True,text=True,timeout=25)
 rows.append(json.loads(q.stdout) if q.returncode==0 else {'python':value,'probe_exit_code':q.returncode})
run=build/'ll-st-bs32-m256-clock-v1'
print(json.dumps({'read_only':True,'existing_environments':rows,'new_runtime_created':(run/'runtime').exists(),'wheel':prior['wheel'],'candidate_ep16_header_sha256':__import__('hashlib').sha256((build/'source/deep_ep/include/deep_ep/impls/ep/dispatch_ep16.hpp').read_bytes()).hexdigest()},separators=(',',':')))
'''
p=subprocess.run([*find_ssh('90.90.93.81'),'python3 -'],input=REMOTE,capture_output=True,text=True,timeout=150)
pathlib.Path('existing-envs.stdout.log').write_text(p.stdout,encoding='utf-8');pathlib.Path('existing-envs.stderr.log').write_text(p.stderr,encoding='utf-8')
assert p.returncode==0,'Read-only environment inspection failed; see saved logs'
data=json.loads(p.stdout);print(json.dumps(data,separators=(',',':')))
