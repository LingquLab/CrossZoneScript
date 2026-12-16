"""确认首轮只在启动器中失败且已清理，再复用产物运行新的 EP16 批次。"""
import json
from pathlib import Path

base=Path('D:/project/moegaMoePod/benchMark测试/gemm-ep16-samepod-20261216')
prior=json.loads((base/'observation-v1.json').read_text(encoding='utf-8'))['controller']
assert prior['phase']=='SUPERVISOR_FAILED' and prior['status']=='NOT_PASS'
assert prior['ranks_verified']==0 and len(prior['cleanup'])==2
assert all(c['owned_remaining']==0 for c in prior['cleanup'])
launchers=json.loads((base/'launcher-observation-v1.json').read_text(encoding='utf-8'))
assert len(launchers['nodes'])==2 and all(any('SyntaxError:' in line for line in n['log']['tail']) for n in launchers['nodes'])
source=Path(__file__).with_name('run_green.py').read_text(encoding='utf-8')
assert source.count('ATTEMPT = 1')==1
exec(compile(source.replace('ATTEMPT = 1','ATTEMPT = 2'),'resumed-gemm-ep16-samepod','exec'))
