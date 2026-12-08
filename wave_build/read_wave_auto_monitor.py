"""Read the live monitor heartbeat and last occupancy; do not restart it."""
import json
from pathlib import Path
HERE=Path(__file__).resolve().parent
session=next(p for p in HERE.parents if p.name=='b563aca5-0ce4-4be7-b332-a335815c49c0')
root=session/'monitoring/ep16-wave-p0-82be525'
p=root/'state.json'
report=dict(read_only=True,device_launch=False,monitor_exists=p.is_file())
if p.is_file():report['monitor']=json.loads(p.read_text())
print(json.dumps(report,separators=(',',':')))
