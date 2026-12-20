"""Read the submitted stage capture's receipts and outputs; never launch a test."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import combine_ep16_correctness as runner

TASK = 'combine-6162-stage-profile-20261220'
REVISION = 'e62965095c58f77f7922f2ac360677d163002999'
HOSTS = ('7.248.102.61', '7.248.102.62')


def compact_node(item):
    keys = ('host', 'status', 'phase', 'source_commit', 'npu_launched',
            'launcher_status', 'launcher_exit_code', 'passed_ranks', 'round_passes',
            'own_ranks_remaining', 'cleanup_errors', 'profile_failure', 'log_root')
    node = {key: item[key] for key in keys if key in item}
    node['profiles'] = [{key: profile[key] for key in
                        ('rank', 'status', 'reason', 'statistics', 'stage_us',
                         'trace_records', 'retained_trace_records',
                         'span_to_msprof_ratio', 'ratio_min', 'ratio_max')
                        if key in profile} for profile in item.get('profiles', [])]
    return node


REMOTE = r'''from pathlib import Path
import json
root = Path('/home/cyj')
native = b'/home/cyj/DeepGEMM-Ascend-combine-e62965095c58-lf/.build/pooled_combine_trace/combine_distributed_host'
observations = []
for path in sorted(root.glob('combine-6162-stage-profile-*'), key=lambda p:p.stat().st_mtime, reverse=True)[:4]:
    phase = path / 'profile'
    receipt = phase / 'receipt.json'
    summary = phase / 'node-summary.json'
    record = {'path': str(path), 'receipt_exists': receipt.is_file(), 'summary_exists': summary.is_file()}
    if receipt.is_file():
        data = json.loads(receipt.read_text())
        if data.get('source_commit') != revision:
            continue
        record['receipt'] = {key:data[key] for key in ('source_commit','npu_launched','launcher_pid') if key in data}
    if summary.is_file():
        data = json.loads(summary.read_text())
        if data.get('source_commit') == revision:
            record['summary'] = compact_node(data)
    else:
        records = list((phase/'ranks').glob('node*/result.json'))
        if len(records) == 1:
            data = json.loads(records[0].read_text())
            record['launcher_result'] = {key:data[key] for key in ('status','cleanup_errors') if key in data}
        counts = []
        for pathlog in sorted((phase/'ranks').glob('node*/rank_*.log')):
            text = pathlog.read_bytes()[-1048576:].decode('utf-8',errors='replace')
            counts.append({'rank':int(pathlog.stem.split('_')[-1]),
                           'round_passes':sum(line.startswith('ROUND_PASS ') for line in text.splitlines()),
                           'trace_records':sum(line.startswith('COMBINE_TRACE ') for line in text.splitlines()),
                           'final_passes':sum(line.startswith('POOLED_COMBINE_PASS ') for line in text.splitlines()),
                           'failures':sum(line.startswith('POOLED_COMBINE_FAIL ') for line in text.splitlines())})
        record['rank_counts'] = counts
    record['official_csv_files'] = len(list((phase/'profiler').rglob('op_summary*.csv')))
    observations.append(record)
owned = []
for proc in Path('/proc').glob('[0-9]*/cmdline'):
    try:
        parts = proc.read_bytes().split(b'\0')
        if parts and parts[0] == native and b'29834' in parts:
            owned.append(int(proc.parent.name))
    except OSError:
        pass
print('CZD_STAGE_STATUS '+json.dumps({'host':host,'runs':observations,'matching_native_pids':owned,
                                  'read_only':True,'npu_launched_by_check':False},sort_keys=True))
'''


def main():
    result = {'subject_task': TASK, 'revision': REVISION, 'read_only': True,
              'npu_launched_by_check': False, 'saved_execution': []}
    for base in (Path.cwd(), Path.cwd().parent, Path.cwd().parent.parent):
        receipt = base/'runs'/TASK/'1'/'execution'/'execution.json'
        if receipt.is_file():
            data = json.loads(receipt.read_text(encoding='utf-8'))
            result['saved_execution'].append({key:data[key] for key in
                                             ('status','exit_code','started_at','ended_at') if key in data})
    saved = Path('combine-6364-stage-profile-summary.json')
    if saved.is_file():
        data = json.loads(saved.read_text(encoding='utf-8'))
        if data.get('revision') == REVISION and data.get('hosts') == list(HOSTS):
            keys = ('status','reason','world','tokens_per_rank','hidden','topk','aivs',
                    'warmup','measured','critical_rank_statistics','critical_rank','critical_rank_stage_us')
            result['coordinator_summary'] = {key:data[key] for key in keys if key in data}
            result['coordinator_summary']['nodes'] = [compact_node(node) for node in data.get('nodes', [])]
        else:
            result['saved_summary_matches_subject'] = False
    import inspect
    compact_source = inspect.getsource(compact_node)
    def check(host):
        code = 'host='+repr(host)+'\nrevision='+repr(REVISION)+'\n'+compact_source+'\n'+REMOTE
        return runner.remote_program(host,code,'CZD_STAGE_STATUS ',50)
    with ThreadPoolExecutor(max_workers=2) as pool:
        result['hosts'] = list(pool.map(check, HOSTS))
    output = json.dumps(result,sort_keys=True)
    assert len(output.encode('utf-8')) < 60000
    print(output)


if __name__ == '__main__':
    main()
