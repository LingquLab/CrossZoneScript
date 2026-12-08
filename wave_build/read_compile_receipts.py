"""Read saved results only; never rebuild or alter the failed candidate."""
import concurrent.futures,json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
REV='a57b7f07e8d7177954ea552dbad37358400211a2'
def read(host):
 root='/root/deepep-build-validation/ep16-wave-compile-'+REV[:7]+'-host'+host.rsplit('.',1)[1]+'-v1'
 code='from pathlib import Path\nimport json\np=Path('+repr(root+'/compile-receipt.json')+')\nassert p.is_file(), "Saved receipt unavailable"\nd=json.loads(p.read_text())\nassert d["revision"]=='+repr(REV)+'\nprint(json.dumps(d,separators=(",",":")))\n'
 q=subprocess.run([*find_ssh(host),'python3 -'],input=code,capture_output=True,text=True,timeout=60)
 assert q.returncode==0,'Saved receipt read failed'
 return json.loads(q.stdout)
with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
 rows=list(pool.map(read,['90.90.93.81','90.90.93.79','90.90.93.188']))
text=json.dumps(dict(read_only=True,device_launch=False,build_reexecuted=False,revision=REV,environments=rows),separators=(',',':'))
assert len(text.encode())<28000
print(text)
