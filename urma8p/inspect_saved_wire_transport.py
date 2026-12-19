# Copyright (c) 2026 TileXR Project.
# 仅读取失败交接已保存的 SSH 日志，不重跑测试，也不接触私钥内容。
import json
from pathlib import Path

folder=Path.cwd()/'operations-77df821ed73c'/'run_wire_sample-134217728-wire-c2048-b8'
records=[]
for name in ('remote-stdout.log','remote-stderr.log'):
    path=folder/name
    item=dict(name=name,exists=path.is_file())
    if path.is_file():
        text=path.read_text(encoding='utf-8',errors='replace')
        selected=[line[:400] for line in text.splitlines() if any(token in line for token in
          ('Traceback','File "','Error:','Exception:','AssertionError','Permission denied',
           'Connection','timed out','No such file','refused','closed'))]
        item.update(bytes=path.stat().st_size,error_excerpt=selected[-12:])
    records.append(item)
assert any(item['exists'] for item in records),'Saved operation logs not found at the pinned location'
print(json.dumps(dict(stage='saved_wire_transport',diagnostic_completed=True,logs=records)))
