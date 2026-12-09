"""Explicitly user-authorized reboot of 90.90.93.84 only; never retry."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
CODE=r'''
import json,os,subprocess
from pathlib import Path
assert os.geteuid()==0,'Reboot requires existing root identity'
q=subprocess.run(['ip','-j','address','show'],capture_output=True,text=True,timeout=10);assert q.returncode==0
addresses={a.get('local') for i in json.loads(q.stdout) for a in i.get('addr_info',[])}
assert '90.90.93.84' in addresses,'Target IP mismatch; reboot refused'
root=Path('/root/deepep-build-validation/ep16-host84-critical-device-reboot-v2');assert not root.exists(),'Reboot request already exists; inspect without retry';root.mkdir()
boot=Path('/proc/sys/kernel/random/boot_id').read_text().strip()
assert boot=='d1aee24f-32c1-48e9-ba21-e466955db6f6','Boot identity changed; read health before requesting another reboot'
receipt=dict(host='90.90.93.84',status='REQUESTING_REBOOT',old_boot_id=boot)
(root/'receipt.json').write_text(json.dumps(receipt,indent=2))
# Schedule a brief delay so the request receipt can return before SSH drops.
q=subprocess.run(['shutdown','-r','+1','EP16 device 1/6 Critical recovery after explicit user approval'],capture_output=True,text=True,timeout=15)
(root/'shutdown.stdout.log').write_text(q.stdout);(root/'shutdown.stderr.log').write_text(q.stderr)
receipt.update(status='REBOOT_SCHEDULED' if q.returncode==0 else 'REBOOT_REQUEST_FAILED',exit_code=q.returncode)
(root/'receipt.json').write_text(json.dumps(receipt,indent=2));print(json.dumps(receipt,separators=(',',':')))
raise SystemExit(q.returncode)
'''
q=subprocess.run([*ssh,'python3 -'],input=CODE,capture_output=True,text=True,timeout=60)
Path('reboot84.stdout.log').write_text(q.stdout);Path('reboot84.stderr.log').write_text(q.stderr)
if q.returncode:raise AssertionError('Reboot command outcome requires saved-state inspection; do not replay')
r=json.loads(q.stdout);assert r['status']=='REBOOT_SCHEDULED';print(json.dumps(r,separators=(',',':')))
