"""Back up old pending Bridge notifications, preserve receipts, then check host188 SSH.

The user authorized dropping previous queued requests/notifications. Task
cancellation stays with protocol CANCEL; this worker never rewrites task state.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import time
import uuid

SESSION='85a94db2-3a94-40ae-9a34-715a35632a19'
CURRENT='ep16-transport-reset-and-188-check'
TERMINAL={'PASS','FAIL','BLOCKED','NEEDS_HUMAN','CANCELLED','TIMED_OUT'}


def event_body(text):
    body=text.removeprefix('CROSS_ZONE\n').strip()
    if body.startswith('```json\n') and body.endswith('\n```'):body=body[8:-4]
    try:return json.loads(body)
    except ValueError:return {}


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    assert args.get('drop_old_notifications') is True and args.get('cancel_old_requests') is True
    root=Path.cwd();assert root.name==SESSION and (root/'bridge.sqlite3').is_file()
    db=sqlite3.connect(root/'bridge.sqlite3',timeout=15);db.row_factory=sqlite3.Row
    deadline=time.monotonic()+35
    while True:
        active=[dict(row) for row in db.execute('SELECT task_id,iteration,state FROM tasks WHERE task_id<>?',(CURRENT,)) if row['state'] not in TERMINAL]
        if not active or time.monotonic()>=deadline:break
        time.sleep(.5)
    directory=root/'transport-recovery';directory.mkdir(exist_ok=True)
    backup=directory/('reset-before-188-'+uuid.uuid4().hex+'.json')
    dropped=[]
    try:
        db.execute('BEGIN IMMEDIATE')
        pending=db.execute('SELECT * FROM outbox WHERE sent=0 ORDER BY rowid').fetchall()
        selected=[]
        for row in pending:
            event=event_body(row['text'])
            if event.get('task_id')==CURRENT or event.get('type')=='OPEN':continue
            selected.append(dict(row))
        with backup.open('x',encoding='utf-8') as out:json.dump(selected,out,ensure_ascii=False)
        for row in selected:
            changed=db.execute('DELETE FROM outbox WHERE id=? AND sent=0 AND text=?',(row['id'],row['text'])).rowcount
            if changed:
                event=event_body(row['text']);dropped.append({'type':event.get('type'),'task_id':event.get('task_id')})
        db.commit()
    except Exception:
        db.rollback();raise
    remaining=db.execute('SELECT count(*) FROM outbox WHERE sent=0').fetchone()[0]
    db.close()
    result={'transport_reset':True,'old_requests_still_active':active,'old_notifications_backed_up':len(dropped),
            'pending_notifications':remaining,'backup':str(backup.relative_to(root)),'execution_receipts_preserved':True}
    if not active:
        win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe';ssh=str(win) if win.exists() else shutil.which('ssh')
        probe=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes','root@90.90.93.188','hostname'],capture_output=True,timeout=25)
        Path('ep16-fresh188-ssh.green.log').write_bytes(probe.stdout+probe.stderr)
        result['host188_ssh']={'exit_code':probe.returncode,'hostname':probe.stdout.decode(errors='replace').strip()[:80]}
    print(json.dumps(result,separators=(',',':')))


if __name__=='__main__':main()
