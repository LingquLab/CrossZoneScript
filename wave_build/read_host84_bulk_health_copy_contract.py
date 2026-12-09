"""Read device visibility and matching installed DataCopy declaration; no kernel launch."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
CODE=r'''
import json,re,subprocess,time
from pathlib import Path
build=Path('/root/deepep-build-validation/ep16-ready16-sdk-w16-3e6632c-build-v1');cfg=json.loads((build/'config.json').read_text());root=build/'ready-bulk-publish-ab-v2'
checks=[]
for device in (1,6):
 try:
  q=subprocess.run(['npu-smi','info','-t','health','-i',str(device)],capture_output=True,text=True,timeout=15)
  relevant=[line.strip()[:180] for line in q.stdout.splitlines() if re.search(r'health|fault|error|NPU ID',line,re.I)]
  checks.append(dict(device=device,exit_code=q.returncode,health_lines=relevant[:5]))
 except subprocess.TimeoutExpired:checks.append(dict(device=device,status='QUERY_TIMEOUT'))
q=subprocess.run(['python3','-c',CHECKER,'-'],input=json.dumps(dict(version=1,defaults=dict(devices=list(range(16))),environments=[dict(name='90.90.93.84',ssh='local')])),capture_output=True,text=True,timeout=45)
assert q.returncode in (0,1,3);view=json.loads(q.stdout)['environments'][0]
# Return declaration snippets only, bounded to fewer than 10 source lines in total.
cann=Path(cfg['cann']);matches=[];deadline=time.monotonic()+15
for base in (cann/'include',cann/'aarch64-linux/ascendc/include',cann/'compiler/tikcpp'):
 if not base.exists():continue
 for path in base.rglob('kernel_operator_data_copy_intf.h'):
  if time.monotonic()>deadline:break
  lines=path.read_text(errors='replace').splitlines()
  for i,line in enumerate(lines):
   if 'const GlobalTensor<T>& dst' in line and i+3<len(lines):
    excerpt=' '.join(lines[max(0,i-1):i+4])
    if 'const LocalTensor<T>& src' in excerpt and 'DataCopyParams' in excerpt and 'DataCopyPad' not in excerpt:
     matches.append(dict(file=str(path),line=i+1,signature=excerpt[:600]));break
  if matches:break
 if matches:break
receipt=json.loads((root/'bulk-build/prepare-receipt.json').read_text())
result=dict(read_only=True,device_launch=False,test_reexecuted=False,device_health=checks,occupancy=dict(status=view['status'],busy_or_unknown=[d['id'] for d in view['devices'] if d['state']!='idle']),copy_contract=matches[:1],candidate_prepared=receipt['status'],candidate_header_sha256=receipt['runtimes']['wave'].get('diagnostic_header_sha256'),cann_checks=receipt.get('checks'))
s=json.dumps(result,separators=(',',':'));assert len(s.encode())<=4096;print(s)
'''
ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
q=subprocess.run([*ssh,'python3 -'],input='CHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\n'+CODE,capture_output=True,text=True,timeout=140)
Path('bulk-health-contract-read.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Read-only health/contract check failed; inspect green-local stderr'
assert len(q.stdout.encode())<=4096;print(q.stdout.strip())
