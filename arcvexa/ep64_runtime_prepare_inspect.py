"""只读提取上一轮运行时准备的阶段记录，合并重复错误并限制输出。"""
import argparse
import json
from pathlib import Path
import re


def safe(line):
    return not re.search(r'password|secret|authorization|private.key|token[=:]', line, re.I)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file', type=Path, help='Bridge 参数 JSON，必须为空对象')
    args = parser.parse_args()
    if args.args_file:
        assert json.loads(args.args_file.read_text(encoding='utf-8')) == {}
    base = Path.cwd()
    report = json.loads((base / 'ep64-runtime-prepare-results.json').read_text(encoding='utf-8'))
    hosts, groups = [], {}
    for row in report['hosts']:
        item = {k: row[k] for k in ('host', 'ssh_exit_code', 'status', 'failed_stage',
                 'wheel_installed', 'import_passed', 'safe_to_use', 'error_type', 'log',
                 'server_controller_available') if k in row}
        if 'devices' in row:
            item['device_states'] = {state: sum(d['state'] == state for d in row['devices'])
                                     for state in sorted({d['state'] for d in row['devices']})}
        lines = row.get('error_excerpt', [])
        if row.get('failed_stage') == 'transport':
            path = base / ('ep64-runtime-prepare-' + row['host'] + '.log')
            if path.is_file():
                lines = [line for line in path.read_text(encoding='utf-8', errors='replace').splitlines()
                         if re.search(r'Error|error:|failed|not found|denied|Traceback', line)][-4:]
        details = [line[:260] for line in lines if safe(line)][-3:]
        reason = str(row.get('reason', ''))
        if reason and safe(reason):
            details.insert(0, reason[:160])
        identity = json.dumps(details, ensure_ascii=True)
        if identity not in groups:
            groups[identity] = dict(hosts=[], details=details)
        groups[identity]['hosts'].append(row['host'])
        hosts.append(item)
    output = dict(inspection_complete=True, read_only=True, previous_status=report['status'],
                  hosts=hosts, error_groups=list(groups.values()), npu_tests_run=False)
    encoded = json.dumps(output, ensure_ascii=True)
    assert len(encoded.encode()) <= 14000
    print(encoded)


if __name__ == '__main__':
    main()
