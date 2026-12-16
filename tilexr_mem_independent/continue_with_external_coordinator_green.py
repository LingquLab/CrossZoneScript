"""Recover verified CPU-locality failure using an authorized host outside the NPU pair for MPI control."""
import json
from pathlib import Path
folder=Path(__file__).parent
base=Path('D:/project/moegaMoePod/benchMark测试/tilexr-independent-mem-20261216')
prior=json.loads((base/'qualification-run-v2.json').read_text(encoding='utf-8'))
assert prior['phase']=='QUALIFICATION_CONTROL_FAILED' and prior['npu_started'] is False
assert prior['cpu_mpi_status']=='NOT_PASS'
assert len(prior['cleanup'])==2 and all(r['owned_remaining']==0 for r in prior['cleanup'])
observation=json.loads((base/'observation-v2.json').read_text(encoding='utf-8'))
assert observation['coordinator57']['mpi'] is True
lines=observation['nodes'][0]['smoke-mpi.log']['tail']
assert any('execvp error on file /usr/local/python3.12.13/bin/python3' in s and 'No such file or directory' in s for s in lines)
assert not (base/'qualification-passed.json').exists()
source=(folder/'run_qualification_then_native_green.py').read_text()
source=source.replace("attempt='v1'","attempt='v3'")
source=source.replace('tilexr-qualification-master-4abdd6b8-v1','tilexr-qualification-master-4abdd6b8-v3')
source=source.replace('tilexr-qualification-controller-4abdd6b8-v1','tilexr-qualification-controller-4abdd6b8-v3')
source=source.replace('tilexr-official-%dto%d-v1','tilexr-official-%dto%d-v3')
source=source.replace('qualification-run-v1.json','qualification-run-v3.json')
needle="rank=(folder/'qualification_rank.py').read_text()"
assert source.count(needle)==1
source=source.replace(needle,"config['coordinator']={'host':'7.248.102.57','port':22}\n"+needle)
compile(source,'continue-with-external-CPU-coordinator','exec')
exec(compile(source,'continue-with-external-CPU-coordinator','exec'),dict(__name__='__main__',__file__=str(folder/'run_qualification_then_native_green.py')))
