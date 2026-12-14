"""只卸载指定的本任务临时镜像挂载，逐次重读 mountinfo。"""
import json
import os
from pathlib import Path
import re
import signal
import subprocess as sp
import sys
import time

PARENT = Path('/home/cyj/verified32-sentinel')


def owned_process(pid, stage):
    """用 chroot 根目录和 starttime 识别本次镜像留下的进程。"""
    if pid == os.getpid():
        return None
    directory = Path('/proc') / str(pid)
    try:
        root = os.readlink(directory / 'root').removesuffix(' (deleted)')
        expected = str(stage / 'rootfs')
        if root != expected and not root.startswith(expected + '/'):
            return None
        fields = (directory / 'stat').read_text().rsplit(')', 1)[1].split()
        return dict(pid=pid, starttime=fields[19], ppid=int(fields[1]), comm=(directory / 'comm').read_text().strip())
    except (OSError, IndexError):
        return None


def reap_owned(stage):
    processes = [row for directory in Path('/proc').iterdir() if directory.name.isdigit()
                 if (row := owned_process(int(directory.name), stage))]
    descriptors = []
    for row in processes:
        fd = None
        try:
            fd = os.pidfd_open(row['pid'])
            current = owned_process(row['pid'], stage)
            if current is None or current['starttime'] != row['starttime']:
                os.close(fd)
                continue
            signal.pidfd_send_signal(fd, signal.SIGTERM)
            descriptors.append((fd, row))
        except ProcessLookupError:
            if fd is not None:
                os.close(fd)
            continue
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline and any(owned_process(row['pid'], stage) for _, row in descriptors):
        time.sleep(0.1)
    forced = 0
    for fd, row in descriptors:
        try:
            current = owned_process(row['pid'], stage)
            if current and current['starttime'] == row['starttime']:
                signal.pidfd_send_signal(fd, signal.SIGKILL)
                forced += 1
        except ProcessLookupError:
            pass
        finally:
            os.close(fd)
    if descriptors:
        time.sleep(0.2)
    return dict(terminated=[{k:row[k] for k in ('pid','ppid','comm')} for _, row in descriptors], forced=forced)


def entries(stage):
    prefix = str(stage)
    result = []
    for line in Path('/proc/self/mountinfo').read_text().splitlines():
        fields = line.split()
        target = re.sub(r'\\([0-7]{3})', lambda m: chr(int(m.group(1), 8)), fields[4])
        if target == prefix or target.startswith(prefix + '/'):
            result.append(dict(id=int(fields[0]), parent=int(fields[1]), target=target,
                               filesystem=fields[fields.index('-') + 1]))
    return result


def cleanup(stage):
    assert stage.parent == PARENT and stage.name.startswith('.image-run.') and not stage.is_symlink()
    before = entries(stage)
    processes = reap_owned(stage)
    failures = []
    for _ in range(256):
        current = entries(stage)
        if not current:
            return dict(before=len(before), after=0, processes=processes, targets=sorted({r['target'] for r in before})[:12])
        parents = {row['parent'] for row in current}
        leaves = [row for row in current if row['id'] not in parents]
        assert leaves, 'MOUNT_TREE_HAS_NO_LEAF'
        progress = False
        for row in sorted(leaves, key=lambda r: (len(r['target']), r['id']), reverse=True):
            unmount = sp.run(['umount', '--', row['target']], capture_output=True, text=True, timeout=12)
            if unmount.returncode == 0:
                progress = True
                break
            failures.append(dict(target=row['target'], code=unmount.returncode))
        if not progress:
            return dict(before=len(before), after=len(entries(stage)), processes=processes, failures=failures[-6:])
    return dict(before=len(before), after=len(entries(stage)), failures=['CLEANUP_LIMIT'])


if __name__ == '__main__':
    try:
        result = cleanup(Path(sys.argv[1]))
        print(json.dumps(dict(image_cleanup=result)))
        sys.exit(0 if result['after'] == 0 else 1)
    except Exception as error:
        print('IMAGE_CLEANUP_ERROR', type(error).__name__, str(error)[:160])
        sys.exit(1)
