"""在已测稀疏 ABBA 配方上生成独立 AEEA，保持原生源码和工作目录。"""
import hashlib
from pathlib import Path

from sparse_contract1217 import ROOT, RECIPE as BUILD_RECIPE, WORK, once
from sparse_fixture1217 import sources as sparse_sources

HERE = Path(__file__).resolve().parent
BATCH = 'pod3rotate1218'
RECIPE = ROOT / BATCH / 'ep16/recipe'


def sources():
    files = sparse_sources()
    old_sha = hashlib.sha256(files['abba_pushonly_bench.py'].encode()).hexdigest()
    common = files['abba_pushonly_common.py']
    common = common.replace("'ABBA'", "'AEEA'").replace("'AB'", "'AE'").replace("'B'", "'E'")
    common = common.replace('b_minus_a', 'e_minus_a').replace('b_us', 'e_us')
    common = common.replace('blocks_b_slower', 'blocks_e_slower').replace('same_binary_within_ab', 'same_binary_within_ae')
    common = common.replace('ABBA_SCHEDULE_MISMATCH', 'AEEA_SCHEDULE_MISMATCH')
    common = once(common, "        assert row['abba'] and row['push_only'] and row['sentinel'] and not row['urma']",
        "        assert row['abba'] and row['aeea'] and row['pattern'] == 'AEEA' and row['push_only'] and row['sentinel'] and not row['urma']")
    common += '\nfrom rotate_aeea_common1218 import KERNEL_SHA, target_rows\n'
    files['abba_pushonly_common.py'] = common

    bench = files['abba_pushonly_bench.py'].replace("'AB'", "'AE'").replace("'B'", "'E'")
    bench = once(bench, 'from abba_pushonly_common import PIN, PRODUCT_HEAD, schedule, validate_records',
                 'from abba_pushonly_common import PIN, PRODUCT_HEAD, schedule, validate_records, KERNEL_SHA, target_rows')
    bench = once(bench,
        "                for mode, row in [('A', slot * tokens + token), ('E', (token * topk + slot) * route_stride)]:",
        "                for mode in 'AE':\n                    row = target_rows(token, slot, mode)")
    bench = once(bench, '            shared_values =',
        """            check_token = torch.arange(tokens, device='npu')[None, :]
            check_slot = torch.arange(topk, device='npu')[:, None]
            receive_rows = {mode: target_rows(check_token, check_slot, mode).reshape(-1) for mode in 'AE'}
            shared_values =""")
    before = """                    received = banks[bank, :tokens * topk] if mode == 'A' else banks[bank, :routed_rows:route_stride]
                    if mode == 'E':
                        received = received.view(tokens, topk, hidden).transpose(0, 1)
                    else:
                        received = received.view(topk, tokens, hidden)"""
    bench = once(bench, before,
        "                    received = banks[bank].index_select(0, receive_rows[mode]).view(topk, tokens, hidden)")
    bench = once(bench, '                    abba=True, push_only=True, sentinel=True, urma=False,',
        "                    abba=True, aeea=True, pattern='AEEA', push_only=True, sentinel=True, urma=False,")
    bench = once(bench, "                    identity['binary_before'] = binary_snapshot()",
        "                    identity['binary_before'] = binary_snapshot()\n                    assert identity['binary_before']['sha256'] == KERNEL_SHA, 'AEEA_NATIVE_BINARY_CHANGED'")
    files['abba_pushonly_bench.py'] = bench
    bench_sha = hashlib.sha256(bench.encode()).hexdigest()

    for name, text in files.items():
        text = text.replace('pod3sparse1217', BATCH).replace(BATCH + '-ep16-work', WORK.name)
        text = text.replace(old_sha, bench_sha).replace('63841', '63851').replace('2841', '2851')
        files[name] = text
    node = files['node_impl1217.py']
    node = once(node, "A_target_row='slot * 256 + token',B_target_row='2 * (token * 6 + slot)',",
        "A_target_row='slot * 256 + token',E_target_row='2 * (token * 6 + (slot + token) % 6)',pattern='AEEA',")
    # 额外公式模块同样进入 plan 的哈希清单，供每次启动前校验。
    node = once(node, "'abba_pushonly_common.py','run-env.sh',", "'abba_pushonly_common.py','rotate_aeea_common1218.py','run-env.sh',")
    node = once(node, "if name in ('abba_pushonly_bench.py','abba_pushonly_common.py')",
        "if name in ('abba_pushonly_bench.py','abba_pushonly_common.py','rotate_aeea_common1218.py')")
    files['node_impl1217.py'] = node
    files['rank_offset_host1217.py'] = files['rank_offset_host1217.py'].replace(
        "experiment='ABBA layout comparison with rank*1024B logical peer window offset only'",
        "experiment='AEEA dense slot-major versus sparse token-major with token-dependent slot rotation'")
    files['rotate_aeea_common1218.py'] = (HERE / 'rotate_aeea_common1218.py').read_text()
    files['sparse_contract1217.py'] = (HERE / 'sparse_contract1217.py').read_text()
    for name, text in files.items():
        compile(text, name, 'exec')
    return files
