"""Preserve compact request-scoped candidates from completed read-only task databases."""
import ast
import bisect
import collections
from decimal import Decimal
import hashlib
import json
import shutil
import sqlite3
import time
from pathlib import Path

COLUMNS = ('model_id', 'index_id', 'stream_id', 'task_id', 'context_id', 'batch_id', 'start_time', 'duration', 'host_task_type', 'device_task_type', 'connection_id')


def extract_tasks(source, target, windows, offset, connections, keys, budget=600):
    starts = [row['start_ns'] - offset for row in windows]
    ends = [row['end_ns'] - offset for row in windows]
    assert starts == sorted(starts) and all(a < b for a, b in zip(starts, ends))
    assert all(ends[i] <= starts[i + 1] for i in range(len(starts) - 1))
    stats = [dict(iteration=row['iteration'], total_tasks=0, candidates=0, connection_matches=0, key_matches=0, model_execute_tasks=0, unknown_tasks=0) for row in windows]
    deadline = time.monotonic() + budget
    def check():
        if time.monotonic() >= deadline:
            raise TimeoutError('Request-scoped extraction deadline')
    source_uri = Path(source).resolve().as_uri() + '?mode=ro'
    with sqlite3.connect(source_uri, uri=True, timeout=2) as reader:
        reader.execute('PRAGMA query_only=ON')
        reader.set_progress_handler(lambda: int(time.monotonic() >= deadline), 100000)
        query = 'SELECT rowid,' + ','.join(COLUMNS) + ' FROM AscendTask WHERE start_time>=? AND start_time<?'
        cursor = reader.execute(query, (starts[0], ends[-1]))
        with sqlite3.connect(target) as writer:
            writer.execute('CREATE TABLE Task(source_rowid INTEGER PRIMARY KEY,request_iteration INTEGER,model_id INTEGER,index_id INTEGER,stream_id INTEGER,task_id INTEGER,context_id INTEGER,batch_id INTEGER,start_time REAL,duration REAL,host_task_type TEXT,device_task_type TEXT,connection_id INTEGER,match_flags INTEGER)')
            insert = 'INSERT INTO Task VALUES (' + ','.join('?' for _ in range(14)) + ')'
            buffer = []
            while True:
                rows = cursor.fetchmany(8192)
                if not rows:
                    break
                check()
                for row in rows:
                    rowid, model, index, stream, task, context, batch, start, duration, host_type, device_type, connection = row
                    window_index = bisect.bisect_right(starts, start) - 1
                    if window_index < 0 or start >= ends[window_index]:
                        continue
                    stat = stats[window_index]
                    stat['total_tasks'] += 1
                    is_connection = connection in connections
                    is_key = (stream, task, context) in keys
                    is_model = 'MODEL_EXECUTE' in str(host_type) or 'MODEL_EXECUTE' in str(device_type)
                    stat['unknown_tasks'] += int('UNKNOWN' in str(host_type) or 'UNKNOWN' in str(device_type))
                    if not (is_connection or is_key or is_model):
                        continue
                    assert duration is not None and duration >= 0
                    stat['candidates'] += 1
                    stat['connection_matches'] += int(is_connection)
                    stat['key_matches'] += int(is_key)
                    stat['model_execute_tasks'] += int(is_model)
                    flags = int(is_connection) | (int(is_key) << 1) | (int(is_model) << 2)
                    buffer.append((rowid, windows[window_index]['iteration'], *row[1:], flags))
                if buffer:
                    writer.executemany(insert, buffer)
                    buffer.clear()
            check()
            writer.set_progress_handler(lambda: int(time.monotonic() >= deadline), 100000)
            writer.execute('CREATE INDEX Task_request_start ON Task(request_iteration,start_time)')
            writer.commit()
    return stats


