"""只卸载指定的本任务临时镜像挂载，逐次重读 mountinfo。"""
import json
from pathlib import Path
import re
import subprocess as sp
import sys

PARENT = Path('/home/cyj/verified32-sentinel')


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
    failures = []
    for _ in range(256):
        current = entries(stage)
        if not current:
            return dict(before=len(before), after=0, targets=sorted({r['target'] for r in before})[:12])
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
            return dict(before=len(before), after=len(entries(stage)), failures=failures[-6:])
    return dict(before=len(before), after=len(entries(stage)), failures=['CLEANUP_LIMIT'])


if __name__ == '__main__':
    try:
        result = cleanup(Path(sys.argv[1]))
        print(json.dumps(dict(image_cleanup=result)))
        sys.exit(0 if result['after'] == 0 else 1)
    except Exception as error:
        print('IMAGE_CLEANUP_ERROR', type(error).__name__, str(error)[:160])
        sys.exit(1)
