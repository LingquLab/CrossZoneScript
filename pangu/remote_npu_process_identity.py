"""Identify current NPU occupants from scoped /proc metadata without exporting raw arguments."""
import concurrent.futures
import datetime
import json
import os
import pathlib
import pwd
import re
import socket
import subprocess
import time

proc = pathlib.Path('/proc')


def device(index):
    try:
        result = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(index)],
            capture_output=True, text=True, timeout=8)
        pids = sorted(set(map(int, re.findall(r'Process id\s*:\s*(\d+)', result.stdout))))
        state = 'unknown' if result.returncode else ('busy' if pids else
            'idle' if re.search(r'NPU ID\s*:\s*' + str(index) + r'(?:\s|$)', result.stdout) else 'unknown')
        return {'device': index, 'state': state, 'pids': pids}
    except (OSError, subprocess.TimeoutExpired) as error:
        return {'device': index, 'state': 'unknown', 'pids': [], 'error': type(error).__name__}


with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
    devices = list(pool.map(device, range(8)))
reported_pids = sorted({pid for entry in devices for pid in entry['pids']})
mapping = {pid: pid for pid in reported_pids if (proc / str(pid)).is_dir()}
missing = set(reported_pids) - set(mapping)
if missing:
    deadline = time.monotonic() + 3
    for directory in proc.iterdir():
        if not directory.name.isdecimal() or time.monotonic() >= deadline:
            continue
        try:
            text = (directory / 'status').read_text()
            found = re.search(r'^NSpid:\s*(.+)$', text, re.M)
            if found:
                for namespace_pid in map(int, found.group(1).split()):
                    if namespace_pid in missing:
                        mapping[namespace_pid] = int(directory.name)
        except (OSError, ValueError):
            pass
boot = int(re.search(r'^btime\s+(\d+)', (proc / 'stat').read_text(), re.M).group(1))
ticks = os.sysconf('SC_CLK_TCK')


def metadata(pid):
    directory = proc / str(pid)
    try:
        status = (directory / 'status').read_text()
        uid = int(re.search(r'^Uid:\s*(\d+)', status, re.M).group(1))
        stat = (directory / 'stat').read_text().rsplit(')', 1)[1].split()
        arguments = (directory / 'cmdline').read_bytes()[:16384].decode(errors='replace').split('\0')
        arguments = [value for value in arguments if value]
        try:
            cwd = os.readlink(directory / 'cwd')
        except OSError:
            cwd = None
        joined = '\n'.join(arguments + [cwd or '']).lower()
        signatures = [name for name, marker in (
            ('pangu_path', 'pangu'), ('pretrain_gpt', 'pretrain_gpt'),
            ('pretrain_pangu', 'pretrain_pangu'), ('torchrun', 'torchrun'),
            ('torch_distributed', 'torch.distributed'), ('moonep', 'moonep'),
            ('dispatch_hot_loop', 'dispatch_hot_loop'), ('msprof', 'msprof')) if marker in joined]
        entrypoints = [pathlib.PurePosixPath(value).name[:128] for value in arguments[1:]
                      if value.endswith(('.py', '.sh')) and not value.startswith('-')][:2]
        modules = [arguments[index + 1][:100] for index, value in enumerate(arguments[:-1])
                   if value == '-m' and re.fullmatch(r'[A-Za-z0-9_.]+', arguments[index + 1])][:2]
        try:
            user = pwd.getpwuid(uid).pw_name
        except KeyError:
            user = str(uid)
        started = boot + int(stat[19]) / ticks
        return {'pid': pid, 'ppid': int(stat[1]), 'uid': uid, 'user': user,
            'same_login_uid': uid == os.getuid(), 'state': stat[0],
            'started_at': datetime.datetime.fromtimestamp(started, datetime.timezone.utc).isoformat(),
            'elapsed_seconds': round(time.time() - started),
            'cpu_seconds': round((int(stat[11]) + int(stat[12])) / ticks, 2),
            'executable': pathlib.PurePosixPath(arguments[0]).name[:128] if arguments else None,
            'entrypoints': entrypoints, 'modules': modules, 'cwd': cwd[:300] if cwd else None,
            'workload_signatures': signatures,
            'prior_task_path_matches': [name for name in ('pangu_pr228_clock', 'tilexr_moonep_validation')
                                       if name in joined]}
    except (OSError, ValueError, IndexError, AttributeError) as error:
        return {'pid': pid, 'metadata_error': type(error).__name__}


processes = []
ancestor_metadata = {}
for reported_pid in reported_pids[:16]:
    visible_pid = mapping.get(reported_pid)
    item = {'reported_npu_pid': reported_pid,
            'devices': [entry['device'] for entry in devices if reported_pid in entry['pids']]}
    if visible_pid is None:
        item['identification'] = 'not_visible_in_current_pid_namespace'
    else:
        item.update(metadata(visible_pid))
        ancestors = []
        parent = item.get('ppid', 0)
        seen = {visible_pid}
        for _ in range(4):
            if parent <= 1 or parent in seen:
                break
            seen.add(parent)
            if parent not in ancestor_metadata:
                if len(ancestor_metadata) >= 8:
                    break
                ancestor_metadata[parent] = metadata(parent)
            ancestor = ancestor_metadata[parent]
            ancestors.append(parent)
            parent = ancestor.get('ppid', 0)
        item['ancestor_pids'] = ancestors
    processes.append(item)
print(json.dumps({'read_only': True, 'checked_at': datetime.datetime.now(datetime.timezone.utc).isoformat(),
    'hostname': socket.gethostname(), 'login_uid': os.getuid(), 'login_user': pwd.getpwuid(os.getuid()).pw_name,
    'devices': devices, 'processes': processes, 'ancestors': list(ancestor_metadata.values()),
    'reported_process_count': len(reported_pids),
    'processes_truncated': len(reported_pids) > 16, 'processes_signalled': False}))