def main():
    root = Path('/home/ma-user/.cache/glm52-prefill-f0e03742')
    run = root / 'prefill50-20261202-1/baseline-20261203-3'
    private = run / 'fast-export-1'
    receipt = json.loads((run / 'launch-receipt.json').read_text())
    assert hashlib.sha256(Path('/proc/sys/kernel/random/boot_id').read_bytes().strip()).hexdigest() == receipt['boot_sha256']
    state = json.loads((private / 'status.json').read_text())
    assert state['deadline_hit'] and state['remaining_export_processes'] == 0
    profiles = sorted(private.glob('PROF_*'))
    assert len(profiles) == 1
    profile = profiles[0]
    windows = json.loads((run / 'validated-request-windows-1.json').read_text())['node0']
    assert len(windows) == 50 and [row['iteration'] for row in windows] == list(range(1, 51))
    assert [row['seed'] for row in windows] == list(range(1711, 1717)) + list(range(1718, 1762))
    meta = json.loads((profile / 'device_0/start_info.0').read_text())
    offset = int(meta['collectionTimeBegin']) * 1000 - int(meta['clockMonotonicRaw'])
    work = run / 'intermediate-comm-rank0-1'
    assert shutil.disk_usage(run).free > 15 * 1024 ** 3
    work.mkdir(exist_ok=False, mode=0o700)
    result = {'status': 'EXTRACTING', 'rank': 0, 'kernel_launch': False, 'analysis_complete': False, 'started_unix': time.time(), 'work': str(work), 'time_offset_ns': offset, 'scope': '50 measured request windows; candidates require validated joins before timing statistics'}
    def save():
        temporary = work / 'status.tmp'
        temporary.write_text(json.dumps(result))
        temporary.replace(work / 'status.json')
    save()
    try:
        official = Path('/usr/local/Ascend/cann-9.2.2/tools/profiler/profiler_tool/analysis/common_func/info_conf_reader.py')
        text = official.read_text()
        assert hashlib.sha256(text.encode()).hexdigest() == '044899552770c109ea9e18ad0282c097cccce22b22b564af2ce52ac9566b23e4'
        tree = ast.parse(text)
        method = next(node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == '_load_local_time_offset')
        from types import SimpleNamespace
        namespace = {'NumberConstant': SimpleNamespace(NS_TO_US=1000)}
        exec(compile(ast.fix_missing_locations(ast.Module(body=[method], type_ignores=[])), 'official_offset_method', 'exec'), namespace)
        fixture = SimpleNamespace(get_collect_time=lambda: (meta['collectionTimeBegin'], None), get_collect_raw_time=lambda: (meta['clockMonotonicRaw'], None), is_host_profiling=lambda: False)
        namespace['_load_local_time_offset'](fixture)
        difference = abs(Decimal(str(fixture._local_time_offset)) * 1000 - offset)
        assert difference <= 250, 'Unexpected time calibration disagreement'
        result['official_float_offset_difference_ns'] = str(difference)
        source = profile / 'device_0/sqlite/ascend_task.db'
        hccl = profile / 'host/sqlite/hccl.db'
        def fingerprint(path):
            stat = path.stat()
            return (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
        before = {str(path): fingerprint(path) for path in (source, hccl)}
        with sqlite3.connect(hccl.resolve().as_uri() + '?mode=ro', uri=True) as connection:
            connection.execute('PRAGMA query_only=ON')
            ops = connection.execute('SELECT connection_id,model_id,index_id,op_type,data_type,count FROM HCCLOP').fetchall()
            edges = connection.execute('SELECT stream_id,task_id,context_id,batch_id,model_id,index_id,op_id,name FROM HCCLTask').fetchall()
        connections = {row[0] for row in ops if row[0] is not None and row[0] >= 0}
        keys = {(row[0], row[1], row[2]) for row in edges}
        counts = collections.Counter(row[0] for row in ops)
        result.update(hccl_operation_records=len(ops), unique_connection_ids=len(connections), duplicate_connection_id_records=sum(count - 1 for count in counts.values() if count > 1), hccl_task_records=len(edges), broad_task_keys=len(keys))
        target = work / 'candidates.sqlite'
        stats = extract_tasks(source, target, windows, offset, connections, keys)
        with sqlite3.connect(target) as connection:
            connection.execute('CREATE TABLE HcclOp(connection_id INTEGER,model_id INTEGER,index_id INTEGER,op_type TEXT,data_type TEXT,count INTEGER)')
            connection.executemany('INSERT INTO HcclOp VALUES (?,?,?,?,?,?)', ops)
            connection.execute('CREATE INDEX HcclOp_connection ON HcclOp(connection_id)')
            connection.execute('CREATE TABLE HcclTask(stream_id INTEGER,task_id INTEGER,context_id INTEGER,batch_id INTEGER,model_id INTEGER,index_id INTEGER,op_id INTEGER,name TEXT)')
            connection.executemany('INSERT INTO HcclTask VALUES (?,?,?,?,?,?,?,?)', edges)
            connection.execute('CREATE INDEX HcclTask_key ON HcclTask(stream_id,task_id,context_id)')
            connection.commit()
            result['candidate_count'] = connection.execute('SELECT COUNT(*) FROM Task').fetchone()[0]
            result['candidate_type_counts'] = [{'host_type': a, 'device_type': b, 'tasks': n} for a, b, n in connection.execute('SELECT host_task_type,device_task_type,COUNT(*) AS n FROM Task GROUP BY host_task_type,device_task_type ORDER BY n DESC LIMIT 16')]
        assert all(fingerprint(Path(path)) == value for path, value in before.items()), 'Source database changed during extraction'
        assert all(row['total_tasks'] > 0 and row['candidates'] > 0 for row in stats), 'Measured request coverage missing'
        result.update(status='PASS', extraction_complete=True, sources_unchanged=True, requests=stats, output_database=str(target), output_bytes=target.stat().st_size)
    except Exception as exc:
        result.update(status='FAIL', error_class=type(exc).__name__)
        raise
    finally:
        result['finished_unix'] = time.time()
        result['elapsed_seconds'] = result['finished_unix'] - result['started_unix']
        save()
    output = json.dumps(result)
    assert len(output.encode()) < 22000
    print(output)


if __name__ == '__main__':
    main()
