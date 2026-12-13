"""Publish only test infrastructure; never initialize NPU or wait for resources here."""
import base64,hashlib,json,os,subprocess,sys
from pathlib import Path
ROOT='/home/hzy/test-runs/pr43-faststart-6ed077d-64p-until-kernel-20261213'
WORK=Path('D:/7_server_check/crose-zone/podc-faststart-until-kernel-948612e9')

def jump(source,timeout):
    candidate=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    p=subprocess.run([str(candidate),'-T','-o','BatchMode=yes','-o','UpdateHostKeys=no','-o','ConnectTimeout=8','-p','8120','root@7.221.134.132','python3 -'],input=source,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=timeout)
    if p.returncode:
        if p.stdout.strip():return json.loads(p.stdout)
        raise RuntimeError('Bastion command failed: '+p.stderr[-500:])
    return json.loads(p.stdout)

def main():
    here=Path(__file__).parent
    files={p.name:dict(data=base64.b64encode(p.read_bytes()).decode(),sha256=hashlib.sha256(p.read_bytes()).hexdigest()) for p in here.iterdir() if p.suffix in ('.py','.cpp')}
    source='''import base64,hashlib,json,pathlib,subprocess,sys
root=pathlib.Path(ROOT_VALUE);root.mkdir(parents=True,exist_ok=True)
for name,item in FILES_VALUE.items():
 data=base64.b64decode(item['data']);assert hashlib.sha256(data).hexdigest()==item['sha256'];(root/name).write_bytes(data)
p=subprocess.run(['python3',str(root/'prepare_bastion.py')],capture_output=True,text=True,timeout=270)
if p.stdout.strip():sys.stdout.write(p.stdout)
else:print(json.dumps(dict(stage='offline_prepare_failed_before_summary',pass_=False,exit_code=p.returncode,error_tail=p.stderr.splitlines()[-5:],npu_initialized=False)))
'''.replace('ROOT_VALUE',repr(ROOT)).replace('FILES_VALUE',repr(files))
    result=jump(source,290);WORK.mkdir(parents=True,exist_ok=True);(WORK/'offline-state.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result));return 0 if result.get('pass_') else 1
if __name__=='__main__':raise SystemExit(main())
