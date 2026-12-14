"""卸载本任务的镜像视图；EBUSY 时分离挂载并保留写层。"""
import ctypes
import errno
import json
import os
from pathlib import Path
import re
import sys

PARENT=Path('/home/cyj/verified32-sentinel')
MS_REC=1<<14
MS_PRIVATE=1<<18
MNT_DETACH=2
UMOUNT_NOFOLLOW=8
LIBC=ctypes.CDLL(None,use_errno=True)
LIBC.mount.argtypes=[ctypes.c_char_p,ctypes.c_char_p,ctypes.c_char_p,ctypes.c_ulong,ctypes.c_void_p]
LIBC.mount.restype=ctypes.c_int
LIBC.umount2.argtypes=[ctypes.c_char_p,ctypes.c_int]
LIBC.umount2.restype=ctypes.c_int


def entries(stage):
    prefix=str(stage)
    result=[]
    for line in Path('/proc/self/mountinfo').read_text().splitlines():
        fields=line.split()
        target=re.sub(r'\\([0-7]{3})',lambda m:chr(int(m.group(1),8)),fields[4])
        if target==prefix or target.startswith(prefix+'/'):
            result.append(dict(id=int(fields[0]),parent=int(fields[1]),target=target,filesystem=fields[fields.index('-')+1]))
    return result


def scoped_target(stage,target):
    path=Path(target)
    assert path==stage or path.is_relative_to(stage),'MOUNT_TARGET_OUTSIDE_TASK'
    assert path.resolve().is_relative_to(stage),'MOUNT_TARGET_RESOLVES_OUTSIDE_TASK'
    return os.fsencode(target)


def cleanup(stage):
    assert stage.parent==PARENT and stage.name.startswith('.image-run.') and not stage.is_symlink()
    before=entries(stage)
    if not before:return dict(before=0,after=0,lazy_detached=0,retain_directory=False)
    # 先把本地视图变为 private，再卸载，防止传播到源挂载。
    ids={row['id'] for row in before}
    roots=[row for row in before if row['parent'] not in ids]
    for row in roots:
        result=LIBC.mount(None,scoped_target(stage,row['target']),None,MS_REC|MS_PRIVATE,None)
        if result:
            error=ctypes.get_errno()
            return dict(before=len(before),after=len(entries(stage)),error='MAKE_PRIVATE_FAILED',errno=error,message=os.strerror(error))
    failures=[]
    detached=[]
    for _ in range(256):
        current=entries(stage)
        if not current:
            retain=bool(detached)
            if retain:
                (stage/'.deferred-cleanup.json').write_text(json.dumps(dict(detached_mounts=detached,
                    reason='Mounts detached after EBUSY; preserve overlay upper/work until outstanding references close'),indent=2))
            return dict(before=len(before),after=0,lazy_detached=len(detached),retain_directory=retain,
                        deferred_directory=str(stage) if retain else None,errors=failures[-6:])
        parents={row['parent'] for row in current}
        leaves=[row for row in current if row['id'] not in parents]
        assert leaves,'MOUNT_TREE_HAS_NO_LEAF'
        progress=False
        for row in sorted(leaves,key=lambda r:(len(r['target']),r['id']),reverse=True):
            target=scoped_target(stage,row['target'])
            result=LIBC.umount2(target,UMOUNT_NOFOLLOW)
            error=ctypes.get_errno() if result else 0
            if result and error==errno.EBUSY:
                # 仅分离这个任务的别名；已有引用继续有效，写层留在 /home/cyj。
                result=LIBC.umount2(target,MNT_DETACH|UMOUNT_NOFOLLOW)
                if result:error=ctypes.get_errno()
                else:detached.append(row)
            if not result:
                if error:failures.append(dict(target=row['target'],errno=error,message=os.strerror(error),action='detached'))
                progress=True
                break
            failures.append(dict(target=row['target'],errno=error,message=os.strerror(error),action='failed'))
        if not progress:return dict(before=len(before),after=len(entries(stage)),errors=failures[-6:],lazy_detached=len(detached))
    return dict(before=len(before),after=len(entries(stage)),error='CLEANUP_LIMIT',lazy_detached=len(detached))


if __name__=='__main__':
    try:
        result=cleanup(Path(sys.argv[1]))
        print(json.dumps(dict(image_cleanup=result)))
        sys.exit(0 if result['after']==0 else 1)
    except Exception as error:
        print('IMAGE_CLEANUP_ERROR',type(error).__name__,str(error)[:180])
        sys.exit(1)
