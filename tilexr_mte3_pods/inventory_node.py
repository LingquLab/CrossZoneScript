"""Read occupancy and native CANN environment metadata for the user-authorized host."""
from concurrent.futures import ThreadPoolExecutor
import json,re,shutil,subprocess,sys
from pathlib import Path
suffix=int(sys.argv[1]);assert suffix in range(53,69)
def occupancy(device):
 try:
  p=subprocess.run([shutil.which('npu-smi') or '/usr/local/sbin/npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=10)
  known=p.returncode==0 and bool(re.search(r'NPU ID\s*:\s*'+str(device)+r'(?:\s|$)',p.stdout))
  pids=set(map(int,re.findall(r'Process id\s*:\s*(\d+)',p.stdout)))
  return dict(device=device,state=('busy' if pids else 'idle') if known else 'unknown')
 except (OSError,subprocess.TimeoutExpired):return dict(device=device,state='unknown')
with ThreadPoolExecutor(max_workers=8) as pool:devices=list(pool.map(occupancy,range(8)))
row=dict(host='7.248.102.'+str(suffix),suffix=suffix,pod='pod1' if suffix<=56 else ('pod0' if suffix<=64 else 'pod2'),port=2222 if suffix==53 else 22,read_only=True,npu_started=False,devices=devices)
row['occupancy']='idle' if all(r['state']=='idle' for r in devices) else ('unknown' if any(r['state']=='unknown' for r in devices) else 'busy')
p=subprocess.run(['docker','ps','--format','{{json .}}'],capture_output=True,text=True,timeout=10)
containers=[json.loads(line) for line in p.stdout.splitlines() if line] if p.returncode==0 else []
row['environments']=[]
probe="""import json,sys
from pathlib import Path
p=Path('/usr/local/Ascend/ascend-toolkit/latest')
print(json.dumps(dict(python=sys.executable,sdk=str(p.resolve()),sdk_env=(p/'set_env.sh').is_file(),device_nodes=[i for i in range(8) if Path('/dev/davinci'+str(i)).exists()])))
"""
for c in containers[:12]:
 if c['Names']=='usgvpn':continue
 for python in ['/usr/local/python3.12.13/bin/python3','/usr/local/python3.12.16/bin/python3','python3']:
  p=subprocess.run(['docker','exec','-i',c['Names'],python,'-'],input=probe,capture_output=True,text=True,timeout=10)
  if p.returncode:continue
  try:e=json.loads(p.stdout)
  except ValueError:break
  if not e.get('sdk_env'):break
  item=dict(e,container=c['Names'],image=c['Image'])
  details=subprocess.run(['docker','inspect','--format','{{json .}}',c['Names']],capture_output=True,text=True,timeout=10)
  if details.returncode==0:
   d=json.loads(details.stdout);item['image_id']=d['Image'];item['ascend_mounts']=[{k:m[k] for k in ['Type','Source','Destination','RW'] if k in m} for m in d.get('Mounts',[]) if m.get('Destination','').startswith('/usr/local/Ascend')]
  row['environments'].append(item);break
version=Path('/usr/local/Ascend/driver/version.info')
row['driver_version']=[line for line in version.read_text().splitlines() if line.startswith('Version=')] if version.exists() else []
row['devices_available']=[path for path in ['/dev/davinci_manager','/dev/hisi_hdc','/dev/ummu','/dev/devmm_svm','/dev/uburma'] if Path(path).exists()]
print(json.dumps(row))
