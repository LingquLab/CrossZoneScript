"""从固定上游版本生成可审阅的Host初始化补丁；只输出补丁，不应用、不构建。"""
import argparse
import difflib
import hashlib
import json
from pathlib import Path
import subprocess

REVISION = 'f5ea3045ba7f5c181b10f804f1eabd572db7b431'
HEADER = 'csrc/kernels/comm/hcomm.hpp'
ADDED = 'csrc/kernels/comm/hccl_ubmem_context.hpp'


def once(text, old, new):
    assert text.count(old) == 1, 'unexpected_source_context'
    return text.replace(old, new, 1)


def make_header(original):
    text = once(original, '#include "../../comm/topology.hpp"',
                '#include "../../comm/topology.hpp"\n#include "hccl_ubmem_context.hpp"')
    text = once(text, 'EndpointEntry scaleup, scaleup_mem, scaleout;', 'EndpointEntry scaleup, scaleout;')
    text = once(text, '    EndpointHandle scaleup_mem_endpoint = nullptr;\n    std::vector<ChannelHandle> scaleup_mem_channel_handles;',
                '    std::unique_ptr<HcclUbMemContext> scaleup_mem_context;')
    text = once(text, 'acquire_scaleup_mem_channels(peer_entries, num_cpu_timeout_secs);',
                'acquire_scaleup_mem_channels(group, num_cpu_timeout_secs);')
    old = '''        if (not scaleup_mem_channel_handles.empty()) {
            HCOMM_CHECK(HcommChannelDestroy(scaleup_mem_channel_handles.data(), static_cast<uint32_t>(scaleup_mem_channel_handles.size())));
            HCOMM_CHECK(HcommMemUnreg(scaleup_mem_endpoint, scaleup_mem_handle));
            HCOMM_CHECK(HcommEndpointDestroy(scaleup_mem_endpoint));
        }'''
    new = '''        if (scaleup_mem_context != nullptr) {
            HCOMM_CHECK(scaleup_mem_context->close());
            scaleup_mem_context.reset();
        }'''
    text = once(text, old, new)
    text = once(text, '''    HcommMemHandle scaleup_mem_handle = nullptr;
    // HCOMM borrows channelName until channel destruction.
    std::vector<std::string> scaleup_mem_channel_names;
''', '')
    start = text.index('        // The block-wide read/write mapping uses its own UB_MEM endpoint, like HCCL.')
    end = text.index('        local.scaleup = ', start)
    text = text[:start] + text[end:]
    start = text.index('    // Match registration by tag and size; UB_MEM may leave the memory type unset.')
    end = text.index('    // Acquire exactly one shared Jetty per AIV', start)
    replacement = '''    // 使用通信域管理 UB_MEM 引导和映射；设备端 Jetty 与算子保持原实现。
    void acquire_scaleup_mem_channels(const comm::ProcessGroup& group, const int& num_cpu_timeout_secs) {
        scaleup_mem_context = std::make_unique<HcclUbMemContext>(
            group, rank_idx, num_ranks, num_scaleup_ranks, buffer, num_bytes, buffer_uid, num_cpu_timeout_secs);
        scaleup_peer_ptrs = scaleup_mem_context->peer_ptrs;
    }

'''
    text = text[:start] + replacement + text[end:]
    assert 'get_listen_port(scaleup_mem_endpoint)' not in text
    assert 'scaleup_mem_handle' not in text and 'scaleup_mem_channel_handles' not in text
    # 端侧 Jetty 建连与通道等待方法逐字保留，避免误改数据路径。
    anchor = '    // Acquire exactly one shared Jetty per AIV'
    assert text[text.index(anchor):] == original[original.index(anchor):]
    return text


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', required=True, type=Path, help='固定版本DeepEP-Ascend checkout；只读')
    parser.add_argument('--output', required=True, type=Path, help='输出补丁文件；不会应用到source')
    args = parser.parse_args()
    assert subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=args.source, text=True).strip() == REVISION
    original = subprocess.check_output(['git', 'show', REVISION + ':' + HEADER], cwd=args.source).decode('utf-8')
    updated = make_header(original)
    helper = (Path(__file__).parent / 'vendor/ep64-build/hccl_ubmem_context.hpp').read_text(encoding='utf-8')
    # 零上下文补丁与固定源文件SHA一起使用；不在补丁内部引入空白上下文行。
    patch = ''.join(difflib.unified_diff(original.splitlines(keepends=True), updated.splitlines(keepends=True),
                                        fromfile='a/' + HEADER, tofile='b/' + HEADER, n=0))
    patch += ''.join(difflib.unified_diff([], helper.splitlines(keepends=True),
                                         fromfile='/dev/null', tofile='b/' + ADDED, n=0))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(patch, encoding='utf-8', newline='\n')
    manifest = dict(status='draft_not_applied', backend_revision=REVISION,
                    original_hcomm_sha256=hashlib.sha256(original.encode()).hexdigest(),
                    patched_hcomm_sha256=hashlib.sha256(updated.encode()).hexdigest(),
                    patch_sha256=hashlib.sha256(patch.encode()).hexdigest(),
                    added_header_sha256=hashlib.sha256(helper.encode()).hexdigest(),
                    changed_files=[HEADER, ADDED], compile_tested=False, hardware_tested=False)
    args.output.with_suffix('.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    print(json.dumps(manifest))


if __name__ == '__main__':
    main()
