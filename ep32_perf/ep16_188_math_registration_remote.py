import pathlib,json,subprocess,os,shlex
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-5393d0d6fb83-host188-v1');D=R/'installed-BS32';root=pathlib.Path('/usr/local/Ascend/cann-9.2.T101');host=root/'opp/built-in/op_impl/ai_core/tbe/op_host/lib/linux/x86_64';raw=subprocess.check_output(['bash','--noprofile','--norc','-c','source '+shlex.quote(str(R/'environment-installed.sh'))+' >/dev/null\nenv -0']);env=dict(x.split('=',1) for x in raw.decode().split('\0') if '=' in x);rows=[]
for p in host.glob('*.so'):
 z=subprocess.run(['ldd',str(p)],env=env,capture_output=True,text=True,timeout=20);n=subprocess.run(['strings',str(p)],capture_output=True,text=True,timeout=20);hits=sorted({x[:150] for x in n.stdout.splitlines() if 'arange' in x.lower()})[:8];rows.append({'name':p.name,'real':str(p.resolve()),'bytes':p.stat().st_size,'missing':[x.strip() for x in z.stdout.splitlines() if 'not found' in x],'Arange_strings':hits})
configs=[]
for p in (root/'opp/built-in/op_impl/ai_core/tbe/config/ascend950').glob('*.json'):
 t=p.read_text(errors='replace');configs.append({'file':p.name,'bytes':p.stat().st_size,'Arange_occurrences':t.lower().count('arange')})
# Inspect process log for loader failures including warning/info messages.
f=next(pathlib.Path('/root/ascend/log/debug/plog').glob('*2436200*'));text=f.read_text(errors='replace');hits=[x[:350] for x in text.splitlines() if any(y in x.lower() for y in ['ophost','dlopen','failed to load','liboptiling'])]
o={'ophost_libraries':rows,'config_Arange_counts':configs,'loader_messages':hits[:6],'no_kernel_launch':True};(D/'math-registration-evidence.json').write_text(json.dumps(o,indent=2));t=json.dumps(o,separators=(',',':'));assert len(t.encode())<3950;print(t)
