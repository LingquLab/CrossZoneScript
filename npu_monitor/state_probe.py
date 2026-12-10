"""只读读取当前Bridge任务目录的监控状态和回执编号。"""
import json
from pathlib import Path

root = Path.cwd() / 'run/npu-monitor'
result = dict(action='read_monitor_state_only', root=str(root), exists=root.is_dir(), files_modified=False,
              npu_workloads_started=False)
state = root / 'state.json'
if state.is_file():
    data = json.loads(state.read_text(encoding='utf-8'))
    result.update(last_completed_window=data.get('last_completed_window'),
                  last_report_ended_china=data.get('last_report_ended_china'),
                  host_count=len(data.get('hosts', {})))
receipts = []
if root.is_dir():
    for path in sorted(root.glob('window-*.json')):
        try:
            report = json.loads(path.read_text(encoding='utf-8'))
            receipts.append(dict(name=path.name, window_index=report.get('window_index'),
                                 all_hosts_completed=report.get('all_hosts_completed'),
                                 cancelled=report.get('cancelled')))
        except Exception as exc:
            receipts.append(dict(name=path.name, error_type=type(exc).__name__))
result['receipts'] = receipts[-16:]
print(json.dumps(result))
