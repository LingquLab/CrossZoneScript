"""Rebuild profiling databases in private directories with bounded parallelism."""
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import sqlite3
import subprocess
import threading
import time

RUN = Path('/home/ma-user/.cache/glm52-prefill-f0e03742/prefill50-20261202-1/baseline-20261203-3')


def process(pid):
    directory = Path('/proc') / str(pid)
    try:
        fields = (directory / 'stat').read_text().rsplit(')', 1)[1].split()
        if fields[0] == 'Z' or directory.stat().st_uid != os.getuid():
            return None
        return dict(pid=pid, sid=int(fields[3]), ticks=fields[19],
                    executable=str((directory / 'exe').resolve()),
                    args=(directory / 'cmdline').read_bytes().decode(errors='replace').split(chr(0)))
    except (OSError, ValueError):
        return None


def signal_same(row, value):
    current = process(row['pid'])
    if current and (current['sid'], current['ticks']) == (row['sid'], row['ticks']):
        try:
            os.kill(row['pid'], value)
        except ProcessLookupError:
            pass


def stop_automatic_export(receipt):
    rows = [row for path in Path('/proc').glob('[0-9]*')
            if (row := process(int(path.name))) and row['sid'] == receipt['pgid']]
    for row in rows:
        if row['pid'] == receipt['pid']:
            assert row['ticks'] == receipt['start_ticks']
            assert Path(row['executable']).samefile('/usr/local/Ascend/cann-9.2.2/bin/msprof')
        else:
            assert any('/Ascend/' in arg and arg.endswith('/msprof.py') for arg in row['args']), 'Unexpected non-export process in task session'
    ordered = sorted(rows, key=lambda row: row['pid'] != receipt['pid'])
    for row in ordered:
        signal_same(row, signal.SIGTERM)
    def still_alive():
        return [row for row in rows
                if (current := process(row['pid'])) and current['ticks'] == row['ticks']]

    deadline = time.monotonic() + 10
    while still_alive():
        if time.monotonic() >= deadline:
            for row in rows:
                signal_same(row, signal.SIGKILL)
            break
        time.sleep(1)
    deadline = time.monotonic() + 5
    while still_alive() and time.monotonic() < deadline:
        time.sleep(1)
    assert not still_alive(), 'Automatic export processes have not retired'
    return [row['pid'] for row in rows]


def exported_databases(profile):
    result = []
    for path in profile.rglob('*.db'):
        if 'sqlite' in path.relative_to(profile).parts:
            continue
        try:
            with sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True) as db:
                tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if {'TASK', 'COMMUNICATION_OP', 'COMMUNICATION_TASK_INFO', 'STRING_IDS'} <= tables:
                    count = db.execute('SELECT count(*) FROM COMMUNICATION_OP').fetchone()[0]
                    result.append(dict(path=str(path), bytes=path.stat().st_size, communication_ops=count))
        except sqlite3.Error:
            continue
    return result


def main():
    receipt = json.loads((RUN / 'launch-receipt.json').read_text())
    boot = hashlib.sha256(Path('/proc/sys/kernel/random/boot_id').read_bytes().strip()).hexdigest()
    assert boot == receipt['boot_sha256']
    profiles = sorted((RUN / 'app-profile').glob('PROF_*'))
    assert len(profiles) == 8
    work = RUN / 'parallel-export-1'
    work.mkdir(exist_ok=False)
    stopped = stop_automatic_export(receipt)
    state = dict(status='PREPARING', pid=os.getpid(), boot_sha256=boot,
                 stopped_verified_export_pids=stopped, kernel_launch=False,
                 workers=4, profiles={}, started_unix=time.time())
    lock = threading.Lock()

    def save():
        temporary = work / 'status.tmp'
        temporary.write_text(json.dumps(state))
        temporary.replace(work / 'status.json')

    save()
    copies = []
    for source in profiles:
        destination = work / source.name
        counts = dict(linked_files=0, copied_files=0, raw_bytes=0)

        def copy(source_file, target_file):
            original = Path(source_file)
            size = original.stat().st_size
            counts['raw_bytes'] += size
            if size >= 1024 * 1024 and original.suffix not in ('.json', '.log'):
                os.link(source_file, target_file)
                counts['linked_files'] += 1
            else:
                shutil.copy2(source_file, target_file)
                counts['copied_files'] += 1
            return target_file

        def ignore(directory, names):
            return [name for name in names
                    if name in ('sqlite', 'mindstudio_profiler_output', 'summary', 'timeline')
                    or name.endswith('.db') or '.db-' in name]

        shutil.copytree(source, destination, copy_function=copy, ignore=ignore)
        copies.append(destination)
        state['profiles'][source.name] = dict(status='STAGED', source=str(source), **counts)
        save()
    state['status'] = 'EXPORTING'
    save()

    def export(profile):
        command = 'source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1; exec /usr/local/Ascend/cann-9.2.2/bin/msprof --export=on --type=db --output="$1"'
        with (work / (profile.name + '.log')).open('wb') as log:
            child = subprocess.Popen(['/bin/bash', '-c', command, 'bash', str(profile)],
                                     stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                     start_new_session=True)
            with lock:
                state['profiles'][profile.name].update(status='RUNNING', pid=child.pid)
                save()
            try:
                code = child.wait(timeout=3300)
            except subprocess.TimeoutExpired:
                os.killpg(child.pid, signal.SIGTERM)
                try:
                    child.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    os.killpg(child.pid, signal.SIGKILL)
                    child.wait(timeout=15)
                code = child.returncode
        databases = exported_databases(profile)
        valid = code == 0 and len(databases) == 1 and databases[0]['communication_ops'] > 0
        with lock:
            state['profiles'][profile.name].update(status='PASS' if valid else 'FAIL',
                                                   exit_code=code, databases=databases,
                                                   finished_unix=time.time())
            save()

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(export, profile) for profile in copies]
        for future in futures:
            future.result()
    state['status'] = 'PASS' if all(row['status'] == 'PASS' for row in state['profiles'].values()) else 'FAIL'
    state['finished_unix'] = time.time()
    save()
    print(json.dumps(state))


if __name__ == '__main__':
    main()
