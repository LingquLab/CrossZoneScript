"""只读提取最小端口探针的保存状态和有限编译错误，不重跑探针。"""
import ep64_ubmem_contract_inspect as inspector


inspector.REMOTE = r'''
import json,re
from pathlib import Path
root=Path('/home/c00996840/ai/ArcVexa')
receipt=root/'run/scripts/ep64-ubmem-port-probe-result.json'
prior=json.loads(receipt.read_text())
folder=Path(prior['folder'])
assert folder.parent==root/'.arcvexa/probes' and folder.name.startswith('ubmem-listen-')
rows=[]
for probe in prior.get('probes',[]):
    path=Path(probe['log'])
    assert path.parent==folder and path.suffix=='.log'
    lines=path.read_text(errors='replace').splitlines()
    errors=[line[:350] for line in lines if re.search(r'error:|fatal error|undefined reference|cannot find|not found|collect2:',line) and not re.search(r'password|secret|Authorization|PRIVATE KEY',line,re.I)]
    row={k:probe[k] for k in ('label','cann_root','executed','compile_exit_code','result','exit_code','before','after') if k in probe}
    row['compile_diagnostics']=list(dict.fromkeys(errors))[:8]
    rows.append(row)
print(json.dumps(dict(inspection_complete=True,read_only=True,prior_status=prior['status'],failed_stage=prior.get('failed_stage'),device_probe_started=prior['device_probe_started'],probes=rows,tests_restarted=False)))
'''


if __name__ == '__main__':
    inspector.main(prefix='ep64-ubmem-port-probe-inspect', remote_timeout=60)
