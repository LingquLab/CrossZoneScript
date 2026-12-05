"""One authorized repeat round: BS32 -> BS64 -> BS128, no rebuild/retry."""
import argparse,json,pathlib,runpy,subprocess

def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',required=True);a=p.parse_args()
 round_id=int(json.loads(pathlib.Path(a.args_file).read_text())['round']);assert round_id in (1,2,3)
 here=pathlib.Path(__file__).parent
 old='/root/deepep-build-validation/s2b-zero-bs32-64-128-host79-20261205-v1'
 base='/root/deepep-build-validation/s2b-zero-repeat3-host79-20261205-v1'
 matrix=base+'/round-'+str(round_id)
 remote=(here/'ep16_79_s2b_zero_matrix_remote.py').read_text()
 assert remote.count(old)==1
 remote=remote.replace(old,matrix)
 h=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py')
 pre=list(h['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
 # Reuse the exact frozen values/helper bytes in the original official runner.
 import ast
 tree=ast.parse((here/'run_ep16_79_s2b_zero_matrix.py').read_text())
 main_fn=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='main')
 assignment=next(n for n in main_fn.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='values' for t in n.targets))
 results=[]
 for batch in (32,64,128):
  ns={'batch':batch,'here':here};exec(compile(ast.Module(body=[assignment],type_ignores=[]),'<original frozen runner values>','exec'),ns)
  values=ns['values'];values['CONCURRENT_BUILD_POLICY']='User authorized three additional Zero baseline rounds, serial BS32/64/128; round '+str(round_id)+'; original frozen A SDK and REF OFF wheel, independent per-group JIT/input audit; no concurrent host79 build/device diagnostic; unchanged fit, validation and graph parameters'
  gate=''
  if round_id>1:
   prior=base+'/round-'+str(round_id-1)+'/group-BS128/dispatch-state.json'
   gate='import pathlib,json\nprior=json.loads(pathlib.Path('+repr(prior)+').read_text());assert prior["status"]=="PASS" and prior["runs"][0]["post_idle"] is True,"Previous repeat round incomplete"\n'
  code=''.join(k+'='+repr(v)+'\n' for k,v in values.items())+gate+remote
  r=subprocess.run(pre+['root@90.90.93.79','/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=1550)
  stem='zero-repeat-round'+str(round_id)+'-BS'+str(batch)
  pathlib.Path(stem+'.transport.log').write_text(r.stdout+r.stderr)
  result=json.loads(r.stdout.splitlines()[-1]) if r.stdout else {'status':'NO_RESULT','transport_exit':r.returncode}
  pathlib.Path(stem+'.result.json').write_text(json.dumps(result,indent=2))
  run=result.get('run',{});results.append({'B':batch,'status':result.get('status'),'root':result.get('run_root'),'statistics':run.get('statistics'),'correctness':run.get('correctness'),'clock_acceptance':run.get('clock_acceptance'),'post_idle':run.get('post_idle'),'wheel_sha256':run.get('wheel_sha256'),'logical_sha256':run.get('logical_sha256'),'route_sha256':run.get('route_sha256'),'output':run.get('output'),'first_errors':run.get('first_errors'),'error':run.get('error')})
  if r.returncode!=0 or run.get('status')!='PASS':
   print(json.dumps({'round':round_id,'status':'STOPPED','revision':'f725dd93f3005b3a0a4ce14b3abe6e6595a38aa1','results':results},separators=(',',':')));raise SystemExit(1)
 print(json.dumps({'round':round_id,'status':'ROUND_PASS','revision':'f725dd93f3005b3a0a4ce14b3abe6e6595a38aa1','results':results},separators=(',',':')))
if __name__=='__main__':main()
