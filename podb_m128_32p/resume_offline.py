"""Only resume the failed CPU cache verification and remaining offline deployment."""
import base64,hashlib,json
from pathlib import Path
from prepare import ROOT,WORK,jump

def main():
    here=Path(__file__).parent
    files={p.name:dict(data=base64.b64encode(p.read_bytes()).decode(),sha256=hashlib.sha256(p.read_bytes()).hexdigest()) for p in here.iterdir() if p.suffix in ('.py','.cpp')}
    source='''import base64,hashlib,json,pathlib,subprocess,sys
root=pathlib.Path(ROOT_VALUE);assert (root/'offline-state.json').is_file()
for name,item in FILES_VALUE.items():
 data=base64.b64decode(item['data']);assert hashlib.sha256(data).hexdigest()==item['sha256'];(root/name).write_bytes(data)
p=subprocess.run(['python3',str(root/'resume_bastion.py')],capture_output=True,text=True,timeout=610)
if p.stdout.strip():sys.stdout.write(p.stdout)
else:print(json.dumps(dict(stage='offline_resume_failed_before_summary',pass_=False,exit_code=p.returncode,error_tail=p.stderr.splitlines()[-5:],npu_initialized=False)))
'''.replace('ROOT_VALUE',repr(ROOT)).replace('FILES_VALUE',repr(files))
    result=jump(source,640);(WORK/'offline-state.json').write_text(json.dumps(result,indent=2),encoding='utf-8');print(json.dumps(result));return 0 if result.get('pass_') else 1
if __name__=='__main__':raise SystemExit(main())
