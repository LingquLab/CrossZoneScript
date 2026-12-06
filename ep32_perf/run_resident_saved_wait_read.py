import pathlib,runpy,subprocess,json
h=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py')
pre=list(h['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10']
code=(pathlib.Path(__file__).parent/'resident_saved_wait_read_remote.py').read_text()
r=subprocess.run(pre+['root@90.90.93.79','/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=90)
pathlib.Path('resident-saved-wait-read.transport.log').write_text(r.stdout+r.stderr)
assert r.returncode==0,'Saved wait read failed; no replay'
v=json.loads(r.stdout.splitlines()[-1]);pathlib.Path('resident-saved-wait-full.json').write_text(json.dumps(v,indent=2))
assert len(json.dumps(v).encode())<22000,'Compact evidence exceeds limit'
print(json.dumps(v,separators=(',',':')))
