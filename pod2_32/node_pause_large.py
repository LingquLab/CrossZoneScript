"""暂停本次 BS1024 测试；仅终止带精确 case 标记的本任务进程。"""
import json
import os
from pathlib import Path
import re
import signal
import sys
import time

ROOT = Path('/home/cyj/combine32-compare')
SCOPE = ROOT / 'randomshift1215large'
CASE = re.compile(r'(pr3|sentinel)-32p-bs1024-randomshift1215large-(perf|profile)-mte')


def processes():
    result = {}
    for entry in Path('/proc').iterdir():
        if not entry.name.isdigit():
            continue
        try:
            raw = (entry / 'stat').read_text().rsplit(')', 1)[1].split()
            result[int(entry.name)] = dict(ppid=int(raw[1]), start=raw[19], state=raw[0],
                args=(entry / 'cmdline').read_bytes().decode(errors='replace').split('\0')[:-1])
        except (OSError, ValueError, IndexError):
            pass
    return result


def matches(args):
    text = ' '.join(args)
    if str(ROOT) not in text:
        return False
    return bool(CASE.search(text)) or (str(SCOPE / 'recipe/bench.py') in args and
        '--tokens' in args and args.index('--tokens') + 1 < len(args) and args[args.index('--tokens') + 1] == '1024')


def terminate(snapshot, selected):
    def alive():
        current = processes()
        return {pid for pid in selected if pid in current and current[pid]['start'] == snapshot[pid]['start'] and current[pid]['state'] != 'Z'}
    for sig, seconds in ((signal.SIGTERM, 8), (signal.SIGKILL, 6)):
        for pid in alive():
            try:
                os.kill(pid, sig)
            except ProcessLookupError:
                pass
        deadline = time.monotonic() + seconds
        while alive() and time.monotonic() < deadline:
            time.sleep(.2)
    return sorted(alive())


def main():
    SCOPE.mkdir(parents=True, exist_ok=True)
    (SCOPE / 'BS1024.PAUSED').write_text('Paused by user; export BS512 only.\n')
    snapshot = processes()
    roots = {pid for pid, info in snapshot.items() if pid != os.getpid() and matches(info['args'])}
    selected = set(roots)
    while True:
        children = {pid for pid, info in snapshot.items() if info['ppid'] in selected}
        if children <= selected:
            break
        selected |= children
    assert os.getpid() not in selected
    stages = set()
    for pid in selected:
        try:
            root = (Path('/proc') / str(pid) / 'root').resolve(strict=True)
            if root.name == 'rootfs' and root.parent.parent == Path('/home/cyj/verified32-sentinel') and root.parent.name.startswith('.image-run.'):
                stages.add(root.parent)
        except OSError:
            pass
    remaining = terminate(snapshot, selected) if selected else []
    assert not remaining, 'BS1024_TASK_PROCESSES_REMAIN'
    cleanup = []
    if stages:
        sys.path.insert(0, str(ROOT / 'recipe'))
        import cleanup_image
        for stage in sorted(stages):
            result = cleanup_image.cleanup(stage)
            assert result['after'] == 0, 'BS1024_TASK_MOUNTS_REMAIN'
            cleanup.append(dict(stage=str(stage), after=result['after'], retained=result.get('retain_directory', False)))
    assert not any(matches(info['args']) for pid, info in processes().items() if pid != os.getpid())
    print(json.dumps(dict(stage='BS1024_PAUSED', task_processes=0, terminated=len(selected), cleanup=cleanup)), flush=True)
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as error:
        print(json.dumps(dict(stage='BS1024_PAUSE_FAILED', error=type(error).__name__, detail=str(error)[:300])), flush=True)
        raise SystemExit(1)
