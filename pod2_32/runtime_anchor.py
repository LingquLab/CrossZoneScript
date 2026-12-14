"""在任务目录中建立 private 父挂载，阻止运行时绑定向源目录传播。"""
import ctypes
import json
import os
from pathlib import Path
import sys

import cleanup_image

BASE=Path('/home/cyj/verified32-sentinel')
MS_BIND=4096


def snapshot():
    rows=Path('/proc/self/mountinfo').read_text().splitlines()
    shared=sum(any(word.startswith('shared:') for word in row.split()[6:row.split().index('-')]) for row in rows)
    limit=Path('/proc/sys/fs/mount-max')
    task_mounts=sum(row.split()[4]==str(BASE) or row.split()[4].startswith(str(BASE)+'/') for row in rows)
    return dict(mounts=len(rows),task_mounts=task_mounts,shared_mounts=shared,mount_max=int(limit.read_text()) if limit.exists() else None,
                namespace=os.readlink('/proc/self/ns/mnt'))


def prepare():
    assert BASE.is_dir() and not BASE.is_symlink() and BASE.resolve().is_relative_to(Path('/home/cyj'))
    before=snapshot()
    mounted=any(row.split()[4]==str(BASE) for row in Path('/proc/self/mountinfo').read_text().splitlines())
    target=os.fsencode(BASE)
    if not mounted:
        result=cleanup_image.LIBC.mount(target,target,None,MS_BIND,None)
        if result:
            error=ctypes.get_errno();raise OSError(error,os.strerror(error),str(BASE))
    result=cleanup_image.LIBC.mount(None,target,None,cleanup_image.MS_PRIVATE|cleanup_image.MS_REC,None)
    if result:
        error=ctypes.get_errno();raise OSError(error,os.strerror(error),str(BASE))
    matches=[row.split() for row in Path('/proc/self/mountinfo').read_text().splitlines() if row.split()[4]==str(BASE)]
    assert matches and all(not word.startswith(('shared:','master:')) for word in matches[-1][6:matches[-1].index('-')]),'ANCHOR_NOT_PRIVATE'
    return dict(parent=str(BASE),before=before,after=snapshot(),created=not mounted)


if __name__=='__main__':
    try:
        info=prepare()
        if '--quiet' not in sys.argv:print(json.dumps(dict(runtime_anchor=info)))
    except Exception as error:
        print(json.dumps(dict(runtime_anchor_error=type(error).__name__,detail=str(error)[:250])))
        raise SystemExit(1)
