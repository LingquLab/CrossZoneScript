"""Isolate device0 bootstrap MR registration across the eight local NICs."""
import ctypes as c
import json
import pathlib
import re
import subprocess


def idle():
    p = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', '0'],
                       text=True, capture_output=True, timeout=15)
    assert p.returncode == 0 and 'No process in device.' in p.stdout


idle()
acl = c.CDLL('libascendcl.so', use_errno=True)
hal = c.CDLL('libascend_hal.so', use_errno=True)
verbs = c.CDLL('libibverbs.so.1', use_errno=True)


def bind(lib, name, result, *args):
    fn = getattr(lib, name)
    fn.restype, fn.argtypes = result, list(args)
    return fn


init = bind(acl, 'aclInit', c.c_int, c.c_char_p)
select = bind(acl, 'aclrtSetDevice', c.c_int, c.c_int)
allocate = bind(acl, 'aclrtMalloc', c.c_int, c.POINTER(c.c_void_p), c.c_size_t, c.c_int)
release = bind(acl, 'aclrtFree', c.c_int, c.c_void_p)
segment = bind(hal, 'halMemRegUbSegment', c.c_int, c.c_uint32, c.c_uint64, c.c_uint64)
unsegment = bind(hal, 'halMemUnRegUbSegment', c.c_int, c.c_uint32, c.c_uint64)
devices = bind(verbs, 'ibv_get_device_list', c.POINTER(c.c_void_p), c.POINTER(c.c_int))
name = bind(verbs, 'ibv_get_device_name', c.c_char_p, c.c_void_p)
open_device = bind(verbs, 'ibv_open_device', c.c_void_p, c.c_void_p)
close_device = bind(verbs, 'ibv_close_device', c.c_int, c.c_void_p)
alloc_pd = bind(verbs, 'ibv_alloc_pd', c.c_void_p, c.c_void_p)
dealloc_pd = bind(verbs, 'ibv_dealloc_pd', c.c_int, c.c_void_p)
register = bind(verbs, 'ibv_reg_mr', c.c_void_p, c.c_void_p, c.c_void_p, c.c_size_t, c.c_int)
deregister = bind(verbs, 'ibv_dereg_mr', c.c_int, c.c_void_p)
free_devices = bind(verbs, 'ibv_free_device_list', None, c.POINTER(c.c_void_p))
header = pathlib.Path('/usr/local/Ascend/ascend-toolkit/latest/include/acl/acl_rt.h').read_text()
match = re.search(r'ACL_MEM_MALLOC_HUGE_ONLY\s*=\s*(\d+)', header)
assert match, 'Need installed allocation policy declaration'
policy = int(match.group(1))
assert init(None) == 0 and select(0) == 0
memory = c.c_void_p()
assert allocate(c.byref(memory), 2 * 1024 * 1024, policy) == 0
assert segment(0, memory.value, 2 * 1024 * 1024) == 0
count = c.c_int()
listing = devices(c.byref(count))
assert listing
results = []
for index in range(count.value):
    nic = name(listing[index]).decode()
    if not re.fullmatch(r'hrn5_[0-7]', nic):
        continue
    context = open_device(listing[index])
    assert context
    pd = alloc_pd(context)
    assert pd
    c.set_errno(0)
    mr = register(pd, memory, 2 * 1024 * 1024, 7 | (1 << 21))
    results.append({'nic': nic, 'registered': bool(mr), 'errno': c.get_errno()})
    if mr:
        assert deregister(mr) == 0
    assert dealloc_pd(pd) == 0 and close_device(context) == 0
free_devices(listing)
assert unsegment(0, memory.value) == 0 and release(memory) == 0
assert bind(acl, 'aclrtResetDevice', c.c_int, c.c_int)(0) == 0
assert bind(acl, 'aclFinalize', c.c_int)() == 0
idle()
assert len(results) == 8
print(json.dumps({'device': 0, 'huge_policy': policy, 'bytes': 2097152,
                  'access': 7 | (1 << 21), 'results': results, 'cleanup_passed': True,
                  'cq_or_qp_created': False, 'kernel_submitted': False}))
