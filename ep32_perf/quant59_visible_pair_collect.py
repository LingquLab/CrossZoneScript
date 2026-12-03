import pathlib,runpy,subprocess,json
REMOTE=r'''
import pathlib,json,subprocess,os,hashlib,shlex,csv,io,time,re,ctypes
BASE=pathlib.Path('/root/tilexr-build-validation/quant-mte-59ed61ed374a-pipe-v1')
ROOT=BASE/'pair8-12-pipe-v1';ROOT.mkdir(exist_ok=False)
G=pathlib.Path('/root/tilexr-build-validation/quant-mte-a482452e0d33-gates-v1')
s={'sha':'59ed61ed374a54e5c1921d191be8ad6e925ec18c','host':'90.90.93.81','cann_version':'9.3.0','devices':[8,12],'physical_devices':[8,12],'groups':[[8,9,10],[12,13,14,15]],'root':str(ROOT),'status':'PRECHECK','npu_workload_launched':False}
def save(): (ROOT/'result.json').write_text(json.dumps(s,indent=2))
prefix='set -eo pipefail\nsource /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null\nunset ASCEND_RT_VISIBLE_DEVICES\n'
def run(name,args,seconds=210,extra=''):
 s['stage']=name;s['last_command']=shlex.join(args);save()
 with (ROOT/(name+'.stdout')).open('wb') as out,(ROOT/(name+'.stderr')).open('wb') as err:
  p=subprocess.run(['/bin/bash','--noprofile','--norc','-c',prefix+extra+'exec '+shlex.join(args)],cwd=ROOT,stdout=out,stderr=err,timeout=seconds)
 text=(ROOT/(name+'.stdout')).read_text(errors='replace');error=(ROOT/(name+'.stderr')).read_text(errors='replace')
 return p.returncode,text,error
checker=G/'check_npu_status.py';cfg=ROOT/'env_list.json'
cfg.write_text(json.dumps({'version':1,'defaults':{'devices':[8,12],'probe_timeout_seconds':15},'environments':[{'name':'host81-groups2-3','ssh':'local'}]}))
def idle(name):
 p=subprocess.run(['/usr/bin/python3',str(checker),str(cfg),'--wait-timeout','120','--interval','5'],capture_output=True,text=True,timeout=135)
 (ROOT/(name+'.json')).write_text(p.stdout);s[name+'_exit']=p.returncode;save()
 assert p.returncode==0 and json.loads(p.stdout)['safe_to_use'],'Pair not confirmed idle'
try:
 old=json.loads((BASE/'result.json').read_text());assert old['build_exit']==0 and not old['experiment_launched']
 for a in old['artifacts']+[old['resolved_tile_comm']]:assert hashlib.sha256(pathlib.Path(a['path']).read_bytes()).hexdigest()==a['sha256']
 s['artifacts']=old['artifacts'];s['resolved_tile_comm']=old['resolved_tile_comm']
 binary=old['artifacts'][0]['path'];kernel=old['artifacts'][1]['path'];smooth=G/'smooth.fp32'
 assert hashlib.sha256(smooth.read_bytes()).hexdigest()==old['smooth_metadata']['sha256'];s['smooth_metadata']=old['smooth_metadata']
 idle('precheck')
 p=subprocess.run(['/usr/local/bin/npu-smi','info','-t','topo','-i','8'],capture_output=True,text=True,timeout=20)
 (ROOT/'topology.txt').write_text(p.stdout+p.stderr);assert p.returncode==0
 ls=p.stdout.splitlines();header=next(x for x in ls if 'NPU8' in x and 'NPU12' in x and not x.strip().startswith('NPU8'))
 labels=header.split();row=next(x.split() for x in ls if x.strip().startswith('NPU8 '));idx=labels.index('NPU12');link=row[idx+1]
 assert 'UB' in link;s['topology_8_12']=link
 probe=r"""
import ctypes,json
a=ctypes.CDLL('libascendcl.so');a.aclInit.argtypes=[ctypes.c_char_p];a.aclInit.restype=ctypes.c_int
out={'init':a.aclInit(None),'contexts':[],'peer':[],'mapping':[]};assert out['init']==0
create=a.aclrtCreateContext;create.argtypes=[ctypes.POINTER(ctypes.c_void_p),ctypes.c_int];create.restype=ctypes.c_int
contexts=[]
for d in [8,12]:
 f=a.aclrtGetPhyDevIdByLogicDevId;f.argtypes=[ctypes.c_int,ctypes.POINTER(ctypes.c_int)];x=ctypes.c_int(-1);rc=f(d,ctypes.byref(x));out['mapping'].append({'logical':d,'physical':x.value,'rc':rc});assert rc==0 and x.value==d
 c=ctypes.c_void_p();rc=create(ctypes.byref(c),d);out['contexts'].append({'device':d,'rc':rc});assert rc==0;contexts.append(c)
f=a.aclrtDeviceCanAccessPeer;f.argtypes=[ctypes.POINTER(ctypes.c_int),ctypes.c_int,ctypes.c_int];f.restype=ctypes.c_int
for x,y in [(8,12),(12,8)]:
 v=ctypes.c_int();rc=f(ctypes.byref(v),x,y);out['peer'].append({'sender':x,'receiver':y,'rc':rc,'capable':v.value});assert rc==0 and v.value==1
f=a.aclrtDestroyContext;f.argtypes=[ctypes.c_void_p]
out['cleanup']=[f(c) for c in contexts];out['finalize']=a.aclFinalize();print(json.dumps(out))
"""
 p=subprocess.run(['/bin/bash','--noprofile','--norc','-c',prefix+'/usr/bin/python3 -'],input=probe,capture_output=True,text=True,timeout=40)
 (ROOT/'peer-probe.log').write_text(p.stdout+p.stderr);assert p.returncode==0,'Peer gate failed';s['peer_gate']=json.loads(p.stdout)
 idle('pre_hccl')
 mpi='/usr/local/mpich-4.1.3';hccl='/usr/local/Ascend/cann-9.3.0/tools/hccl_test/bin/all_reduce_test'
 args=['timeout','--kill-after=10s','180s',mpi+'/bin/mpirun','-n','2',hccl,'-b','8K','-e','1M','-f','2','-d','fp32','-o','sum','-p','2','-a','aiv_only','-c','1']
 s['npu_workload_launched']=True
 rc,out,err=run('hccl-qualification-once',args,210,'export ASCEND_RT_VISIBLE_DEVICES=8,12\nexport PATH='+mpi+'/bin:$PATH\nexport LD_LIBRARY_PATH='+mpi+'/lib:'+mpi+'/lib64:${LD_LIBRARY_PATH:-}\n')
 checks=re.findall(r'^\s*(8192|16384|32768|65536|131072|262144|524288|1048576)\s*\|.*\|\s*(success)\s*$',out,re.M)
 s['hccl_qualification']={'exit':rc,'checks':checks,'command':s['last_command'],'binary_sha256':hashlib.sha256(pathlib.Path(hccl).read_bytes()).hexdigest(),'devices':[8,12]}
 assert rc==0 and len(checks)==8,'HCCL qualification did not pass all sizes';save()
 s['baselines']=[]
 for mode in ['mxfp8','int8']:
  idle('pre_baseline_'+mode)
  args=['timeout','--kill-after=10s','180s',binary,kernel,str(smooth),'8','12','--profile-'+mode]
  rc,out,err=run('baseline-'+mode,args)
  lines=[x for x in out.splitlines() if x.startswith(('mode,tokens,',mode+','))];rows=list(csv.DictReader(io.StringIO('\n'.join(lines))))
  s['baselines'].append({'mode':mode,'exit':rc,'csv':lines,'command':s['last_command']});save()
  assert rc==0 and len(rows)==1 and rows[0]['mode']==mode and rows[0]['tokens']=='128','Baseline correctness failed: '+err[-350:]
 idle('pre_profile_mxfp8')
 tool='/usr/local/Ascend/cann-9.3.0/tools/msopprof/bin/msopprof'
 args=['timeout','--kill-after=10s','300s',tool,'--aic-metrics=PipeTimeline','--kernel-name=tilexr_ep_quant_mte_ablation','--launch-count=1','--launch-skip-before-match=5','--warm-up=0','--replay-mode=application','--output='+str(ROOT/'mxfp8-raw'),binary,kernel,str(smooth),'8','12','--profile-mxfp8']
 rc,out,err=run('pipetimeline-mxfp8',args,330)
 s['mxfp8_profile']={'exit':rc,'command':s['last_command'],'tool_sha256':hashlib.sha256(pathlib.Path(tool).read_bytes()).hexdigest(),'tail':(err+'\n'+out).splitlines()[-12:]}
 s['profile_files']=[];s['schemas']=[]
 for f in sorted((ROOT/'mxfp8-raw').rglob('*')):
  if not f.is_file():continue
  if len(s['profile_files'])<65:s['profile_files'].append({'file':str(f.relative_to(ROOT)),'bytes':f.stat().st_size})
  if f.suffix=='.json' and f.stat().st_size<30000000 and len(s['schemas'])<10:
   try:
    obj=json.loads(f.read_text());events=obj.get('traceEvents',[]) if isinstance(obj,dict) else obj
    x={'file':str(f.relative_to(ROOT)),'type':type(obj).__name__}
    if isinstance(obj,dict):x['keys']=list(obj)[:12]
    if isinstance(events,list):x.update(count=len(events),examples=events[:2],names=list(dict.fromkeys(str(e.get('name','')) for e in events if isinstance(e,dict)))[:20])
    s['schemas'].append(x)
   except (ValueError,UnicodeError):pass
 idle('post_profile')
 s['status']='MXFP8_PROFILE_NEEDS_SCHEMA' if rc==0 else 'PROFILE_FAILED'
except Exception as e:s.update(status='STOPPED',error=type(e).__name__+': '+str(e)[:450])
save();brief=dict(s);brief.pop('smooth_metadata',None);print(json.dumps(brief))
'''
def main():
 m=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py')
 pre=list(m['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
 p=subprocess.run(pre+['root@90.90.93.81','/usr/bin/python3 -'],input=REMOTE,capture_output=True,text=True,timeout=1250)
 pathlib.Path('quant59-visible-pair.transport.log').write_text(p.stdout+p.stderr)
 assert p.returncode==0,'Interrupted: inspect pair8-12-pipe-v1/result.json before any retry'
 print(json.dumps(json.loads(p.stdout)))
if __name__=='__main__':main()
