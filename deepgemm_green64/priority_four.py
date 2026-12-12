"""优先准备65至68。只读设备占用与57的镜像打包互不依赖。"""
import argparse
import concurrent.futures
import json
from pathlib import Path

from image_fleet_inventory import call, SOURCE

OCCUPANCY = r'''
import concurrent.futures, json, pathlib, re, shutil, subprocess
def card(i):
    smi=shutil.which('npu-smi') or '/usr/local/sbin/npu-smi'
    p=subprocess.run([smi,'info','-t','proc-mem','-i',str(i)],capture_output=True,timeout=12)
    output=p.stdout.decode(errors='replace')
    busy=bool(re.search(r'Process id\s*:\s*\d+',output))
    idle='No process in device.' in output
    state='unknown' if p.returncode or idle==busy else ('idle' if idle else 'busy')
    return (i,state)
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
    cards=dict(pool.map(card,range(8)))
print(json.dumps(dict(cards=cards,uburma=sum(p.is_char_device() for p in pathlib.Path('/dev/uburma').glob('*')),
                      ummu=pathlib.Path('/dev/ummu/tid').is_char_device(),npu_workloads_started=False)))
'''

def prepare(endpoint):
    try:
        return dict(host=endpoint[0],**json.loads(call(endpoint,'python3 -',OCCUPANCY.encode(),timeout=65)))
    except Exception as exc:
        return dict(host=endpoint[0],error=type(exc).__name__+' '+str(exc)[:120])

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,required=True)
    result_dir=parser.parse_args().args_file.parent
    hosts=[('7.248.102.'+str(i),22) for i in (65,66,67,68)]
    rows=[]
    # 沿用本次会话已配置的认证，若源节点尚不可达则停在入口。
    call(SOURCE,'true',timeout=35)
    script=Path(__file__).with_name('build_portable_image.py').read_bytes()
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        image=pool.submit(call,SOURCE,'python3 -',script,6500)
        for row in pool.map(prepare,hosts):
            rows.append(row)
        (result_dir/'priority-occupancy.json').write_text(json.dumps(rows,indent=2))
        report=json.loads(image.result().splitlines()[-1])
    (result_dir/'portable-image.json').write_text(json.dumps(report,indent=2))
    deploy_code=Path(__file__).with_name('start_priority_container.py').read_text(encoding='utf-8')
    def deploy(endpoint):
        try:
            payload='REPORT='+repr(report)+'\nHOST='+repr(endpoint[0])+'\n'+deploy_code
            return json.loads(call(endpoint,'python3 -',payload.encode(),timeout=2150))
        except Exception as exc:
            return dict(host=endpoint[0],status='failed',reason=str(exc)[:400])
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        deployed=list(pool.map(deploy,hosts))
    combined=dict(image=report,priority_nodes=rows,deployments=deployed,npu_workloads_started=False)
    (result_dir/'deployments.json').write_text(json.dumps(combined,indent=2))
    print(json.dumps(combined))
    failures=[r for r in deployed if r['status']=='failed']
    if failures:raise RuntimeError('target deployment failed: '+str(failures)[:1200])
