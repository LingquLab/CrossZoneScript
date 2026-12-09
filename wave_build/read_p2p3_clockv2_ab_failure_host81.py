"""Inspect failed A/B setup without building or launching any device work."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
CODE=r'''
import hashlib,json,os
from pathlib import Path
parent=Path('/root/deepep-build-validation/ep16-wave-p2p3-clockv2-ab-host81-bs256-v1')
report=dict(read_only=True,device_launch=False,test_reexecuted=False)
p=parent/'ab-receipt.json'
report['ab_state']=json.loads(p.read_text()) if p.is_file() else None
report['variants']=[]
for label,build in [('p2','ep16-wave-p2-clockv2-build-af83277-host81-v1'),('p3','ep16-wave-p3-clockv2-build-b9eaad1-host81-v1')]:
 b=Path('/root/deepep-build-validation')/build
 prep=b/'prepare-receipt.json';cfg=b/'config.json'
 row=dict(variant=label,build_exists=b.exists())
 if prep.is_file():
  d=json.loads(prep.read_text());row.update(build_status=d.get('status'),revision=d.get('revision'),plan_abi=d.get('plan_abi'),sdk=d.get('sdk'))
  if d.get('sdk'):row['sdk_lib_sha256']=hashlib.sha256((Path(d['sdk'])/'lib/libshmem.so').read_bytes()).hexdigest()
  tests=Path(d['harness']).parents[1]
  row['harness_hashes']={f:hashlib.sha256((tests/f).read_bytes()).hexdigest() for f in ['ubx/test_combine.py','ubx/wave_combine_fixture.py','elastic/test_ep_low_latency.py']}
 if cfg.is_file():row['cann']=json.loads(cfg.read_text()).get('cann')
 for suffix in ['stdout','stderr']:
  f=parent/(label+'-provenance.'+suffix+'.log')
  if f.is_file():
   text=f.read_text(errors='replace');row[suffix+'_bytes']=len(text.encode())
   if suffix=='stdout':
    try:row['native']=json.loads(text)
    except ValueError:row['native_json_valid']=False
   else:row['first_errors']=[line[:250] for line in text.splitlines() if any(s in line for s in ['AssertionError','ImportError','RuntimeError','OSError'])][:2]
 case=parent/label/'benchmark-receipt.json'
 if case.is_file():
  d=json.loads(case.read_text());row['benchmark']={k:d.get(k) for k in ['status','phase','device_launch','active']}
  a=d.get('active');row['process_exists']=bool(a and Path('/proc/'+str(a.get('pid'))).exists())
 report['variants'].append(row)
# Limit repeated provenance; retain the full evidence only on the host.
if report['ab_state']:
 s=report['ab_state'];report['ab_state']={k:s.get(k) for k in ['status','phase','error_type']};report['ab_state']['provenance_variants']=list(s.get('provenance',{}));report['ab_state']['case_variants']=list(s.get('cases',{}))
text=json.dumps(report,separators=(',',':'));assert len(text.encode())<=4096
print(text)
'''
q=subprocess.run([*find_ssh('90.90.93.81'),'python3 -'],input=CODE,capture_output=True,text=True,timeout=90)
Path('ab-failure-read.stdout.log').write_text(q.stdout);Path('ab-failure-read.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Read-only setup diagnosis failed; preserve local logs'
assert len(q.stdout.encode())<=4096
print(q.stdout.strip())
