"""Inspect retained per-rank AICPU master-stream extents without restarting exporters."""
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import sqlite3
import time

ROOT = Path('/home/ma-user/.cache/glm52-prefill-f0e03742')
RUN = ROOT / 'prefill50-20261202-1/baseline-20261203-3'
receipt = json.loads((RUN / 'launch-receipt.json').read_text())
assert hashlib.sha256(Path('/proc/sys/kernel/random/boot_id').read_bytes().strip()).hexdigest() == receipt['boot_sha256']
node = 0 if receipt['boot_sha256'] == '7b9445c32529261d46148d14375074c40d608ce042e849d100c1e334d639f28e' else 1
windows = task_windows['node' + str(node)]
assert len(windows) == 50
records = []
for export in ('parallel-export-1', 'fast-export-1'):
    base = RUN / export
    profiles = sorted(path for path in base.glob('PROF_*') if path.is_dir())
    assert len(profiles) <= 8
    for profile in profiles:
        devices = sorted(path for path in profile.glob('device_*') if path.is_dir())
        for device in devices:
            database = device / 'sqlite/kfc_info.db'
            if not database.is_file():
                records.append({'export': export, 'profile': profile.name, 'device': device.name, 'database_present': False})
                continue
            metadata_file = next((path for path in device.glob('start_info.*') if not path.name.endswith('.done')), None)
            assert metadata_file is not None
            metadata = json.loads(metadata_file.read_text(), parse_float=Decimal)
            offset = int(Decimal(metadata['collectionTimeBegin']) * 1000 - Decimal(metadata['clockMonotonicRaw']))
            info_file = next(path for path in device.glob('info.json.*') if not path.name.endswith('.done'))
            rank = json.loads(info_file.read_text())['rank_id']
            before = database.stat()
            item = {'export': export, 'profile': profile.name, 'device': device.name, 'rank': rank, 'database_present': True}
            with sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True, timeout=2) as connection:
                connection.execute('PRAGMA query_only=ON')
                deadline = time.monotonic() + 12
                connection.set_progress_handler(lambda: int(time.monotonic() > deadline), 5000)
                tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                item['master_table_present'] = 'AicpuMasterStreamHcclTask' in tables
                if item['master_table_present']:
                    first, last, count = connection.execute('SELECT MIN(timestamp),MAX(timestamp),COUNT(*) FROM AicpuMasterStreamHcclTask').fetchone()
                    item['master_records'] = count
                    if count:
                        absolute_last = Decimal(str(last)) + offset
                        item.update(last_relative_to_request50_start_ms=float((absolute_last - windows[-1]['start_ns']) / Decimal(1000000)), last_relative_to_first_event50_ms=float((absolute_last - windows[-1]['client_first_event_ns']) / Decimal(1000000)), last_relative_to_request50_end_ms=float((absolute_last - windows[-1]['end_ns']) / Decimal(1000000)))
            after = database.stat()
            item['database_stat_unchanged_during_read'] = (before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns)
            records.append(item)
assert len(records) <= 9
print(json.dumps({'read_only': True, 'kernel_launch': False, 'operation_repeated': False, 'node': node, 'observed_unix': time.time(), 'analysis_complete': False, 'rank_extents': records}))
