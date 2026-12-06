"""One authorized seed-aware round: BS32 -> BS64 -> BS128, no rebuild/retry."""
import argparse,json,pathlib,runpy,subprocess

def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',required=True);a=p.parse_args()
 round_id=int(json.loads(pathlib.Path(a.args_file).read_text())['round']);assert round_id in (1,2)
 here=pathlib.Path(__file__).parent
 old='/root/deepep-build-validation/zero-polish-bs32-64-128-host79-20261205-v1'
 base='/root/deepep-build-validation/zero-polish-noprof-seeds12-host79-20261206-attempt2-v1'
 matrix=base+'/round-'+str(round_id)
 remote=(here/'ep16_79_polish_noprof_matrix_remote.py').read_text()
 assert remote.count(old)==1
 remote=remote.replace(old,matrix)
 assert remote.count("'--seed','0'")==1
 remote=remote.replace("'--seed','0'", "'--seed',str(SEED)").replace('zero_polish_input_audit.py','polish_noprof_input_audit.py')
 remote=remote.replace("run={'B':B,", "run={'seed':SEED,'B':B,")
 remote=remote.replace("sha=lambda p:", "assert b['wheel_sha256']=='6d3b3eec51719bf6bb195fb6d88b8f6ddf117bfdf7b0e4057867c1a022a0f1e3'\nsha=lambda p:")
 h=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py')
 pre=list(h['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
 # Reuse the exact frozen values/helper bytes in the original official runner.
 import ast
 tree=ast.parse((here/'run_ep16_79_zero_polish_matrix.py').read_text())
 main_fn=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='main')
 assignment=next(n for n in main_fn.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='values' for t in n.targets))
 results=[]
 for batch in (32,64,128):
  ns={'batch':batch,'here':here};exec(compile(ast.Module(body=[assignment],type_ignores=[]),'<original frozen runner values>','exec'),ns)
  values=ns['values'];values['SEED']=round_id
  del values['AUDIT_HELPERS']['zero_polish_input_audit.py']
  values['AUDIT_HELPERS']['polish_noprof_input_audit.py']=(here/'resources/polish_noprof_input_audit.py').read_bytes()
  values['CONCURRENT_BUILD_POLICY']='User authorized new independent unprofiled seeds1/2 Zero-Polish rounds, serial BS32/64/128; round/seed '+str(round_id)+'; original frozen A SDK and REF OFF wheel, independent per-group JIT/input audit; no concurrent host79 build/device diagnostic; unchanged fit, validation and graph parameters'
  gate="""import pathlib,json,os
old=pathlib.Path('/root/deepep-build-validation/zero-polish-seeds123-host79-20261205-v1/round-1/group-BS128/dispatch-state.json')
prior_old=json.loads(old.read_text());assert prior_old['status']=='STOPPED' and prior_old['runs'][0]['post_idle'] is True,'Previous profiled seed1 STOPPED queue not released'
for proc in pathlib.Path('/proc').iterdir():
 if not proc.name.isdigit() or int(proc.name)==os.getpid():continue
 try:cmd=(proc/'cmdline').read_bytes().replace(b'\\0',b' ').decode(errors='replace')
 except OSError:continue
 assert 'zero-polish-seeds123-host79-20261205-v1' not in cmd,'Old repeat task still owned/in flight'
"""
  gate+="""old_unprofiled=pathlib.Path('/root/deepep-build-validation/zero-polish-noprof-seeds12-host79-20261205-v1/round-1/group-BS32')
assert old_unprofiled.exists() and not (old_unprofiled/'dispatch-state.json').exists() and not (old_unprofiled/'BS32/process.stdout').exists(),'Old resource-gated attempt has execution evidence; inspect before continuation'
for proc in pathlib.Path('/proc').iterdir():
 if not proc.name.isdigit() or int(proc.name)==os.getpid():continue
 try:cmd=(proc/'cmdline').read_bytes().replace(bytes([0]),b' ').decode(errors='replace')
 except OSError:continue
 assert 'zero-polish-noprof-seeds12-host79-20261205-v1' not in cmd,'Old unprofiled task still in flight'
"""
  if round_id>1:
   prior=base+'/round-'+str(round_id-1)+'/group-BS128/dispatch-state.json'
   gate+='import pathlib,json\nprior=json.loads(pathlib.Path('+repr(prior)+').read_text());assert prior["status"]=="PASS" and prior["runs"][0]["post_idle"] is True,"Previous repeat round incomplete"\n'
  code=''.join(k+'='+repr(v)+'\n' for k,v in values.items())+gate+remote
  r=subprocess.run(pre+['root@90.90.93.79','/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=1550)
  stem='polish-noprof-attempt2-seed-round'+str(round_id)+'-BS'+str(batch)
  pathlib.Path(stem+'.transport.log').write_text(r.stdout+r.stderr)
  result=json.loads(r.stdout.splitlines()[-1]) if r.stdout else {'status':'NO_RESULT','transport_exit':r.returncode}
  pathlib.Path(stem+'.result.json').write_text(json.dumps(result,indent=2))
  run=result.get('run',{});results.append({'seed':round_id,'B':batch,'status':result.get('status'),'root':result.get('run_root'),'profiling':run.get('profiling'),'measurement':run.get('measurement'),'statistics':run.get('statistics'),'correctness':run.get('correctness'),'clock_acceptance':run.get('clock_acceptance'),'post_idle':run.get('post_idle'),'wheel_sha256':run.get('wheel_sha256'),'logical_sha256':run.get('logical_sha256'),'route_sha256':run.get('route_sha256'),'output':run.get('output'),'first_errors':run.get('first_errors'),'error':run.get('error')})
  if r.returncode!=0 or run.get('status')!='PASS':
   print(json.dumps({'round':round_id,'seed':round_id,'status':'STOPPED','revision':'468f7adcc4b51b3183830ff9824d810820cc5d9e','results':results},separators=(',',':')));raise SystemExit(1)
 print(json.dumps({'round':round_id,'seed':round_id,'status':'ROUND_PASS','revision':'468f7adcc4b51b3183830ff9824d810820cc5d9e','results':results},separators=(',',':')))
if __name__=='__main__':main()
