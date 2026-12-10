import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
CODE=r'''
import json
from pathlib import Path
root=Path('/root/deepep-build-validation/ep16-ready16-sdk-w16-3e6632c-build-v1/reduce8-ready16-stability-resume-v1')
files=list(root.glob('**/*.log'))
receipt=root/'receipt.json'
result=dict(read_only=True,device_launch=False,test_reexecuted=False,root_exists=root.exists(),receipt_exists=receipt.exists())
if receipt.exists():
 s=json.loads(receipt.read_text());result['state']={k:s.get(k) for k in ('status','completed','planned','phase','error_type','error','active')}
result['logs']=[dict(file=str(f.relative_to(root)),bytes=f.stat().st_size,tail=f.read_text(errors='replace').splitlines()[-5:]) for f in files if f.stat().st_size][:4]
print(json.dumps(result,separators=(',',':')))
'''
if __name__=='__main__':
 ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
 q=subprocess.run([*ssh,'python3','-'],input=CODE,capture_output=True,text=True,timeout=90)
 Path('stability-receipt-read.stderr.log').write_text(q.stderr);assert q.returncode==0
 print(q.stdout.strip())
