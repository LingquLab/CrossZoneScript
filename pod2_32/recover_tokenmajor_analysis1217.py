"""Read old task receipts and saved Step 1 analysis; never rerun any work."""
import csv
import hashlib
import io
import json
import math
from pathlib import Path
import re
import sqlite3
import subprocess
import sys


OLD_SESSION = 'afead24b-6c40-4fa6-9445-79f964d565a1'
NEW_SESSION = '3f2664a2-9e7b-452b-91bf-c2214a0116e0'
TASKS = ('pod2-tokenmajor-analysis1216', 'pod2-tokenmajor-analysis-status1216')
ROOT = Path('D:/1-code/261209_mega/profiling/1216_tokenmajor_ep16')
PINS = dict(baseline='d6e8024294c9ea7f702bd06a7931bb9e490e447d',
            tokenmajor='0d169414b9e080b3e9e487da66ee4caf33557dc7')


def read_json(path, limit=2_000_000):
    data = path.read_bytes()
    assert len(data) <= limit, 'JSON_SIZE_LIMIT'
    return json.loads(data.decode('utf-8-sig'))


def package_root():
    for parent in Path(__file__).resolve().parents:
        if (parent / 'cross_zone/__init__.py').is_file():
            return parent
    raise RuntimeError('ACTIVE_BRIDGE_PACKAGE_ROOT_NOT_FOUND')


def file_info(path):
    if not path.is_file():
        return dict(exists=False)
    data = path.read_bytes()
    assert len(data) <= 8_000_000, 'FILE_SIZE_LIMIT'
    return dict(exists=True, bytes=len(data), sha256=hashlib.sha256(data).hexdigest(),
                modified_ns=path.stat().st_mtime_ns)


def selected_metrics(value, key=''):
    # Export only numbers, expected identity strings, and metric dictionaries.
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        assert not isinstance(value, float) or math.isfinite(value), 'NONFINITE_METRIC'
        return value
    if isinstance(value, str):
        return value if value in PINS or value in PINS.values() else None
    if isinstance(value, list):
        assert len(value) <= 128, 'METRIC_LIST_LIMIT'
        return [selected_metrics(item, key) for item in value]
    assert isinstance(value, dict), 'METRIC_TYPE'
    return {name: selected_metrics(item, name) for name, item in value.items()
            if re.fullmatch(r'[A-Za-z0-9_.-]{1,90}', name)
            and name not in ('rank0_samples', 'semantics', 'root', 'raw', 'case', 'label',
                             'sender_same_receiver_row_delta_counts')}


def analysis_summary(saved):
    assert saved['revisions'] == PINS and saved['nodes'] == [66, 67], 'ANALYSIS_IDENTITY'
    assert saved['semantics']['new_npu_tests'] == 0, 'ANALYSIS_SCOPE'
    assert saved['semantics']['captures_per_variant'] == 1, 'ANALYSIS_CAPTURE_COUNT'
    assert len(saved['cases']) == 2, 'ANALYSIS_CASE_COUNT'
    assert {case['variant'] for case in saved['cases']} == set(PINS), 'ANALYSIS_VARIANTS'
    for case in saved['cases']:
        assert case['revision'] == PINS[case['variant']], 'ANALYSIS_REVISION'
        assert case['ranks'] == 16 and case['bs'] == 256 and case['captures'] == 1
    fields = ('revisions', 'nodes', 'cases', 'paired_sender_deltas_us',
              'paired_sender_retirement_deltas_us', 'performance', 'clocks', 'address_geometry')
    return selected_metrics({key: saved[key] for key in fields})


