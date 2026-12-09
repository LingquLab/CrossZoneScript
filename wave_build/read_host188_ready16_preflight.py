"""Read host188 admission and existing build provenance; no device launch."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
CODE=r'''
import concurrent.futures,json,re,subprocess
from pathlib import Path
q=subprocess.run(['python3','-c',CHECKER,'-'],input=json.dumps(dict(version=1,defaults=dict(devices=list(range(16))),environments=[dict(name='90.90.93.188',ssh='local')])),capture_output=True,text=True,timeout=50)
assert q.returncode in (0,1,3);view=json.loads(q.stdout)['environments'][0]
def health(device):
 try:
  p=subprocess.run(['npu-smi','info','-t','health','-i',str(device)],capture_output=True,text=True,timeout=15)
  status=re.search(r'Health Status\s*:\s*(\S+)',p.stdout)
  return dict(device=device,status=status.group(1) if status and p.returncode==0 else 'indeterminate')
 except subprocess.TimeoutExpired:return dict(device=device,status='QUERY_TIMEOUT')
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:health_rows=list(pool.map(health,range(16)))
parent=Path('/root/deepep-build-validation');donors=[]
roots=[parent/'ep16-gate0-baseline-p3-host188-bs256-v1/p3-build',parent/'ep16-gate0-baseline-p3-host188-bs256-v1/baseline-build',parent/'ep16-five-bench-f2d2240-host188-bs512-v1']
for root in roots:
 path=root/'prepare-receipt.json'
 if not path.exists():continue
 r=json.loads(path.read_text());cfgfile=root/'config.json';cfg=json.loads(cfgfile.read_text()) if cfgfile.exists() else {}
 donors.append(dict(root=str(root),status=r.get('status'),revision=r.get('revision'),runtimes={key:dict(python_exists=Path(value.get('python','/nonexistent')).is_file(),source_exists=Path(value.get('source','/nonexistent')).is_dir(),revision=value.get('revision')) for key,value in r.get('runtimes',{}).items()},cann_exists=Path(cfg.get('cann','/nonexistent')).is_dir(),sdk_exists=Path(cfg.get('sdk','/nonexistent')).is_dir()))
result=dict(host='90.90.93.188',read_only=True,device_launch=False,occupancy=dict(status=view['status'],busy_or_unknown=[d['id'] for d in view['devices'] if d['state']!='idle']),health=health_rows,donors=donors)
s=json.dumps(result,separators=(',',':'));assert len(s.encode())<=4096;print(s)
'''
ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.188')
q=subprocess.run([*ssh,'python3 -'],input='CHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\n'+CODE,capture_output=True,text=True,timeout=150)
Path('host188-preflight.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Read-only host188 preflight failed; inspect saved stderr'
assert len(q.stdout.encode())<=4096;print(q.stdout.strip())
