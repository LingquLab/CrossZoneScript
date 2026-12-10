"""Back up and remove only cancelled server184 dependency-check notifications.

The Bridge owns delivery. This recovery operates in its session directory and
retains the original outbox rows locally before removing them from retry.
"""
import argparse
import json
import sqlite3
from pathlib import Path

SESSION = '85a94db2-3a94-40ae-9a34-715a35632a19'
TASK = 'ep16-urma-sge-probe-184-deps'

def repair(root):
    assert root.name == SESSION and (root / 'bridge.sqlite3').is_file()
    db = sqlite3.connect(root / 'bridge.sqlite3', timeout=15)
    db.row_factory = sqlite3.Row
    removed = []
    try:
        db.execute('BEGIN IMMEDIATE')
        rows = db.execute('SELECT * FROM outbox WHERE sent=0 ORDER BY rowid').fetchall()
        for row in rows:
            body = row['text'].removeprefix('CROSS_ZONE\n').strip()
            if body.startswith('```json\n') and body.endswith('\n```'):
                body = body[8:-4]
            try:
                event = json.loads(body)
            except ValueError:
                continue
            if (event.get('task_id'), event.get('iteration')) != (TASK, 3):
                continue
            directory = root / 'transport-recovery'
            directory.mkdir(exist_ok=True)
            # Derive the filename from the fixed task rather than an outbox ID.
            backup = directory / ('cancelled-deps3-' + str(len(removed)) + '.json')
            original = json.dumps(dict(row), ensure_ascii=False)
            if backup.exists():
                assert backup.read_text(encoding='utf-8') == original
            else:
                with backup.open('x', encoding='utf-8') as stream:
                    stream.write(original)
            changed = db.execute('DELETE FROM outbox WHERE id=? AND sent=0 AND text=?',
                                 (row['id'], row['text'])).rowcount
            assert changed == 1
            removed.append({'kind': event.get('type'), 'bytes': len(row['text'].encode())})
        pending = db.execute('SELECT COUNT(*) FROM outbox WHERE sent=0').fetchone()[0]
        db.commit()
        return {'removed': removed, 'remaining_pending': pending, 'backup_dir': 'transport-recovery'}
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True)
    parser.parse_args()
    print(json.dumps(repair(Path.cwd()), separators=(',', ':')))

if __name__ == '__main__':
    main()
