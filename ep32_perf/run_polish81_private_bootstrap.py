"""Private reversible bootstrap; no device work and no toolkit replacement."""
import pathlib,runpy,subprocess,json,tempfile,hashlib,base64
h=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py')
def pre(host):return list(h['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('env-'+host.rsplit('.',1)[-1]+'-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
here=pathlib.Path(__file__).parent
# Source-side bounded package export: no devices, no build, verified originals only.
code=(here/'polish81_bootstrap_source.py').read_text()
with pathlib.Path('polish81-verified-inputs.tar').open('wb') as f:
 p=subprocess.run(pre('90.90.93.79')+['root@90.90.93.79','/usr/bin/python3 -'],input=code.encode(),stdout=f,stderr=subprocess.PIPE,timeout=180)
assert p.returncode==0,'Source artifact packaging failed; no target install: '+p.stderr.decode(errors='replace')[-400:]
archive=pathlib.Path('polish81-verified-inputs.tar');assert archive.stat().st_size<100000000
payload=archive.read_bytes();digest=hashlib.sha256(payload).hexdigest()
code='ARCHIVE_SHA='+repr(digest)+'\nARCHIVE_BYTES=__import__("base64").b64decode('+repr(base64.b64encode(payload).decode())+')\n'+(here/'polish81_bootstrap_target.py').read_text()
p=subprocess.run(pre('90.90.93.81')+['root@90.90.93.81','/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=240)
pathlib.Path('polish81-bootstrap.transport.log').write_text(p.stdout+p.stderr)
if p.stdout:
 o=json.loads(p.stdout.splitlines()[-1]);print(json.dumps(o,separators=(',',':')))
else:print(json.dumps({'status':'BOOTSTRAP_TRANSPORT_FAILED','error':p.stderr[-600:]}))
assert p.returncode==0,'Private bootstrap stopped; inspect saved state, do not repeat or rebuild'
