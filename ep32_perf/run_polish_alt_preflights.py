import pathlib,runpy,subprocess,json,concurrent.futures
here=pathlib.Path(__file__).parent
h=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py')
def probe(host):
 pre=list(h['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('alt-'+host.rsplit('.',1)[-1]+'-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
 code='HOST='+repr(host)+'\n'+(here/'polish_alt_preflight_remote.py').read_text();p=subprocess.run(pre+['root@'+host,'/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=350)
 pathlib.Path('polish-alt-'+host+'.transport.log').write_text(p.stdout+p.stderr)
 if p.returncode:return dict(host=host,transport_exit=p.returncode,error=p.stderr[-500:])
 r=json.loads(p.stdout.splitlines()[-1]);pathlib.Path('polish-alt-'+host+'.result.json').write_text(json.dumps(r,indent=2));return r
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(probe,['90.90.93.81','90.90.93.188']))
print(json.dumps({'read_only':True,'no_device_launch':True,'hosts':results},separators=(',',':')))
assert all('transport_exit' not in r for r in results),'A host preflight transport failed; no device task launched'
