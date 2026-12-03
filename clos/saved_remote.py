"""返回本会话已保存的结构化结果，禁止读任意文件或重新执行用例。"""
import base64
import json
from pathlib import Path
import re
import sys

args = json.loads(base64.urlsafe_b64decode(sys.argv[1]))
assert re.fullmatch(r'[a-zA-Z0-9_-]{1,64}', args['target_run_id'])
root = Path('/home/c00996840/ai/TileXR/validation/c9791fa9-c47b-4bfc-85f4-4493217b2fbe') / args['target_run_id']
result = json.loads((root / 'result.json').read_text())
assert len(json.dumps(result).encode()) <= 55000
print('CZ_CLOS_RESULT ' + json.dumps(result), flush=True)
