import pathlib,runpy,subprocess,json,concurrent.futures
here=pathlib.Path(__file__).parent;h=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py')
def query(host):
 pre=list(h['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('env-'+host.rsplit('.',1)[-1]+'-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10'];code='HOST='+repr(host)+'\n'+(here/'polish81_env_inventory_remote.py').read_text();p=subprocess.run(pre+['root@'+host,'/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=420);pathlib.Path('polish81-env-source-'+host+'.transport.log').write_text(p.stdout+p.stderr)
 if p.returncode:return {'host':host,'exit':p.returncode,'error':p.stderr[-800:]}
 r=json.loads(p.stdout.splitlines()[-1]);pathlib.Path('polish81-env-source-'+host+'.json').write_text(json.dumps(r,indent=2));return r
with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:rs=list(pool.map(query,['90.90.93.81','90.90.93.79','90.90.93.188']))
# Complete inventories remain local; select bounded actionable identities.
for r in rs:
 for c in r.get('cann_candidates',[]):c.pop('top_entries',None)
 for py in r.get('python_candidates',[]):
  if isinstance(py.get('detail'),dict) and py['detail'].get('version','').startswith('3.11'):continue
  py.pop('binary',None)
 r['python_candidate_count']=len(r.get('python_candidates',[]))
 r['python_candidates']=[p for p in r.get('python_candidates',[]) if isinstance(p.get('detail'),dict) and p['detail'].get('version','').startswith('3.11')][:8]
 r['cann_candidates']=r.get('cann_candidates',[])[:3]
 r['package_artifacts']=r.get('package_artifacts',[])[:12]
print(json.dumps({'stage':'READ_ONLY_INVENTORY','no_device_query':True,'hosts':rs},separators=(',',':')))
assert all('exit' not in r for r in rs),'Inventory incomplete; no install/device executed'
