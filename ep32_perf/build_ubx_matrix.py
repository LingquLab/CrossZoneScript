"""Build only missing pinned UBX artifacts; preserve existing receipts."""
import pathlib,json,subprocess,runpy,shlex,hashlib,concurrent.futures
HERE=pathlib.Path(__file__).resolve().parent
SPECS=[('dcd','dcd2752567d0b6611ce43ba4802f639b2f3b4b82'),('2609','2609f150a05239855738bdce48bc07e73ba44c64'),('807','807f9349393606511390db7a35f004517ab34116'),('2dac','2dac8205db33a5c8dec778db4982f041ad429014'),('o3','c75ae855dbb2673572a739ca61ee65b5e24d6bbb'),('o4','8ca2a2b72fa6af55b5acc6848ea24bcd09eb2449'),('o5','be6ce6c41ef1bff5d8388cd0b6bbd5fae4ae6e11'),('cq_tail','8645a0d92879cd0dd6b846060c8521c4d05884b9')]
ROOT='/root/deepep-build-validation/'
REUSE86={'2609':ROOT+'cann93-native-opt-three-b60180fa95c0/2609','807':ROOT+'cann93-native-opt-three-b60180fa95c0/807','2dac':ROOT+'cann93-native-opt-three-b60180fa95c0/2dac','o3':ROOT+'cann93-o3-46953846c5a3/o3','o4':ROOT+'cann93-o4-2882bc9c5e74/o4','o5':ROOT+'cann93-o1o5-2bfbec4aa7b9/o1o5','cq_tail':ROOT+'cann93-cq_tail-fbc58bea23db/cq_tail'}
CHECK=r'''
import pathlib,json,hashlib,subprocess
p=pathlib.Path(ROOT);d=json.loads((p/'build-result.json').read_text());assert d['revision']==REV and d['status'] in ['BASELINE807_CPU_BUILD_PASS','FRESH_CANN93_NATIVE_RUNTIME_CPU_PASS','MATRIX_CPU_BUILD_PASS']
w=list((p/'wheels').glob('*.whl'));assert len(w)==1 and hashlib.sha256(w[0].read_bytes()).hexdigest()==d['wheel_sha256']
assert subprocess.check_output(['git','-C',str(p/'source'),'rev-parse','HEAD'],text=True).strip()==REV
print(json.dumps({'status':'VERIFIED_REUSE','root':str(p),'revision':REV,'wheel_sha256':d['wheel_sha256'],'python':d['python'],'SHMEM_ROOT':d['SHMEM_ROOT']}))
'''
def main():
 state=pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829');m=runpy.run_path(str(state/'productfa10-performance-driver.py'));pre=list(m['PRE'])+['-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
 work=pathlib.Path('ubx-matrix-build-v1');work.mkdir();repo=work/'repo.git';template=runpy.run_path(str(HERE/'build_roce_pair.py'),run_name='matrix_template')['REMOTE']
 def git(args):
  r=subprocess.run(['git']+list(map(str,args)),capture_output=True,timeout=240)
  with (work/'git.log').open('ab') as f:f.write(r.stdout+r.stderr)
  assert r.returncode==0
  return r.stdout.decode().strip()
 git(['init','--bare',repo]);rows=[]
 for label,rev in SPECS:
  reuse={'90.90.93.81':ROOT+'baseline807-host81-6473-v1' if label=='807' else None,'90.90.93.86':REUSE86.get(label)}
  git(['--git-dir',repo,'fetch','https://github.com/qizhiliu0639/DeepEP.git',rev]);assert git(['--git-dir',repo,'rev-parse','FETCH_HEAD'])==rev
  git(['--git-dir',repo,'update-ref','refs/heads/'+label,rev]);bundle=work/(label+'.bundle');git(['--git-dir',repo,'bundle','create',bundle.resolve(),'refs/heads/'+label]);git(['--git-dir',repo,'bundle','verify',bundle.resolve()]);data=bundle.read_bytes();sha=hashlib.sha256(data).hexdigest()
  def one(h):
   try:
    if reuse[h]:
     code='ROOT='+repr(reuse[h])+'\nREV='+repr(rev)+'\n'+CHECK
     r=subprocess.run(pre+['root@'+h,'python3 -'],input=code,capture_output=True,text=True,timeout=60);assert r.returncode==0
     result=json.loads(r.stdout.strip().splitlines()[-1])
    else:
     if h.endswith('.81'):seed=ROOT+'baseline807-host81-6473-v1/source';sdk=seed+'/third-party/shmem/install/shmem';py='/home/test_d_c_tyf/DeepEP-LL/.venv-ll-rdma/bin/python'
     else:seed=ROOT+'cann93-native-opt-three-b60180fa95c0/807/source';sdk=ROOT+'cann93-all-source-5ce4548d/source/third-party/shmem/install/shmem';py=ROOT+'cann93-native-opt-three-b60180fa95c0/807/runtime/env/bin/python'
     remote=template.replace('roce730-pair6473-v1','ubxmatrix-'+label+'-6473-v1').replace('ROCE730_CPU_BUILD_PASS','MATRIX_CPU_BUILD_PASS')
     code=''.join(k+'='+repr(v)+'\n' for k,v in dict(SHA=sha,REV=rev,SEED=seed,SDK=sdk,PY=py).items())+remote
     r=subprocess.run(pre+['root@'+h,'python3 -c '+shlex.quote(code)],input=data,capture_output=True,timeout=2400);(work/(label+'-'+h+'.log')).write_bytes(r.stdout+r.stderr);assert r.returncode==0
     result=json.loads(r.stdout.decode().strip().splitlines()[-1])
    return {'label':label,'host':h,'result':result}
   except Exception as e:return {'label':label,'host':h,'result':{'status':'RECOVERY_REQUIRED','error_type':type(e).__name__,'replay_allowed':False}}
  with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rows+=list(pool.map(one,['90.90.93.81','90.90.93.86']))
  (work/'results.json').write_text(json.dumps(rows,indent=2));pathlib.Path('ubx-matrix-build-status.json').write_text(json.dumps({'last_label':label,'results':rows}))
 print(json.dumps({'build_results':rows,'device_launch':False}));assert all(x['result']['status'] in ['VERIFIED_REUSE','MATRIX_CPU_BUILD_PASS'] for x in rows)
if __name__=='__main__':main()
