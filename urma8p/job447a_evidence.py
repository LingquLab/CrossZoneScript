# 只读复核对照试验和六档测试，检查本次测试的运行时错误类别。
from job447a_port_measure import ssh,subprocess,json,revision
code=r'''import json,re,socket,statistics
from pathlib import Path
assert socket.gethostname()=='hyperinstance-q5fbm-00004'
assert Path('/proc/sys/kernel/random/boot_id').read_text().strip()=='bc07163e-8f78-4e9f-98cc-e064de5c2183'
base=Path('/home/ma-user/modelarts/user-job-dir/clock/urma8p-5f16f81befb3')
for case in ['wrap-400','wrap-420','wrap-430','wrap-950','wrap-2400','wrap-4000','path-f','path-f6','path-f2','path-b8']:
 d=base/('smoke-'+str((33554432*7//15)*4 if case=='path-f' else 134217728)+'-j447-'+case)
 f=d/'summary.json'
 if not f.exists():
  print(json.dumps(dict(case=case,summary=False,started=d.exists())));continue
 a=json.loads(f.read_text())
 assert a['revision']=='5f16f81befb34e08111852e2a9532929a0f0db4b'
 rates=[v['remote_payload_GBps'] for x in a['ranks'] for v in x['records'] if 'remote_payload_GBps' in v]
 counts={};files=0
 for p in sorted((d/'plog').rglob('*.log'))[:24]:
  if p.is_symlink() or not p.is_file():continue
  files+=1
  with p.open('rb') as s:
   s.seek(max(0,p.stat().st_size-131072))
   for line in s.read().decode(errors='replace').splitlines():
    if '[ERROR]' not in line and '[EXCEPTION]' not in line:continue
    key=next((kw for kw in ('cq','timeout','link down','udma','sq','device error') if kw in line.lower()),'other')
    counts[key]=counts.get(key,0)+1
 print(json.dumps(dict(case=case,weights=a['weights'],batch=a['payload_batch'],validated=sum(x['validated'] for x in a['ranks']),median=statistics.median(rates) if len(rates)==8 else None,errors=re.findall(r'rank=[0-9]+ FAIL device status [a-z0-9= -]+',json.dumps(a['errors']))[:3],logs_checked=files,error_categories=counts)))
'''
r=subprocess.run(ssh+['python3 -'],input=code,capture_output=True,text=True,timeout=80)
assert r.returncode==0,r.stderr[-350:]
rows=[json.loads(l) for l in r.stdout.splitlines() if l.startswith('{"case":')]
assert len(rows)==10
print(json.dumps(dict(revision=revision,stage='path_and_runtime_evidence',rows=rows)))
