import pathlib,runpy,subprocess,json,hashlib,shutil
here=pathlib.Path(__file__).parent;h=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py')
def pre(host):return list(h['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('env-'+host.rsplit('.',1)[-1]+'-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
archive=pathlib.Path('polish81-original-cann.tar.gz');assert not archive.exists(),'Existing transfer must be inspected';assert shutil.disk_usage('.').free>35000000000,'Insufficient green-local space for bounded original toolkit transfer'
with archive.open('wb') as f:p=subprocess.run(pre('90.90.93.79')+['root@90.90.93.79','/usr/bin/python3 -'],input=(here/'polish81_cann_snapshot.py').read_bytes(),stdout=f,stderr=subprocess.PIPE,timeout=2400)
assert p.returncode==0,'Original toolkit snapshot failed; target untouched: '+p.stderr.decode(errors='replace')[-350:]
hash=hashlib.sha256()
with archive.open('rb') as f:
 for data in iter(lambda:f.read(1048576),b''):hash.update(data)
digest=hash.hexdigest();pathlib.Path('polish81-cann-transport.json').write_text(json.dumps(dict(archive=str(archive.resolve()),bytes=archive.stat().st_size,sha256=digest),indent=2))
# Stream exact compressed original archive into an exclusive target file; no base64 expansion.
cmd="umask 077; set -C; cat > /root/deepep-build-validation/polish-host81-frozenA-env-v1/cann-frozenA.tar.gz"
with archive.open('rb') as f:p=subprocess.run(pre('90.90.93.81')+['root@90.90.93.81',cmd],stdin=f,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=2400)
assert p.returncode==0,'Exclusive toolkit transfer failed; inspect partial state, do not retry: '+p.stderr.decode(errors='replace')[-250:]
code='ARCHIVE_SHA='+repr(digest)+'\n'+(here/'polish81_cann_cpu_prepare.py').read_text();p=subprocess.run(pre('90.90.93.81')+['root@90.90.93.81','/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=2400);pathlib.Path('polish81-cann-cpu.transport.log').write_text(p.stdout+p.stderr)
if p.stdout:print(json.dumps(json.loads(p.stdout.splitlines()[-1]),separators=(',',':')))
else:print(json.dumps(dict(status='CANN_CPU_TRANSPORT_FAILED',error=p.stderr[-500:])))
assert p.returncode==0,'CANN/CPU preparation stopped; no device launch or blind retry'
