"""Continue after a verified CPU-only name-resolution failure with a task-local numeric control endpoint."""
import json
from pathlib import Path
folder=Path(__file__).parent
base=Path('D:/project/moegaMoePod/benchMark测试/tilexr-independent-mem-20261216')
prior=json.loads((base/'qualification-run-v3.json').read_text(encoding='utf-8'))
assert prior['phase']=='QUALIFICATION_CONTROL_FAILED' and prior['npu_started'] is False
assert prior['cpu_mpi_status']=='NOT_PASS'
assert len(prior['cleanup'])==2 and all(r['owned_remaining']==0 for r in prior['cleanup'])
assert prior['coordinator_cleanup']['owned_remaining']==0
observation=json.loads((base/'observation-v3.json').read_text(encoding='utf-8'))
assert observation['coordinator57']['mpi'] is True
coordinator=next(r for r in observation['nodes'] if r['host']=='7.248.102.57')
assert any('unable to get host address for ' in s for s in coordinator['smoke-result.json']['mpi_tail'])
assert not (base/'qualification-passed.json').exists()
source=(folder/'run_qualification_then_native_green.py').read_text()
source=source.replace("attempt='v1'","attempt='v4'")
source=source.replace('tilexr-qualification-master-4abdd6b8-v1','tilexr-qualification-master-4abdd6b8-v4')
source=source.replace('tilexr-qualification-controller-4abdd6b8-v1','tilexr-qualification-controller-4abdd6b8-v4')
source=source.replace('tilexr-official-%dto%d-v1','tilexr-official-%dto%d-v4')
source=source.replace('qualification-run-v1.json','qualification-run-v4.json')
needle="rank=(folder/'qualification_rank.py').read_text()"
assert source.count(needle)==1
source=source.replace(needle,"config['coordinator']={'host':'7.248.102.57','port':22}\n"+needle)
compile(source,'continue-with-numeric-CPU-control-endpoint','exec')
exec(compile(source,'continue-with-numeric-CPU-control-endpoint','exec'),dict(__name__='__main__',__file__=str(folder/'run_qualification_then_native_green.py')))
