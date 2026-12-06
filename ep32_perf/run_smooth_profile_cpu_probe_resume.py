import pathlib,runpy,subprocess,json
here=pathlib.Path(__file__).parent
prefix='''import pathlib,json,hashlib,subprocess,shlex,datetime
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-b8c2f426fe0b-host79-v1');s=json.loads((R/'build-result.json').read_text());REV='b8c2f426fe0b0add9e7157eef4e815d6ba1d4739';src=R/'source';installed=pathlib.Path(s['package_selected_by_test']).parent;info=json.loads((installed/'_build_info.json').read_text());SDK=pathlib.Path(s['SHMEM_ROOT'])
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
assert s['revision']==s['native_revision']==REV and s['status']=='WHEEL_BUILT_INSTALLED_CPU_VERIFIED'
assert sha(pathlib.Path(s['wheel']))==s['wheel_sha256']=='76296fda375b7000d2063039ad3fb416b5aa362bcd4eb5ca930a2f5ab58eb480'
assert subprocess.check_output(['git','-C',str(src),'rev-parse','HEAD'],text=True).strip()==REV
assert not subprocess.check_output(['git','-C',str(src),'diff','HEAD','--name-only'],text=True)
assert sha(SDK/'deepep-sdk.json')=='5cd9d5fd6b8345d4464a2590c3ea829840d7f7ec28b633a52365d12978d5bcfb'
for name,digest in info['shmem_runtime'].items():assert sha(installed/'.libs'/name)==sha(SDK/'lib'/name)==digest
raw=subprocess.check_output(['bash','--noprofile','--norc','-c','source '+shlex.quote(str(R/'environment-installed.sh'))+' >/dev/null; env -0']);env=dict(x.split('=',1) for x in raw.decode().split(chr(0)) if '=' in x);env['TORCH_DEVICE_BACKEND_AUTOLOAD']='0'
assert not (R/'cpu-profile-capability-context-fixed.log').exists(),'Existing CPU continuation; inspect instead of replay'
def save():(R/'build-result.json').write_text(json.dumps(s,indent=2))
def run(phase,args):
 s['phase']=phase;save();p=subprocess.run(list(map(str,args)),env=env,capture_output=True,text=True,timeout=90);(R/(phase+'.log')).write_text(p.stdout+p.stderr);assert p.returncode==0,'CPU capability continuation failed; no build/device retry';return p.stdout
'''
post=(here/'smooth_stage_profile_identity_postbuild.py').read_text().replace('on_probe="from deep_ep._native', 'on_probe="import torch,torch_npu;assert not torch.npu.is_initialized();from deep_ep._native').replace("print('ON_SCHEMA4_CPU_PASS')", "assert not torch.npu.is_initialized();print('ON_SCHEMA4_CPU_PASS')").replace("run('cpu-profile-capability',", "run('cpu-profile-capability-context-fixed',")
code=prefix+post
h=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py');pre=list(h['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10']
p=subprocess.run(pre+['root@90.90.93.79','/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=150);pathlib.Path('smooth-profile-cpu-probe-resume.transport.log').write_text(p.stdout+p.stderr)
assert p.returncode==0,'CPU-only resume failed; no rebuild or device'
print(p.stdout.strip())
