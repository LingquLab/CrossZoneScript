import pathlib,runpy,subprocess,json
here=pathlib.Path(__file__).parent
h=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py')
pre=list(h['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
p=subprocess.run(pre+['root@90.90.93.79','/usr/bin/python3 -'],input=(here/'polish_seed1_evidence_remote.py').read_text(),capture_output=True,text=True,timeout=150)
pathlib.Path('polish-seed1-evidence.transport.log').write_text(p.stdout+p.stderr)
if p.stdout:
 o=json.loads(p.stdout.splitlines()[-1]);print(json.dumps(o,separators=(',',':')))
else:print(json.dumps({'remote_exit':p.returncode,'error_excerpt':p.stderr[-1000:]}))
assert p.returncode==0,'Read-only evidence incomplete; no device execution'
