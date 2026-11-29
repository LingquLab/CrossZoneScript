"""Preserve oversized EP32 replies locally and shorten only queued summaries."""
import hashlib
import json
import pathlib
import sqlite3


SESSION = '8e05b21d-d1d6-407d-b916-1902c06557d2'
LIMIT = 1024


def decode(text):
    assert text.startswith('CROSS_ZONE\n')
    body = text.split('\n', 1)[1].strip()
    if body.startswith('```json\n') and body.endswith('```'):
        body = body[8:-3].strip()
    return json.loads(body)


def compact(database):
    backup = database.parent / 'outbox-originals'
    connection = sqlite3.connect(database, timeout=5)
    changed = []
    try:
        with connection:
            connection.execute('BEGIN IMMEDIATE')
            rows = connection.execute(
                'SELECT id,text FROM outbox WHERE sent=0 ORDER BY rowid LIMIT 100'
            ).fetchall()
            for event_id, original in rows:
                if len(original.encode('utf-8')) <= LIMIT:
                    continue
                event = decode(original)
                if (event.get('type') != 'RESULT' or
                        not event.get('task_id', '').startswith('ep32-') or
                        not isinstance(event.get('summary'), str)):
                    continue
                digest = hashlib.sha256(original.encode('utf-8')).hexdigest()
                relative = 'outbox-originals/' + digest + '.txt'
                event['summary'] = (
                    'Original evidence retained green-local: ' + relative +
                    '. Compact delivery preserves execution status; '
                    'read saved evidence separately before drawing test conclusions.'
                )
                replacement = 'CROSS_ZONE\n' + json.dumps(
                    event, ensure_ascii=True, separators=(',', ':'))
                if len(replacement.encode('utf-8')) > LIMIT:
                    continue
                backup.mkdir(exist_ok=True)
                saved = database.parent / relative
                if saved.exists():
                    assert saved.read_bytes() == original.encode('utf-8')
                else:
                    with saved.open('xb') as stream:
                        stream.write(original.encode('utf-8'))
                assert decode(replacement) == {**decode(original), 'summary': event['summary']}
                connection.execute(
                    'UPDATE outbox SET text=? WHERE id=? AND sent=0 AND text=?',
                    (replacement, event_id, original))
                changed.append(event['task_id'])
            sizes = connection.execute(
                'SELECT length(CAST(text AS BLOB)) FROM outbox '
                'WHERE sent=0 ORDER BY rowid LIMIT 4').fetchall()
        return {'compacted': len(changed), 'pending_first_bytes': [r[0] for r in sizes]}
    finally:
        connection.close()


if __name__ == '__main__':
    root = pathlib.Path.cwd().resolve()
    assert root.name == SESSION, 'Run only in the bound session state directory'
    database = root / 'bridge.sqlite3'
    assert database.is_file(), 'Session database not found; no changes made'
    print(json.dumps(compact(database), separators=(',', ':')))
