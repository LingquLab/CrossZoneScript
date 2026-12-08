"""只读对比 torch.npu 与通用 accelerator 的设备计数。"""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

from common import CONTAINER, HOSTS, ROOT, folder, options, remote


def main():
    assert options() == {}
    saved = folder('device-visibility')
    inner = r'''import json,os
from pathlib import Path
import torch,torch_npu
result=dict(torch=torch.__version__,torch_npu=torch_npu.__version__,cann_root=os.environ.get('ASCEND_HOME_PATH'),
    device_files=sorted(str(p) for p in Path('/dev').glob('davinci*')),
    manager_device_exists=Path('/dev/davinci_manager').exists(),devmm_exists=Path('/dev/devmm_svm').exists(),hdc_exists=Path('/dev/hisi_hdc').exists(),
    visible_environment={n:os.environ[n] for n in ('ASCEND_RT_VISIBLE_DEVICES','ASCEND_VISIBLE_DEVICES','CUDA_VISIBLE_DEVICES','LOCAL_RANK','RANK') if n in os.environ})
for label,call in [('npu_device_count',torch.npu.device_count),('accelerator_device_count',torch.accelerator.device_count),('current_accelerator',torch.accelerator.current_accelerator)]:
    try: result[label]=str(call()) if label=='current_accelerator' else call()
    except Exception as exc: result[label+'_error']=type(exc).__name__
paths=set()
for line in Path('/proc/self/maps').read_text().splitlines():
    path=line.split()[-1]
    if '/' in path and any(n in path for n in ('libascendcl','libruntime.so','libtorch_npu','libdrvdsmi','libascend_hal')): paths.add(path)
result['loaded_runtime_libraries']=sorted(paths)
print('PR22_DEVICE_JSON='+json.dumps(result),flush=True)
'''
    outer = r'''import json,shlex,subprocess
result=dict(host=HOST,read_only=True,npu_workloads_started=False)
p=subprocess.run(['docker','inspect',CONTAINER],capture_output=True,timeout=12)
if p.returncode==0:
    x=json.loads(p.stdout)[0]
    h=x['HostConfig']
    result['container']=dict(running=x['State']['Running'],privileged=h.get('Privileged'),device_mappings=h.get('Devices'),device_requests=h.get('DeviceRequests'),device_cgroup_rules=h.get('DeviceCgroupRules'))
for mode in ('original','cann93'):
    command='python3 -B -c '+shlex.quote(INNER)
    if mode=='cann93': command='source /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null; '+command
    try:
        p=subprocess.run(['timeout','25','docker','exec',CONTAINER,'bash','--noprofile','--norc','-c',command],capture_output=True,timeout=30)
        row=dict(exit_code=p.returncode,stderr_bytes=len(p.stderr))
        lines=[line for line in p.stdout.decode(errors='replace').splitlines() if line.startswith('PR22_DEVICE_JSON=')]
        if lines: row['visibility']=json.loads(lines[-1].split('=',1)[1])
        result[mode]=row
    except Exception as exc: result[mode]=dict(error_type=type(exc).__name__)
print(json.dumps(result))
'''
    def check(host):
        constants = dict(HOST=host, CONTAINER=CONTAINER, INNER=inner)
        source = '\n'.join(k + '=' + repr(v) for k, v in constants.items()) + '\n' + outer
        return remote(host, source, saved, 85)
    with ThreadPoolExecutor(max_workers=8) as pool:
        nodes = list(pool.map(check, HOSTS))
    report = dict(read_only=True, phase='device_visibility', nodes=nodes, saved_report=str(saved / 'result.json'))
    (saved / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report))


if __name__ == '__main__':
    main()
