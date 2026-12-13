"""Stage only the corrected result parser; verify existing binaries without compilation."""
import base64,hashlib,json
from pathlib import Path
from prepare import ROOT,WORK,jump

def main():
    here=Path(__file__).parent
    files={name:base64.b64encode((here/name).read_bytes()).decode() for name in ['verify_server.py','resume_deploy_bastion.py']}
    source='''import base64,json,pathlib,subprocess,sys
root=pathlib.Path(ROOT_VALUE)
for name,data in FILES_VALUE.items():(root/name).write_bytes(base64.b64decode(data))
p=subprocess.run(['python3',str(root/'resume_deploy_bastion.py')],capture_output=True,text=True,timeout=155)
if p.stdout.strip():sys.stdout.write(p.stdout)
else:print(json.dumps(dict(stage='offline_verify_failed_before_summary',pass_=False,exit_code=p.returncode,error_tail=p.stderr.splitlines()[-5:],npu_initialized=False)))
'''.replace('ROOT_VALUE',repr(ROOT)).replace('FILES_VALUE',repr(files))
    result=jump(source,185);(WORK/'offline-state.json').write_text(json.dumps(result,indent=2),encoding='utf-8');print(json.dumps(result));return 0 if result.get('pass_') else 1
if __name__=='__main__':raise SystemExit(main())
