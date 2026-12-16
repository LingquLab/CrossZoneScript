"""核对本次重编扩展后部署到 pod1，运行相同 EP16 矩阵并保留原始打点。"""
import json
from pathlib import Path
import subprocess
import sys

folder=Path(__file__).parent
base=Path('D:/project/moegaMoePod/benchMark测试/gemm-ep16-jettycache-20261216')
native=json.loads((base/'native-build-v1.json').read_text(encoding='utf-8'))
assert native['status']=='PREPARED' and native['native_rebuilt'] is True
assert native['revision']=='1df84331f0cb5349e7944068a254dc84d6bbf58a'
assert native['extension_sha256']!='65a2ce0b23353d1dcf93add190c8a5fb63e4e1d2588ef47bbc6ecc0b8a674b18'
prior=json.loads(Path('D:/project/moegaMoePod/benchMark测试/gemm-ep16-burst60-20261216/run-v2/result.json').read_text(encoding='utf-8'))
assert prior['status']=='PASS' and len(prior['cleanup'])==2
assert all(c['owned_remaining']==0 for c in prior['cleanup'])
for label,entry,timeout in [('prepare','prepare_green.py',900),('run','run_green.py',1900)]:
    completed=subprocess.run([sys.executable,str(folder/entry)],capture_output=True,text=True,encoding='utf-8',timeout=timeout)
    for suffix,content in [('stdout',completed.stdout),('stderr',completed.stderr)]:
        with (base/('orchestrator-'+label+'-v1.'+suffix+'.log')).open('x',encoding='utf-8') as stream:stream.write(content)
    if completed.returncode:
        print(json.dumps(dict(stage=label,execution_exit=completed.returncode,source_revision=native['revision'])))
        if completed.stderr:print(completed.stderr[-1200:],file=sys.stderr)
        raise SystemExit(completed.returncode)
    record=json.loads(completed.stdout)
    if label=='prepare':
        assert all(n['binary_sha256']['ep16/src/deep_gemm/_C.cpython-312-aarch64-linux-gnu.so']==native['extension_sha256'] for n in record['nodes'] if n['ready16'])
    else:
        record['native_rebuilt']=True
        record['native_extension_sha256']=native['extension_sha256']
        path=Path(record['evidence_saved']);path.write_text(json.dumps(record,indent=2),encoding='utf-8')
        print(json.dumps(record))
