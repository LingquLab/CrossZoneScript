import pathlib,json,subprocess,shlex,os
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-6b254ec584c3-host188-v1');D=R/'BS32';dest=D/'operator-loader-cann93';dest.mkdir(exist_ok=False)
clean={k:v for k,v in os.environ.items() if not k.startswith(('ASCEND_','HCCL_','GE_')) and k not in ['LD_LIBRARY_PATH','PYTHONPATH','PYTHONHOME']}
cann=pathlib.Path('/home/c00950756/CANN-9.3.0-B070/cann-9.3.0');assert (cann/'set_env.sh').is_file()
raw=subprocess.check_output(['bash','--noprofile','--norc','-c','source '+shlex.quote(str(cann/'set_env.sh'))+' >/dev/null\nenv -0'],env=clean);env=dict(x.split('=',1) for x in raw.decode().split('\0') if '=' in x);env.update(OMP_NUM_THREADS='1',MKL_NUM_THREADS='1',ASCEND_PROF_SK_ON='0',ASCEND_LAUNCH_BLOCKING='0')
assert '9.2.T101' not in env.get('LD_LIBRARY_PATH','')
build=json.loads((R/'build-result.json').read_text())
def idle(label):
 p=subprocess.run(['/usr/bin/python3',str(R/'check_npu_status.py'),str(R/'env_list.json'),'--wait-timeout','30','--interval','5'],capture_output=True,text=True,timeout=45);(dest/(label+'.json')).write_text(p.stdout);assert p.returncode==0 and json.loads(p.stdout)['safe_to_use'],'Device occupancy unknown or busy'
idle('pre-idle')
code="""import torch,torch_npu,json,pathlib,os
out={'pid':os.getpid(),'device':0,'operations':[]};torch.npu.set_device(0)
for name,fn in [('arange',lambda:torch.arange(1,9,dtype=torch.float32,device='npu')),('cast',lambda:torch.tensor([1,2,3],dtype=torch.int64,device='npu').to(torch.int32))]:
 try:
  v=fn();torch.npu.synchronize();out['operations'].append({'name':name,'status':'PASS','values':v.cpu().tolist()})
 except Exception as e:out['operations'].append({'name':name,'status':'FAIL','error':str(e)[:700]})
paths=sorted(set(x.split()[-1] for x in pathlib.Path('/proc/self/maps').read_text().splitlines() if len(x.split())>=6))
out['loaded_libraries']=[x for x in paths if any(n in x for n in ['libopapi','libnnopbase','libophost','libcust_op','libopsproto'])];out['old_cann_mappings']=[x for x in paths if 'cann-9.2.T101' in x]
print(json.dumps(out))
"""
p=subprocess.run([build['python'],'-c',code],capture_output=True,text=True,env=env,cwd=R,timeout=90);(dest/'stdout').write_text(p.stdout);(dest/'stderr').write_text(p.stderr);idle('post-idle')
assert p.returncode==0,'Minimal probe process failed; inspect saved logs'
o=json.loads(p.stdout.splitlines()[-1]);(dest/'result.json').write_text(json.dumps(o,indent=2));o['loaded_libraries']=o['loaded_libraries'][:6];assert not o['old_cann_mappings'],'Mixed CANN process; not qualified'
for x in o['operations']:x['error']=x.get('error','')[:280]
o.update(status='OPERATOR_LOADER_DIAGNOSTIC_ONLY',no_dispatch_kernel=True,post_idle=True,evidence=str(dest));s=json.dumps(o,separators=(',',':'));assert len(s.encode())<3500;print(s)
