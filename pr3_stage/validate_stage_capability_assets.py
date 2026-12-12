EXPECTED={'pod2_stage_capability_worker.py': '52cfbd53ddf729468dd8e9de8e68ba59e17a7333ecbc740b881d58e282ed2bc2', 'run_stage_capability_smokes.py': '9a1293578cca593a67bf8caa4cb75f111d24e593370485a1779c7fffba6f5996'}
"""只读预检当前会话32p补测脚本、参数文件与固定资源，不启动NPU。"""
import argparse
import hashlib
import json
from pathlib import Path

parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--args-file',type=Path,required=True,help='Bridge提供的显式参数JSON')
args=parser.parse_args()
config=json.loads(args.args_file.read_text(encoding='utf-8'))
assert config.get('purpose')=='32p-capability-assets-preflight'
root=Path(__file__).resolve().parent
assets=[]
for name,expected in EXPECTED.items():
 path=root/name
 text=path.read_text(encoding='utf-8')
 actual=hashlib.sha256(text.encode('utf-8')).hexdigest()
 assert actual==expected,name+' hash mismatch'
 compile(text,str(path),'exec')
 assets.append(dict(entry=name,sha256=actual,syntax='PASS'))
template=Path.cwd()/'runs/pr3-pod2-dispatch-mte-pair-20261213/1/execution/script.py'
assert hashlib.sha256(template.read_text(encoding='utf-8').encode('utf-8')).hexdigest()=='051fdd85ed76bead270fd9d081ccc016428448a416e23049de454e25539eff79'
report=dict(status='PASS',purpose=config['purpose'],args_file_received=True,session_template_verified=True,assets=assets,npu_workloads_started=False,host_commands_run=False)
(args.args_file.parent/'capability-assets-preflight.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
print(json.dumps(report),flush=True)
