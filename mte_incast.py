"""32P incast. Three sender nodes target matching local ranks on node 3."""
import ctypes as C
import os
from pathlib import Path
import tempfile
from datetime import timedelta
from mte_order import Args, WORDS, check, validate, build

MODES = ('FENCED', 'PROGRESS', 'DIRECT')


def run(binary):
    import torch
    import torch_npu  # noqa: F401
    import torch.distributed as dist
    from deep_gemm import _C

    torch.npu.set_device(int(os.environ['LOCAL_RANK']))
    dist.init_process_group('hccl', timeout=timedelta(seconds=90))
    rank = dist.get_rank()
    acl = C.CDLL('libascendcl.so')
    ptr, u32 = C.c_void_p, C.c_uint32
    acl.aclrtBinaryLoadFromFile.argtypes = [C.c_char_p, ptr, C.POINTER(ptr)]
    acl.aclrtBinaryGetFunction.argtypes = [ptr, C.c_char_p, C.POINTER(ptr)]
    acl.aclrtLaunchKernelWithHostArgs.argtypes = [ptr, u32, ptr, ptr, ptr, u32, ptr, u32]
    acl.aclrtBinaryUnLoad.argtypes = [ptr]
    handle, kernel = ptr(), ptr()
    failed = False
    try:
        world = dist.get_world_size()
        if world != 32:
            raise ValueError("requires 4 nodes x 8 NPUs")
        role = int(rank >= 24)
        peer = 24 + rank % 8
        sources = [rank % 8 + i * 8 for i in range(3)] if role else [rank]
        check(acl.aclrtBinaryLoadFromFile(os.fsencode(binary), None, C.byref(handle)))
        check(acl.aclrtBinaryGetFunction(handle, b'mte_order_probe', C.byref(kernel)))
        error = torch.zeros(1, dtype=torch.int32, device='npu')
        dist.all_reduce(error)
        torch.npu.synchronize()
        host_group = dist.new_group(backend="gloo")
        dist.barrier(group=host_group)
        comm = dist.group.WORLD._get_backend(torch.device('npu')).get_hccl_comm_name(rank)
        n, rounds = 16, 512
        size = n * rounds * WORDS
        stride = size * 4 + (rounds // 16 + 1) * n * 512
        buf = _C.SymmBuffer(rank, world, comm, len(MODES) * 3 * stride)
        buf.buffer.zero_()
        if any(not p or p % 512 for p in buf.buffer_ptrs):
            raise RuntimeError('UBMEM address not 512B aligned')
        expected = torch.stack([torch.arange(src * size + 1, (src + 1) * size + 1,
                                             dtype=torch.int32) for src in sources])
        rows = expected.to('npu') if not role else torch.empty_like(expected, device='npu')
        for number, mode in enumerate(MODES):
            offset = number * 3 * stride
            blocks = 3 * n if role else n + int(mode != 'DIRECT')
            completed = torch.full((blocks, 128), -1, dtype=torch.int32, device='npu')
            if role == 1:
                rows.zero_()
            args = Args(buf.buffer_ptrs[rank] + offset,
                        buf.buffer_ptrs[peer] + offset + (0 if role else rank // 8 * stride),
                        rows.data_ptr(), completed.data_ptr(), role, number, n, rounds)
            torch.npu.synchronize()
            dist.barrier(group=host_group)
            stream = C.c_void_p(torch.npu.current_stream().npu_stream)
            check(acl.aclrtLaunchKernelWithHostArgs(kernel, blocks, stream, None,
                                                    C.byref(args), C.sizeof(args), None, 0))
            torch.npu.synchronize()
            counts = completed.cpu()[:, 0].tolist()
            timeouts = [(i, c) for i, c in enumerate(counts) if c != rounds]
            if timeouts:
                print(f'{mode} rank={rank} incomplete (AIV, rounds)={timeouts}', flush=True)
            bad = 0
            if role:
                snapshots = rows.cpu().numpy()
                for i, src in enumerate(sources):
                    done = [max(0, min(c, rounds)) for c in counts[i*n:(i+1)*n]]
                    errors, hist, first = validate(memoryview(snapshots[i]), memoryview(expected[i].numpy()), n, done)
                    bad += errors
                    print(f'{mode} pair={src}->{rank} samples={sum(done)} bad_rows={errors} '
                          f'bad_by_512B={hist} first={first}', flush=True)
            error.fill_(int(bool(timeouts or bad)))
            dist.all_reduce(error)
            failed |= bool(error.item())
    finally:
        if handle.value:
            check(acl.aclrtBinaryUnLoad(handle))
        dist.destroy_process_group()
    return int(failed)


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as tmp:
        raise SystemExit(run(os.getenv("MTE_BINARY") or build(Path(tmp), __file__)))