def main():
    old_state = package_root() / '.state' / OLD_SESSION
    observations, stdout_paths = [], []
    for task in TASKS:
        execution = old_state / 'runs' / task / '1' / 'execution'
        receipt_path = execution / 'execution.json'
        row = dict(task_id=task, iteration=1, receipt=file_info(receipt_path))
        if receipt_path.is_file():
            receipt = read_json(receipt_path)
            status = receipt.get('status')
            assert isinstance(status, str) and re.fullmatch(r'[A-Z_]{1,40}', status)
            row['execution'] = dict(status=status)
            for key in ('exit_code', 'pid', 'started', 'finished'):
                value = receipt.get(key)
                assert value is None or isinstance(value, (int, float)), 'RECEIPT_FIELD'
                row['execution'][key] = value
        source_path = execution / 'script-source.json'
        row['script_source'] = file_info(source_path)
        if source_path.is_file():
            source = read_json(source_path)
            row['script_source'].update({key: source[key] for key in ('commit', 'sha256')
                if key in source and re.fullmatch(r'[a-f0-9]{40}|[a-f0-9]{64}', source[key])})
        for channel in ('stdout', 'stderr'):
            path = execution / (channel + '.log')
            row[channel] = file_info(path)
            if channel == 'stdout' and path.is_file():
                stdout_paths.append(path)
        observations.append(row)

    database = old_state / 'bridge.sqlite3'
    database_state = dict(exists=database.is_file())
    if database.is_file():
        with sqlite3.connect(database.as_uri() + '?mode=ro', uri=True, timeout=2) as connection:
            connection.execute('PRAGMA query_only=ON')
            database_state['tasks'] = [dict(task_id=task, iteration=iteration, state=state)
                for task, iteration, state in connection.execute(
                    'SELECT task_id,iteration,state FROM tasks WHERE iteration=1 AND task_id IN (?,?)', TASKS)]

    # Read only matching old-session worker identities; never export command lines.
    ps = r'''
$ErrorActionPreference='Stop'
$rows=@(Get-CimInstance Win32_Process | Where-Object {
 $_.Name -match '^(?:pythonw?(?:[0-9.]+)?|py)\.exe$' -and
 $_.CommandLine -like '*__OLD__*' -and (
 $_.CommandLine -like '*pod2-tokenmajor-analysis1216*' -or
 $_.CommandLine -like '*pod2-tokenmajor-analysis-status1216*' -or
 $_.CommandLine -match '(?:^|\s)-m\s+cross_zone(?:\s|$)')
} | ForEach-Object {
 [pscustomobject]@{pid=[int]$_.ProcessId;parent_pid=[int]$_.ParentProcessId;
 name=$_.Name;is_bridge=($_.CommandLine -match '(?:^|\s)-m\s+cross_zone(?:\s|$)')}
})
ConvertTo-Json -InputObject $rows -Compress
'''.replace('__OLD__', OLD_SESSION)
    process = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', ps],
                             capture_output=True, text=True, timeout=25)
    assert process.returncode == 0 and not process.stderr.strip(), 'PROCESS_QUERY_FAILED'
    matching_processes = json.loads(process.stdout)
    assert isinstance(matching_processes, list) and len(matching_processes) <= 32

    analysis = ROOT / 'analysis'
    saved_path = analysis / 'summary.json'
    csv_path = analysis / 'per-aiv.csv'
    saved_info, csv_info = file_info(saved_path), file_info(csv_path)
    if csv_path.is_file():
        rows = list(csv.DictReader(io.StringIO(csv_path.read_text(encoding='utf-8-sig'))))
        csv_info['rows'] = len(rows)
        csv_info['unique_lanes'] = len({(row['variant'], row['rank'], row['aiv']) for row in rows})
        assert len(rows) == csv_info['unique_lanes'] == 2 * 16 * 64, 'CSV_LANE_COUNT'

    metrics, recovered_from = None, None
    if saved_path.is_file():
        metrics, recovered_from = analysis_summary(read_json(saved_path)), 'saved_analysis_summary'
    else:
        for path in stdout_paths:
            for line in path.read_text(encoding='utf-8-sig').splitlines():
                if line.startswith('{'):
                    candidate = json.loads(line)
                    if candidate.get('stage') == 'TOKENMAJOR_PROFILE_ANALYSIS_COMPLETE':
                        metrics, recovered_from = analysis_summary(candidate), 'saved_execution_stdout'
                        break
            if metrics is not None:
                break

    result = dict(stage='TOKENMAJOR_ANALYSIS_READ_ONLY_RECOVERY', old_session=OLD_SESSION,
                  current_session=NEW_SESSION, new_npu_tests=0, analysis_reexecuted=False,
                  prior_receipts=observations, prior_database=database_state,
                  matching_old_session_processes=matching_processes,
                  saved_summary=saved_info, saved_per_aiv=csv_info,
                  recovered_from=recovered_from, metrics=metrics,
                  absence_does_not_establish_nonexecution=True)
    encoded = json.dumps(result, separators=(',', ':'), allow_nan=False)
    assert len(encoded.encode('utf-8')) < 55000, 'RECOVERY_OUTPUT_LIMIT'
    print(encoded, flush=True)
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as error:
        detail = str(error)
        safe_detail = detail if re.fullmatch(r'[A-Z_]{1,80}', detail) else ''
        print('TOKENMAJOR_RECOVERY_ERROR ' + type(error).__name__ + ' ' + safe_detail,
              file=sys.stderr, flush=True)
        raise SystemExit(1)
