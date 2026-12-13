"""Complete the isolated, existing dependency artifact preparation; no package installer."""
import base64,json
from pathlib import Path
from prepare import ROOT,WORK,jump

def main():
    here=Path(__file__).parent
    names=['launch.py','verify_server.py','pack_dependencies.py','deploy_dependencies.py','dependencies_bastion.py']
    files={n:base64.b64encode((here/n).read_bytes()).decode() for n in names}
    source='''import base64,json,pathlib,subprocess,sys
root=pathlib.Path(ROOT_VALUE)
for name,data in FILES_VALUE.items():(root/name).write_bytes(base64.b64decode(data))
p=subprocess.run(['python3',str(root/'dependencies_bastion.py')],capture_output=True,text=True,timeout=560)
if p.stdout.strip():sys.stdout.write(p.stdout)
else:print(json.dumps(dict(stage='dependency_artifact_preparation_failed',pass_=False,exit_code=p.returncode,error_tail=p.stderr.splitlines()[-5:],npu_initialized=False)))
'''.replace('ROOT_VALUE',repr(ROOT)).replace('FILES_VALUE',repr(files))
    result=jump(source,590);(WORK/'offline-state.json').write_text(json.dumps(result,indent=2),encoding='utf-8');print(json.dumps(result));return 0 if result.get('pass_') else 1
if __name__=='__main__':raise SystemExit(main())
