"""Read existing preparation receipts without repeating build or installation."""
import concurrent.futures,json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
def inspect(pair):
 host,bs=pair
 root='/root/deepep-build-validation/ep16-five-bench-f2d2240-host'+host.rsplit('.',1)[1]+'-bs'+str(bs)+'-v1'
 code='from pathlib import Path\nimport json\np=Path('+repr(root+'/prepare-receipt.json')+')\nassert p.is_file(),"Saved preparation receipt missing"\nprint(json.dumps(json.loads(p.read_text()),separators=(",",":")))\n'
 q=subprocess.run([*find_ssh(host),'python3 -'],input=code,capture_output=True,text=True,timeout=60)
 assert q.returncode==0,'Read-only saved receipt query failed'
 return json.loads(q.stdout)
with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:rows=list(pool.map(inspect,[('90.90.93.81',128),('90.90.93.79',256),('90.90.93.188',512)]))
text=json.dumps(dict(read_only=True,device_launch=False,build_reexecuted=False,environments=rows),separators=(',',':'));assert len(text.encode())<18000
print(text)
