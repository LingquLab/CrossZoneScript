"""从宿主机进入本轮任务容器运行CPU准备，日志保存共享目录。"""
import json,pathlib,subprocess,sys
root=pathlib.Path(CONFIG['root']);local=pathlib.Path('/run/tilexr-pr3-green64/node57');cid='pr3-green64-20261212-57'
command=['/usr/bin/runc','--root','/run/tilexr-pr3-green64/state']
state=json.loads(subprocess.check_output(command+['state',cid],timeout=15));assert state['status']=='running'
spec=json.loads((local/'bundle/config.json').read_text());assert spec['annotations']['com.codex.pr3.image']==CONFIG['image_id']
payload='CONFIG='+repr(CONFIG)+'\nCANN_PROBE='+repr(CANN_PROBE)+'\n'+OFFLINE_IMPORT+'\n'+CONTAINER_PREPARE
path=root/'cpu-prepare-outer.log'
with path.open('wb') as log:
    process=subprocess.run(command+['exec',cid,'/usr/local/python3.12.16/bin/python3','-'],input=payload.encode('utf-8'),stdout=log,stderr=subprocess.STDOUT,timeout=6000)
if process.returncode:
    lines=path.read_text(errors='replace').splitlines();details=[]
    for line in lines[-12:]:
        try:entry=json.loads(line)
        except ValueError:continue
        if isinstance(entry,dict) and entry.get('stage')=='failed':details.append(entry.get('error',''))
    message=details[-1] if details else '\n'.join(lines[-8:])[-2400:]
    print(json.dumps(dict(error=message)),flush=True);raise RuntimeError(message)
result=json.loads(path.read_text().splitlines()[-1]);print(json.dumps(result),flush=True)
