"""Archive and remove pending messages for one stopped Bridge session."""
import argparse
import datetime
import hashlib
import json
import pathlib
import sqlite3

SESSION = '6473bca2-ed0c-42ed-84f2-fd3ded11f60b'
DEFAULT = pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state') / SESSION


def repair(root):
    root = pathlib.Path(root).resolve()
    if root.name != SESSION:
        raise ValueError('Refusing a different session directory')
    database = root / 'bridge.sqlite3'
    if not database.is_file():
        raise FileNotFoundError(database)
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    archive = root / ('outbox-backup-' + stamp)
    archive.mkdir()
    with sqlite3.connect(database, timeout=10) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute('BEGIN IMMEDIATE')
        try:
            rows = [dict(row) for row in conn.execute('SELECT * FROM outbox WHERE sent=0 ORDER BY created,id')]
            untouched = {table: [tuple(row) for row in conn.execute('SELECT * FROM ' + table)]
                         for table in ('meta', 'inbox', 'tasks')}
            sent = [tuple(row) for row in conn.execute('SELECT * FROM outbox WHERE sent<>0')]
            # Separate reader includes committed WAL content while our lock prevents writes.
            with sqlite3.connect(database.as_uri() + '?mode=ro', uri=True) as source:
                with sqlite3.connect(archive / 'bridge.sqlite3') as target:
                    source.backup(target)
                    if target.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                        raise RuntimeError('Database backup integrity check failed')
                    saved = target.execute('SELECT * FROM outbox WHERE sent=0 ORDER BY created,id').fetchall()
                    if saved != [tuple(row.values()) for row in rows]:
                        raise RuntimeError('Pending messages differ from backup')
            export = archive / 'unsent.json'
            export.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding='utf-8')
            if json.loads(export.read_text(encoding='utf-8')) != rows:
                raise RuntimeError('Message backup verification failed')
            manifest = {'session_id': SESSION, 'pending_count': len(rows), 'sha256': {
                p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                for p in (archive / 'bridge.sqlite3', export)}}
            (archive / 'manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
            conn.execute('DELETE FROM outbox WHERE sent=0')
            for table, before in untouched.items():
                if [tuple(row) for row in conn.execute('SELECT * FROM ' + table)] != before:
                    raise RuntimeError('Unexpected change to ' + table)
            if [tuple(row) for row in conn.execute('SELECT * FROM outbox WHERE sent<>0')] != sent:
                raise RuntimeError('Unexpected change to sent messages')
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
    return {'status': 'ARCHIVED_AND_REMOVED', 'removed': len(rows), 'backup': str(archive)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state-dir', type=pathlib.Path, default=DEFAULT)
    args = parser.parse_args()
    print(json.dumps(repair(args.state_dir), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
