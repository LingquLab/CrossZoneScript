import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
CODE=r'''
import json
from pathlib import Path
root=Path('/root/deepep-build-validation/ep16-ready16-sdk-w16-3e6632c-build-v1/reduce8-ready16-stability-v1')
s=json.loads((root/'receipt.json').read_text());out=root/'bs128-candidate-plain'
files=list(out.glob('**/*rank-mean*.json'))
print(json.dumps(dict(read_only=True,device_launch=False,test_reexecuted=False,state={k:s.get(k) for k in ('status','completed','planned','phase','error')},reports=[dict(file=str(f.relative_to(out)),data=json.loads(f.read_text())) for f in files],correctness=len(list(out.glob('rank-*/bs-*-correctness.json')))),separators=(',',':')))
'''
if __name__=='__main__':
 ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84');q=subprocess.run([*ssh,'python3','-'],input=CODE,capture_output=True,text=True,timeout=90);assert q.returncode==0;print(q.stdout.strip())
