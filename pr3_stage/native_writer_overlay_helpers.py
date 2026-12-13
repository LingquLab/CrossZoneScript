"""嵌入独立worker的显式writer候选；仅写本窗口include副本，不改安装包。"""
import hashlib
import json
from pathlib import Path
import shutil

BASE_WRITER_SHA='e909ceeab84d8bb5c6c9b994ff642d877aecf58e63ec627233b82b522292722f'
CANDIDATE_WRITER_SHA='31863543864f747c79e88488ead5b8be50a3f48d7f7293f04012cf2f766ede6a'


def candidate_writer(source):
    changes=[
        ('    AscendC::Hcomm<AscendC::COMM_PROTOCOL_UB_CTP> comm_;',
         '    AscendC::Hcomm<AscendC::COMM_PROTOCOL_UB_CTP> comm_;\n    AscendC::LocalTensor<uint8_t> batch_buffer_;'),
        ('        const auto status = comm_.Init(scratch, kDispatchWriteWorkspaceBytes);',
         '        AscendC::TBuffAddr address{};\n        address.dataLen = kDispatchWriteWorkspaceBytes;\n        address.bufferAddr = static_cast<uint32_t>(reinterpret_cast<uintptr_t>(scratch));\n        address.logicPos = static_cast<uint8_t>(AscendC::TPosition::VECCALC);\n        batch_buffer_.SetAddr(address);\n        const auto status = comm_.Init(scratch, kDispatchWriteWorkspaceBytes);'),
        ('        auto status = comm_.write_nbi<true, PIPE_S, PIPE_MTE3, kWindowDataConfig>(\n            channel, reinterpret_cast<__gm__ uint8_t*>(remote.addr + payload_dst_offset), sources, 3);\n        if (status == 0)\n            status = post_window_write<kWindowReadyConfig>(channel, remote.addr + ready_dst_offset, ready_src, sizeof(uint64_t));',
         '        auto batch = comm_.MakeBatchHandle(channel, batch_buffer_, kDispatchWriteWorkspaceBytes);\n        auto status = comm_.WriteNbi<kWindowDataConfig>(\n            batch, reinterpret_cast<__gm__ uint8_t*>(remote.addr + payload_dst_offset), sources, 3);\n        if (status == 0)\n            status = comm_.WriteNbi<kWindowReadyConfig>(batch,\n                reinterpret_cast<__gm__ uint8_t*>(remote.addr + ready_dst_offset),\n                reinterpret_cast<__gm__ uint8_t*>(const_cast<__gm__ uint64_t*>(ready_src)), uint32_t{sizeof(uint64_t)});\n        if (status == 0)\n            status = comm_.BatchCommit(batch);'),
        (' and entity->sqHead == entity->sqTail','')]
    assert hashlib.sha256(source.encode()).hexdigest()==BASE_WRITER_SHA
    for before,after in changes:
        assert source.count(before)==1,before
        source=source.replace(before,after)
    assert hashlib.sha256(source.encode()).hexdigest()==CANDIDATE_WRITER_SHA
    return source


def prepare_writer_overlay(args):
    assert args.writer_overlay=='public-batch-cq-retired'
    assert args.expected_extension_root.resolve()==Path('/run/pr3-ep32-build/venv').resolve()
    package=args.expected_extension_root/'lib/python3.12/site-packages/deep_gemm'
    relative=Path('deep_gemm/ep64_dispatch/token_writer.hpp')
    installed=package/'include'/relative
    original=installed.read_text();proposed=candidate_writer(original)
    args.overlay_root=args.output/'candidate-library'
    assert not args.overlay_root.exists(),'candidate library already exists; do not overwrite prior artifacts'
    shutil.copytree(package/'include',args.overlay_root/'include')
    (args.overlay_root/'include'/relative).write_text(proposed)
    assert hashlib.sha256(installed.read_bytes()).hexdigest()==BASE_WRITER_SHA
    args.overlay_identity=dict(name=args.writer_overlay,base_header_sha256=BASE_WRITER_SHA,
        header_sha256=CANDIDATE_WRITER_SHA,library_root=str(args.overlay_root),
        origin='PR6 da6124c public batch API plus86c7499 CQ retirement; existing scratch guard retained',
        installed_package_unchanged=True)
    (args.overlay_root/'identity.json').write_text(json.dumps(args.overlay_identity,indent=2)+'\n')


def activate_writer_overlay(args,module):
    relative=Path('deep_gemm/ep64_dispatch/token_writer.hpp')
    assert hashlib.sha256((args.overlay_root/'include'/relative).read_bytes()).hexdigest()==CANDIDATE_WRITER_SHA
    installed=Path(module.__file__).resolve().parent/'include'/relative
    assert hashlib.sha256(installed.read_bytes()).hexdigest()==BASE_WRITER_SHA
    # init只替换LazyInit配置；调用位置在首个分配、JIT和设备初始化之前。
    module._C.init(module.__version__+'-native64-public-cq-'+CANDIDATE_WRITER_SHA[:12],str(args.overlay_root))
