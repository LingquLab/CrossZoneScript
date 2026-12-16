"""先完成新版本 CPU 准备，再在 pod1 空闲两机上运行相同 EP16 测试矩阵。"""
import json
from pathlib import Path
import subprocess
import sys

folder=Path(__file__).parent
prior=Path('D:/project/moegaMoePod/benchMark测试/gemm-ep16-samepod-20261216/run-v3/result.json')
baseline=json.loads(prior.read_text(encoding='utf-8'))
assert baseline['status']=='PASS' and baseline['revision']=='5b27f42a3d19402ca8abe612bbcf40c80fc8c7e0'
assert len(baseline['cleanup'])==2 and all(c['owned_remaining']==0 for c in baseline['cleanup'])
base=Path('D:/project/moegaMoePod/benchMark测试/gemm-ep16-burst60-20261216')
base.mkdir(parents=True,exist_ok=True)
for label,entry,timeout in [('prepare','prepare_green.py',900),('run','run_green.py',1900)]:
    completed=subprocess.run([sys.executable,str(folder/entry)],capture_output=True,text=True,encoding='utf-8',timeout=timeout)
    for suffix,content in [('stdout',completed.stdout),('stderr',completed.stderr)]:
        with (base/('orchestrator-'+label+'-v1.'+suffix+'.log')).open('x',encoding='utf-8') as stream:stream.write(content)
    if completed.returncode:
        print(json.dumps(dict(stage=label,execution_exit=completed.returncode,source_revision='6a20d0c78ef889d4725d2866ccea504339fc79c5')))
        if completed.stderr:print(completed.stderr[-1200:],file=sys.stderr)
        raise SystemExit(completed.returncode)
    record=json.loads(completed.stdout)
    if label=='run':print(json.dumps(record))
