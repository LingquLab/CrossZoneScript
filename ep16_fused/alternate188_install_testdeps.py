"""Install pinned test-only dependencies into private directory, then validate."""
import pathlib,runpy,subprocess
from transport import find_ssh
REMOTE=r'''
import json,pathlib,subprocess
root=pathlib.Path('/root/deepep-build-validation/ep16-fused-rdma-a2c66dc-host188-v2');assert not (root/'bs512-noprof-v2').exists()
d=root/'test-deps-v1';assert not d.exists(),'Inspect prior dependency install';d.mkdir()
args=['/root/miniforge3/envs/py311_luya/bin/python','-m','pip','install','--disable-pip-version-check','--no-input','--target',str(d),'--index-url','https://pypi.org/simple','--trusted-host','pypi.org','--trusted-host','files.pythonhosted.org','--timeout','15','--retries','1','pytest==8.3.5']
with (root/'testdeps.stdout.log').open('w') as out,(root/'testdeps.stderr.log').open('w') as err:p=subprocess.run(args,stdout=out,stderr=err,timeout=210)
r={'device_launch':False,'dependency_install_rc':p.returncode,'private_target':str(d),'index':'pypi.org','command_local_tls_trusted_hosts':['pypi.org','files.pythonhosted.org']}
(root/'testdeps-receipt.json').write_text(json.dumps(r,indent=2));print(json.dumps(r,separators=(',',':')))
raise SystemExit(p.returncode)
'''
p=subprocess.run([*find_ssh('90.90.93.188'),'python3 -'],input=REMOTE,capture_output=True,text=True,timeout=240)
if p.returncode:raise RuntimeError('Private dependency install failed; preserved logs; '+p.stdout[-600:]+p.stderr[-400:])
print(p.stdout.strip(),flush=True)
runpy.run_path(str(pathlib.Path(__file__).with_name('run_alternate188_v3.py')),run_name='__main__')
