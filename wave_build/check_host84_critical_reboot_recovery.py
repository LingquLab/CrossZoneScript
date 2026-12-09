"""Await approved reboot and read health/occupancy; no device initialization."""
import json,runpy,subprocess,time
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
CODE=r'''
import concurrent.futures,json,re,subprocess
from pathlib import Path
old='d1aee24f-32c1-48e9-ba21-e466955db6f6';boot=Path('/proc/sys/kernel/random/boot_id').read_text().strip()
assert boot!=old,'Reboot has not completed; never reissue shutdown'
q=subprocess.run(['python3','-c',CHECKER,'-'],input=json.dumps(dict(version=1,defaults=dict(devices=list(range(16))),environments=[dict(name='90.90.93.84',ssh='local')])),capture_output=True,text=True,timeout=50)
assert q.returncode in (0,1,3);view=json.loads(q.stdout)['environments'][0]
def health(device):
 try:
  p=subprocess.run(['npu-smi','info','-t','health','-i',str(device)],capture_output=True,text=True,timeout=15)
  status=re.search(r'Health Status\s*:\s*(\S+)',p.stdout)
  return dict(device=device,status=status.group(1) if status and p.returncode==0 else 'indeterminate')
 except subprocess.TimeoutExpired:return dict(device=device,status='QUERY_TIMEOUT')
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(health,range(16)))
result=dict(host='90.90.93.84',read_only=True,device_launch=False,reboot_confirmed=True,new_boot_id=boot,health=rows,occupancy=dict(status=view['status'],busy_or_unknown=[d['id'] for d in view['devices'] if d['state']!='idle']))
text=json.dumps(result,separators=(',',':'));assert len(text.encode())<=4096;print(text)
'''
deadline=time.monotonic()+540;attempts=0;ssh=None
while time.monotonic()<deadline:
 attempts+=1
 try:
  ssh=find_ssh('90.90.93.84')
  q=subprocess.run([*ssh,'cat /proc/sys/kernel/random/boot_id'],capture_output=True,text=True,timeout=20)
  if q.returncode==0 and q.stdout.strip()!='d1aee24f-32c1-48e9-ba21-e466955db6f6' and len(q.stdout.strip())==36:break
 except (RuntimeError,subprocess.TimeoutExpired):pass
 ssh=None;time.sleep(20)
assert ssh is not None,'Reboot recovery not confirmed; inspect saved state, never repeat reboot'
q=subprocess.run([*ssh,'python3 -'],input='CHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\n'+CODE,capture_output=True,text=True,timeout=150)
Path('critical-reboot-health.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Read-only recovery failed; inspect saved stderr'
r=json.loads(q.stdout);r['connection_attempts']=attempts;print(json.dumps(r,separators=(',',':')))
