"""只读取绿区本机保存的调度回执，不依赖 SSH，也不启动或清理任何进程。"""
import json
from pathlib import Path
import sys

folder = Path(__file__).resolve().parent
sys.path.insert(0, str(folder))
from plan import BASE, REVISION
from status_summary import summarize

path = Path(BASE) / 'suite-six-scenarios-v1/state.json'
suite = json.loads(path.read_text(encoding='utf-8'))
assert suite['revision'] == REVISION
result = dict(read_only=True, remote_commands_executed=False, new_benchmark_started=False, **summarize(suite))
result['evidence_saved'] = str(path)
text = json.dumps(result, separators=(',', ':'))
assert len(text.encode()) < 3500, 'Status summary exceeds the bounded output size'
print(text)
