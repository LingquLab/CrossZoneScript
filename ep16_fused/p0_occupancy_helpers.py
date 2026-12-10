import concurrent.futures, pathlib, re, subprocess, time
def identity(pid):
    try:
        p = pathlib.Path('/proc') / str(pid)
        f = (p / 'stat').read_text().split(') ', 1)[1].split()
        return {'pid': pid, 'ppid': int(f[1]), 'start': f[19], 'state': f[0], 'comm': (p / 'comm').read_text().strip()}
    except (OSError, ValueError, IndexError):
        return None

def snapshot():
    rows = {}
    for p in pathlib.Path('/proc').iterdir():
        if p.name.isdigit():
            row = identity(int(p.name))
            if row:
                rows[row['pid']] = row
    return rows

def descendants(parent, rows):
    pending = [parent]
    found = set()
    while pending:
        p = pending.pop()
        children = [pid for pid, row in rows.items() if row['ppid'] == p and pid not in found]
        found.update(children)
        pending.extend(children)
    return found

def query(i):
    p = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(i)], capture_output=True, text=True, timeout=12)
    if p.returncode:
        return {'device': i, 'query_error': p.returncode}
    return {'device': i, 'pids': [int(x) for x in re.findall('Process id\\s*:\\s*(\\d+)', p.stdout)]}

def foreign_npu_processes(launcher):
    if not hasattr(foreign_npu_processes, 'known'):
        foreign_npu_processes.known = {}
        foreign_npu_processes.missing = {}
    known = foreign_npu_processes.known
    missing = foreign_npu_processes.missing
    before = snapshot()
    own_before = descendants(launcher, before) | {launcher}
    for pid in own_before:
        if pid in before:
            known[pid] = before[pid]['start']
    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
        devices = list(pool.map(query, range(16)))
    after = snapshot()
    own_after = descendants(launcher, after) | {launcher}
    for pid in own_after:
        if pid in after:
            known[pid] = after[pid]['start']
    foreign = []
    for row in devices:
        if row.get('query_error'):
            foreign.append(row)
            continue
        for pid in row['pids']:
            current = after.get(pid)
            if pid in own_before or pid in own_after:
                continue
            if pid in known and (current is None or current['start'] == known[pid]):
                continue
            if current is None:
                missing[pid] = missing.get(pid, 0) + 1
                if missing[pid] < 3:
                    continue
                foreign.append({'device': row['device'], 'pid': pid, 'classification': 'unresolved_occupancy_after_three_samples'})
            else:
                foreign.append({'device': row['device'], 'pid': pid, 'identity': current})
    return foreign