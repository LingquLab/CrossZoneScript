"""Continue only after verified pre-NPU launcher failure, preserving every previous receipt."""
import json
from pathlib import Path
folder=Path(__file__).parent
base=Path('D:/project/moegaMoePod/benchMark测试/tilexr-independent-mem-20261216')
prior=json.loads((base/'qualification-run-v1.json').read_text(encoding='utf-8'))
assert prior['phase']=='QUALIFICATION_CONTROL_FAILED' and prior['npu_started'] is False
assert prior['cpu_mpi_status']=='NOT_PASS'
assert len(prior['cleanup'])==2 and all(r['owned_remaining']==0 for r in prior['cleanup'])
diagnostic=json.loads((base/'diagnose-run-v1.json').read_text(encoding='utf-8'))
assert diagnostic['controller']['result.json']['npu_started'] is False
assert not (base/'qualification-passed.json').exists()
source=(folder/'run_qualification_then_native_green.py').read_text()
source=source.replace("attempt='v1'","attempt='v2'")
source=source.replace('tilexr-qualification-master-4abdd6b8-v1','tilexr-qualification-master-4abdd6b8-v2')
source=source.replace('tilexr-qualification-controller-4abdd6b8-v1','tilexr-qualification-controller-4abdd6b8-v2')
source=source.replace('tilexr-official-%dto%d-v1','tilexr-official-%dto%d-v2')
source=source.replace('qualification-run-v1.json','qualification-run-v2.json')
compile(source,'continue-after-CPU-launcher-failure','exec')
exec(compile(source,'continue-after-CPU-launcher-failure','exec'),dict(__name__='__main__',__file__=str(folder/'run_qualification_then_native_green.py')))
