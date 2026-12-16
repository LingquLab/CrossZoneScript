"""保留 pod2 初始化失败记录，在归属清理确认后改选 pod1 两台机器。"""
import json
from pathlib import Path

base=Path('D:/project/moegaMoePod/benchMark测试/gemm-ep16-samepod-20261216')
observed=json.loads((base/'observation-v2.json').read_text(encoding='utf-8'))
prior=observed['controller']
assert prior['phase']=='WORKER_FAILED' and prior['status']=='NOT_PASS'
assert prior['pod']=='pod2' and prior['ranks_verified']==0
assert len(prior['cleanup'])==2 and all(c['owned_remaining']==0 for c in prior['cleanup'])
assert any('507056' in line for n in observed['nodes'] for line in n.get('log',{}).get('first_errors',[]))
source=Path(__file__).with_name('run_green.py').read_text(encoding='utf-8')
assert source.count('ATTEMPT = 1')==1 and source.count("ALLOWED_PODS = ['pod1', 'pod2']")==1
source=source.replace('ATTEMPT = 1','ATTEMPT = 3').replace("ALLOWED_PODS = ['pod1', 'pod2']","ALLOWED_PODS = ['pod1']")
exec(compile(source,'gemm-ep16-pod1-after-link-failure','exec'))
