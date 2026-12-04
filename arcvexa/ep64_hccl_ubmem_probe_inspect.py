"""只读取双卡探针保存状态与链接错误，不编译、不执行。"""
import ep64_ubmem_contract_inspect as inspector


inspector.REMOTE = r'''
import json,re
from pathlib import Path
root=Path('/home/c00996840/ai/ArcVexa')
prior=json.loads((root/'run/scripts/ep64-hccl-ubmem-probe-result.json').read_text())
folder=Path(prior['folder'])
assert folder.parent==root/'.arcvexa/probes' and folder.name.startswith('hccl-ubmem-')
logs=[]
for path in [folder/'compile.log',*sorted(folder.glob('rank-*.log'))]:
    if not path.is_file():continue
    lines=path.read_text(errors='replace').splitlines()
    errors=[line[:360] for line in lines if re.search(r'error:|undefined reference|cannot find|not found|probe rank=',line) and not re.search(r'password|secret|Authorization|PRIVATE KEY',line,re.I)]
    logs.append(dict(name=path.name,diagnostics=list(dict.fromkeys(errors))[:8]))
print(json.dumps(dict(inspection_complete=True,read_only=True,prior_status=prior['status'],failed_stage=prior.get('failed_stage'),
    device_probe_started=prior['device_probe_started'],ranks=prior['ranks'],logs=logs,after=prior.get('after'),probe_restarted=False)))
'''


if __name__ == '__main__':
    inspector.main(prefix='ep64-hccl-ubmem-probe-inspect', remote_timeout=60)
