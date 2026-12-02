"""pidfd_open shim for Python built against old headers on x86_64 Linux."""
SHIM = '''
import os as _pidfd_os
if not hasattr(_pidfd_os, 'pidfd_open'):
    import ctypes as _pidfd_ctypes
    import platform as _pidfd_platform
    if _pidfd_platform.system() != 'Linux' or _pidfd_platform.machine() != 'x86_64':
        raise RuntimeError('pidfd shim requires verified Linux x86_64')
    _pidfd_libc = _pidfd_ctypes.CDLL(None, use_errno=True)
    _pidfd_libc.syscall.restype = _pidfd_ctypes.c_long
    def _pidfd_open(pid, flags=0):
        result = _pidfd_libc.syscall(_pidfd_ctypes.c_long(434), _pidfd_ctypes.c_int(pid), _pidfd_ctypes.c_uint(flags))
        if result < 0:
            error = _pidfd_ctypes.get_errno()
            raise OSError(error, _pidfd_os.strerror(error))
        return result
    _pidfd_os.pidfd_open = _pidfd_open
'''

def patch_guard(source):
    # Preserve a module docstring and any future imports at the start.
    import ast
    tree=ast.parse(source);end=0
    for i,node in enumerate(tree.body):
        if (i==0 and isinstance(node,ast.Expr) and isinstance(node.value,ast.Constant) and isinstance(node.value.value,str)) or (isinstance(node,ast.ImportFrom) and node.module=='__future__'):
            end=node.end_lineno
        else:break
    lines=source.splitlines(keepends=True)
    return ''.join(lines[:end])+SHIM+''.join(lines[end:])
