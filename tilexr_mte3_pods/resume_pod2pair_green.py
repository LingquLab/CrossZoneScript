"""保留首轮空闲等待记录，用相同二进制重新等待指定两机空闲。"""
import json
from pathlib import Path

base = Path('D:/project/moegaMoePod/benchMark测试/tilexr-mte3-pods-20261216')
prior = json.loads((base/'mte3-pod2pair-65to66-v1/run.json').read_text(encoding='utf-8'))
assert prior['phase'] == 'WAITING_IDLE_WINDOW_ENDED' and prior['npu_started'] is False
assert prior['selected'] == ['7.248.102.65', '7.248.102.66']
source = Path(__file__).with_name('run_pod2pair_green.py').read_text(encoding='utf-8')
assert source.count('ATTEMPT = 1') == 1
exec(compile(source.replace('ATTEMPT = 1', 'ATTEMPT = 2'), 'pod2pair-second-idle-window', 'exec'))
