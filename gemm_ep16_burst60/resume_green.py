"""确认未启动 NPU 后，保留首轮记录并复用新版本产物重新选择空闲两机。"""
import json
from pathlib import Path

base=Path('D:/project/moegaMoePod/benchMark测试/gemm-ep16-burst60-20261216')
prior=json.loads((base/'observation-v1.json').read_text(encoding='utf-8'))
assert prior['preparation']['status']=='PREPARED'
assert prior['controller']['phase']=='CONTROL_FAILED' and prior['controller']['npu_started'] is False
assert 'snapshot failed' in prior['controller']['error']
source=Path(__file__).with_name('run_green.py').read_text(encoding='utf-8')
assert source.count('ATTEMPT = 1')==1
exec(compile(source.replace('ATTEMPT = 1','ATTEMPT = 2'),'resume-burst60-idle-selection','exec'))
