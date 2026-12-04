import pathlib,json,subprocess,shlex
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-5393d0d6fb83-host188-v1');D=R/'installed-BS32';base=pathlib.Path('/usr/local/Ascend/cann-9.2.T101');p=base/'test-ops/lib64';files=[]
for x in p.iterdir() if p.exists() else []:files.append({'name':x.name,'real':str(x.resolve()),'bytes':x.stat().st_size if x.is_file() else None})
raw=subprocess.check_output(['bash','--noprofile','--norc','-c','source '+shlex.quote(str(R/'environment-installed.sh'))+' >/dev/null\nenv -0']);env=dict(x.split('=',1) for x in raw.decode().split('\0') if '=' in x);deps=[]
for x in p.glob('*.so*') if p.exists() else []:
 z=subprocess.run(['ldd',str(x)],env=env,capture_output=True,text=True,timeout=20);deps.append({'name':x.name,'exit':z.returncode,'missing':[y.strip() for y in z.stdout.splitlines() if 'not found' in y]})
setenv=(base/'set_env.sh').read_text(errors='replace');refs=[x.strip() for x in setenv.splitlines() if 'test-ops' in x or 'PRELOAD' in x or 'OPP' in x]
o={'testops_libs':files,'dependencies':deps,'setenv_refs':refs,'no_kernel_launch':True};(D/'testops-evidence.json').write_text(json.dumps(o,indent=2));t=json.dumps(o,separators=(',',':'));assert len(t.encode())<3950;print(t)
