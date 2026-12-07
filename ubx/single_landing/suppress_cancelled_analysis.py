"""Archive unsent output from the user-cancelled analysis to unblock later receipts."""
import hashlib
import json
from pathlib import Path
import sqlite3


task_id = 'ep32-receiver-info-sync-analysis'
database = Path('bridge.sqlite3')
assert database.is_file()
connection = sqlite3.connect(database, timeout=10)
connection.row_factory = sqlite3.Row


def envelope(text):
    prefix = 'CROSS_ZONE\n```json\n'
    if text.startswith(prefix):
        return json.loads(text[len(prefix):].rsplit('```', 1)[0])
    assert text.startswith('CROSS_ZONE\n')
    return json.loads(text.split('\n', 1)[1])


removed = []
with connection:
    connection.execute('BEGIN IMMEDIATE')
    for row in connection.execute('SELECT * FROM outbox WHERE sent=0 ORDER BY rowid').fetchall():
        event = envelope(row['text'])
        if event.get('task_id') != task_id or event.get('iteration') != 1:
            continue
        assert event['type'] == 'RESULT'
        task = connection.execute('SELECT state FROM tasks WHERE task_id=? AND iteration=1', (task_id,)).fetchone()
        assert task and task['state'] in ('PASS', 'FAIL', 'BLOCKED', 'NEEDS_HUMAN', 'CANCELLED', 'TIMED_OUT')
        archive = Path('suppressed-outbox')
        archive.mkdir(exist_ok=True)
        text = json.dumps(dict(row), ensure_ascii=False, indent=2).encode('utf-8')
        destination = archive / (hashlib.sha256(row['id'].encode()).hexdigest() + '.json')
        if destination.exists():
            assert destination.read_bytes() == text
        else:
            destination.write_bytes(text)
        connection.execute('DELETE FROM outbox WHERE id=? AND sent=0', (row['id'],))
        removed.append({'task_id': task_id, 'bytes': len(row['text'].encode('utf-8'))})

pending = []
for row in connection.execute('SELECT text FROM outbox WHERE sent=0 ORDER BY rowid LIMIT 5'):
    event = envelope(row['text'])
    pending.append({'task_id': event.get('task_id'), 'type': event['type'],
                    'bytes': len(row['text'].encode('utf-8'))})
connection.close()
print(json.dumps({'suppressed': removed, 'remaining_head': pending,
                  'raw_output_preserved_locally': True}, separators=(',', ':')))
