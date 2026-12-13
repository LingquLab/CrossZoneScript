"""任务私有timer写回完成候选；不覆盖已安装package或原JIT缓存。"""
import hashlib
import inspect
from pathlib import Path

BASE_HEADER_SHA='6e8b139e3e56f06d8819608e49cfce5f9a092ee2b1110330c3cb1962fe8bad7a'
DRAIN_HEADER_SHA='e4d52b49a61227a87b0e7a43f1d766679539c2c3e652c3e17f66dc62efc63232'
DISPATCH_TIMER_HEADER = 'include/deep_gemm/ep64_dispatch/native_timer.hpp'
DISPATCH_TIMER_SHA = 'e97586ea413a9005402fad067960208a94ba9d2452f9f4ed6b305db7206cb5d1'


def patch_header(source):
    assert hashlib.sha256(source.encode()).hexdigest()==BASE_HEADER_SHA
    marker='        asc_store_dev(data_ + lane_ * COUNTERS_PER_CORE + VERSION_OFFSET, int64_t{TIMER_PROTOCOL_VERSION});'
    assert source.count(marker)==1
    return source.replace('        // 主机在 kernel/stream 完成后读取；不为 timer 额外 drain。',
        '        // 实验候选：完成timer标量GM写回后再离开本lane。').replace(marker,marker+'\n        asc_sync_data_barrier(DSB_DDR);')


def patch_end_witness(source, skip_open_end_clear=False):
    assert hashlib.sha256(source.encode()).hexdigest() == DISPATCH_TIMER_SHA
    marker = '            asc_store_dev(data + lane * COUNTERS_PER_CORE + 1, static_cast<int64_t>(asc_get_system_cycle()));'
    assert source.count(marker) == 1
    replacement = '''            auto address = data + lane * COUNTERS_PER_CORE + 1;
            const auto cycle = static_cast<int64_t>(asc_get_system_cycle());
            asc_store_dev(address, cycle);
            static_assert(DYNAMIC_ITER_PER_CORE >= DYNAMIC_TYPE_COUNT_ENUM + 2);
            auto witness = data + N_TIMING_COUNTER + lane * DYNAMIC_ITER_PER_CORE + DYNAMIC_TYPE_COUNT_ENUM;
            asc_store_dev(witness, cycle);
            asc_sync_data_barrier(DSB_DDR);
            asc_store_dev(witness + 1, asc_load_dev(address));'''
    patched = patch_open_end_clear(source) if skip_open_end_clear else source
    return patched.replace(marker, replacement)


def patch_open_end_clear(source):
    assert hashlib.sha256(source.encode()).hexdigest() == DISPATCH_TIMER_SHA
    # The benchmark clears the timer on the launch stream before each invocation.
    opening = '            fixed(AscendTimer::KERNEL_TIMING_IDX, asc_get_system_cycle(), 0);'
    assert source.count(opening) == 1
    return source.replace(opening, '''            asc_store_dev(data + lane * AscendTimer::COUNTERS_PER_CORE,
                          static_cast<int64_t>(asc_get_system_cycle()));''')


def prepare_overlay(output,rank,witness=False,skip_open_end_clear=False):
    import fcntl
    import hashlib
    import json
    import shutil
    from pathlib import Path
    base=Path('/run/pr3-ep32-build/venv/lib/python3.12/site-packages/deep_gemm')
    dispatch_timer = witness or skip_open_end_clear
    relative = Path(DISPATCH_TIMER_HEADER if dispatch_timer else 'include/deep_gemm/mega_moe_timer_device.hpp')
    original=(base/relative).read_text()
    expected = DISPATCH_TIMER_SHA if dispatch_timer else BASE_HEADER_SHA
    if witness:
        patched = patch_end_witness(original, skip_open_end_clear)
    elif skip_open_end_clear:
        patched = patch_open_end_clear(original)
    else:
        patched = patch_header(original)
    patched_sha = hashlib.sha256(patched.encode()).hexdigest()
    if not dispatch_timer:
        assert patched_sha == DRAIN_HEADER_SHA
    root=Path(output)/'timer-store-drain-overlay';root.mkdir(parents=True,exist_ok=True)
    target=root/'deep_gemm'
    with (root/'prepare.lock').open('w') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if not target.exists():
            shutil.copytree(base,target,ignore=shutil.ignore_patterns('__pycache__','*.so'))
            binaries=list(base.glob('_C*.so'));assert len(binaries)==1
            (target/binaries[0].name).symlink_to(binaries[0].resolve())
            (target/relative).write_text(patched,encoding='utf-8',newline='\n')
        assert (target/relative).read_text()==patched
        fcntl.flock(lock,fcntl.LOCK_UN)
    binary=next(base.glob('_C*.so'));extension_sha=hashlib.sha256(binary.read_bytes()).hexdigest()
    assert extension_sha=='219437f600bfbc449ceb9a522c4899dcc2aca4cc95a193ff95546bad4f11370d'
    assert hashlib.sha256((base/relative).read_text().encode()).hexdigest()==expected
    (Path(output)/f'timer-store-drain-rank{rank:04d}.json').write_text(json.dumps(dict(
        rank=rank,base_header_sha256=expected,overlay_header_sha256=patched_sha,
        timer_header=relative.as_posix(), skip_open_end_clear=skip_open_end_clear,
        host_extension_sha256=extension_sha,overlay_package=str(target),installed_header_unchanged=True))+'\n',encoding='utf-8')
    return root


def inject_worker(worker,witness=False,skip_open_end_clear=False):
    source = '\n\n'.join(('import hashlib', f'BASE_HEADER_SHA = {BASE_HEADER_SHA!r}', f'DRAIN_HEADER_SHA = {DRAIN_HEADER_SHA!r}',
                           f'DISPATCH_TIMER_SHA = {DISPATCH_TIMER_SHA!r}', f'DISPATCH_TIMER_HEADER = {DISPATCH_TIMER_HEADER!r}',
                           inspect.getsource(patch_header), inspect.getsource(patch_end_witness),
                           inspect.getsource(patch_open_end_clear), inspect.getsource(prepare_overlay)))
    marker='    import torch,torch_npu,deep_gemm';assert worker.count(marker)==1
    setup="    timer_overlay={}\n    exec(compile("+repr(source)+",'timer-store-drain-overlay','exec'),timer_overlay)\n"
    setup += ("    overlay_root=timer_overlay['prepare_overlay'](args.output,int(os.environ['RANK'])*8+local_rank,"
              f"{witness!r},{skip_open_end_clear!r})\n")
    setup+="    sys.path.insert(0,str(overlay_root))\n    os.environ['DG_JIT_CACHE_DIR']=str(args.output/'timer-store-drain-jit')\n"
    check="\n    assert Path(deep_gemm.get_library_root_path()).resolve()==(overlay_root/'deep_gemm').resolve()"
    result=worker.replace(marker,setup+marker+check);compile(result,'store-drain-worker','exec')
    return result
