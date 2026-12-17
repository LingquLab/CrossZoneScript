"""校验已恢复备份并只导出六组测试的状态和短诊断，不重排原始大消息。"""
import argparse
import hashlib
import json
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument('--args-file', type=Path, required=True)
args = json.loads(parser.parse_args().args_file.read_text())
root = Path.cwd().resolve()
assert root.name == args['session']
relative = Path(args['backup'])
assert not relative.is_absolute() and '..' not in relative.parts
data = (root / relative).read_bytes()
assert hashlib.sha256(data).hexdigest() == args['sha256']
document = json.loads(data)
assert document['session_id'] == args['session']


def decode(value):
    if isinstance(value, dict):
        return value
    start = value.find('{')
    return json.JSONDecoder().raw_decode(value[start:])[0]


def compact(value):
    keep = ('name', 'task_id', 'iteration', 'phase', 'status', 'error_type', 'npu_started',
            'selected', 'ranks_verified', 'address_alignment_verified', 'validation_errors',
            'cleanup', 'owned_remaining', 'owned_pids', 'performance_contended',
            'suite_phase', 'new_benchmark_started', 'read_only')
    out = {key: value[key] for key in keep if key in value}
    if 'error' in value:
        error = str(value['error'])
        out['error'] = error[:650]
        out['error_chars'] = len(error)
    if 'result' in value:
        out['result'] = compact(value['result'])
    if 'controller' in value:
        out['controller'] = compact(value['controller'])
    if 'suite' in value:
        out['suite'] = compact(value['suite'])
    for key in ('cases', 'controllers', 'nodes', 'states'):
        if key in value:
            out[key] = [compact(row) for row in value[key]][:16]
    if 'supervisor_log_tail' in value:
        out['supervisor_log_tail'] = [line[:240] for line in value['supervisor_log_tail'][-6:]]
    if 'config' in value:
        out['run_id'] = value['config']['run_id']
        out['hosts'] = [node['host'] for node in value['config']['nodes']]
    if 'attempts' in value:
        out['attempts'] = [{key: attempt[key] for key in ('hosts', 'phase', 'status', 'npu_started', 'evidence_saved') if key in attempt}
                           for attempt in value['attempts'][-2:]]
    return out


rows = []
for row in document['rows']:
    envelope = decode(row['text'])
    item = {key: envelope[key] for key in ('task_id', 'iteration', 'status', 'type', 'execution') if key in envelope}
    try:
        item['evidence'] = compact(decode(envelope['summary']))
    except (ValueError, KeyError, TypeError):
        item['summary_parse_status'] = 'UNAVAILABLE'
    rows.append(item)
print(json.dumps(dict(read_only=True, backup_verified=True, new_benchmark_started=False, records=rows)))
