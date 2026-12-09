import json,subprocess
from transport import find_ssh
code=r'''
import json,pathlib,os
r=pathlib.Path('/root/deepep-build-validation/ep16-fused-rdma-a2c66dc-host184-v1/ll-st-bs32-m256-clock-v1');out={'current_boot_id':pathlib.Path('/proc/sys/kernel/random/boot_id').read_text().strip()}
for name in ['test-receipt-attempt4.json','helper-import-attempt4.stdout.log','helper-import-attempt4.stderr.log','test-attempt4.stdout.log','test-attempt4.stderr.log','reboot-request.json','pre-reboot-occupancy.json']:
 p=r/name
 if not p.exists():out[name]={'exists':False};continue
 if p.suffix=='.json':
  d=json.loads(p.read_text());out[name]={k:v for k,v in d.items() if k in ['status','phase','error','exit_code','device_launch','started','elapsed_seconds','launcher_pid','first_errors','performance','posttest_idle_devices','reason','boot_id','summary','checked_at']}
  if d.get('launcher_pid'):
   try:os.kill(d['launcher_pid'],0);out['launcher_alive']=True
   except ProcessLookupError:out['launcher_alive']=False
 else:out[name]={'bytes':p.stat().st_size,'tail':p.read_text(errors='replace')[-1800:]}
print(json.dumps(out,separators=(',',':')))
'''
p=subprocess.run([*find_ssh('90.90.93.184'),'python3 -'],input=code,text=True,capture_output=True,timeout=45)
assert p.returncode==0,p.stderr[-900:]
print(p.stdout.strip())
