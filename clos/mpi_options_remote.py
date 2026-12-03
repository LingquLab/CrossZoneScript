"""返回已保存的公开 HCCL 帮助及 MPI 路径，不运行程序或设备查询。"""
import base64
import json
from pathlib import Path
import sys

args = json.loads(base64.urlsafe_b64decode(sys.argv[1]))
root = Path('/home/c00996840/ai/TileXR/validation/c9791fa9-c47b-4bfc-85f4-4493217b2fbe') / args['mpi_run_id']
saved = json.loads((root / 'result.json').read_text())
assert saved['status'] == 'PASS'
print('CZ_CLOS_RESULT ' + json.dumps({key: saved[key] for key in [
    'help', 'launcher', 'mpi_libraries', 'mpi_version', 'hccl_test']}), flush=True)
