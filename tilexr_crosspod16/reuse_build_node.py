"""只读取并校验已通过单包 16 次测试的原构建产物，不编译或启动 NPU。"""
import hashlib
import json
from pathlib import Path
root = Path(__ROOT__)
record = json.loads((root/'prepare.json').read_text())
assert record['revision'] == __REVISION__ and record['status'] == 'PREPARED'
assert (root/'source-revision.txt').read_text() == __REVISION__
for name, digest in record['sha256'].items():
    assert hashlib.sha256((root/'install'/name).read_bytes()).hexdigest() == digest
print(json.dumps(dict(record, reused=True)))
