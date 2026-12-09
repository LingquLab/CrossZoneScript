"""Read HDC evidence and build P4-A with real CANN; never initialize an NPU."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
CODE=r'''
import json,re,stat,subprocess
from pathlib import Path
root=Path('/root/deepep-build-validation/ep16-gate0-step1-host84-bs256-v2')
r=dict(read_only=True,device_launch=False)
r['device_nodes']=[]
for name in ['davinci_manager','devmm_svm','hisi_hdc']:
 p=Path('/dev')/name
 r['device_nodes'].append(dict(name=name,exists=p.exists(),character_device=p.is_char_device()))
r['driver_modules']=[]
p=Path('/proc/modules')
if p.is_file():r['driver_modules']=[x.split()[0] for x in p.read_text().splitlines() if any(k in x.split()[0].lower() for k in ['hdc','devmm','drv_pcie','devdrv'])][:12]
r['service_process_counts']={}
for p in Path('/proc').iterdir():
 if not p.name.isdigit():continue
 try:name=(p/'comm').read_text().strip()
 except OSError:continue
 if any(x in name.lower() for x in ['hdcd','tsd','ascend','devmg']):r['service_process_counts'][name]=r['service_process_counts'].get(name,0)+1
q=subprocess.run(['dmesg','--since','2026-12-09 17:22:00','--until','2026-12-09 17:30:00','--time-format','iso'],capture_output=True,text=True,timeout=30)
(root/'hdc-window-dmesg.log').write_text(q.stdout);(root/'hdc-window-dmesg.stderr.log').write_text(q.stderr)
r['system_log']=dict(exit_code=q.returncode)
if q.returncode==0:
 rows=[x for x in q.stdout.splitlines() if re.search(r'hdc|tsd|devmm|davinci|pcie|timeout',x,re.I)]
 r['system_log'].update(matches=len(rows),first_matches=[x[:220] for x in rows[:3]])
print(json.dumps(r,separators=(',',':')))
'''
q=subprocess.run([*ssh,'python3 -'],input=CODE,capture_output=True,text=True,timeout=90)
Path('hdc-read.stdout.log').write_text(q.stdout);Path('hdc-read.stderr.log').write_text(q.stderr)
assert q.returncode==0,'HDC read stopped; inspect saved logs'
health=json.loads(q.stdout)
overlay=json.loads((HERE/'p4a-source-overlay.json').read_text());assert overlay['revision']=='780f97e3e21c4e84fe7252c6c615bdf5e824afd2'
BUILD=dict(host='90.90.93.84',root='/root/deepep-build-validation/ep16-wave-p4a-780f97e-host84-build-v1',old='/root/deepep-build-validation/ep16-p2p3-native-host84-bs256-v1/p3-build-clean-v1')
pre='from pathlib import Path\nimport json\np=json.loads((Path(BUILD["old"])/"prepare-receipt.json").read_text());assert p["status"]=="PREPARED" and p["revision"]=="b9eaad13e11e2f47f369e5e5ff8e216842ddd126"\n'
code='BUILD='+repr(BUILD)+'\nOVERLAY='+repr(overlay)+'\n'+pre+(HERE/'prepare_gate0_p3_host188_remote.py').read_text()
q=subprocess.run([*ssh,'python3 -'],input=code,capture_output=True,text=True,timeout=2400)
Path('p4a-build.stdout.log').write_text(q.stdout);Path('p4a-build.stderr.log').write_text(q.stderr)
try:d=json.loads(q.stdout)
except ValueError:raise AssertionError('P4-A build output unavailable; inspect without replay')
r=dict(status=d['status'],host='90.90.93.84',device_launch=False,revision=d.get('revision'),plan_abi=d.get('plan_abi'),phase=d.get('phase'),error_type=d.get('error_type'),checks=d.get('checks',[]),hdc_read=health)
text=json.dumps(r,separators=(',',':'));assert len(text.encode())<=4096;print(text)
raise SystemExit(0 if q.returncode==0 and d['status']=='PREPARED' else 1)
