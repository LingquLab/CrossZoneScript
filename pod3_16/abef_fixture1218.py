"""从已测 AEEA worker 生成独立 ABEF 配方；计时调用及产品源码保持原样。"""
import hashlib
from pathlib import Path

from abef_common1218 import FORMULAS, PATTERN
from rotate_aeea_fixture1218 import sources as aeea_sources
from sparse_contract1217 import ROOT, RECIPE as BUILD_RECIPE, once

HERE = Path(__file__).resolve().parent
BATCH = 'pod3abef1218'
RECIPE = ROOT / BATCH / 'ep16/recipe'


def sources():
    files = aeea_sources()
    old_sha = hashlib.sha256(files['abba_pushonly_bench.py'].encode()).hexdigest()
    bench = files['abba_pushonly_bench.py'].replace("'AE'", "'ABEF'")
    before = """            assert torch.equal(valid, cpu_metadata['E'] != -1)
            assert torch.equal(cpu_metadata['A'][valid] >> 24, cpu_metadata['E'][valid] >> 24)"""
    bench = once(bench, before,
        """            assert all(torch.equal(valid, value != -1) and
                       torch.equal(cpu_metadata['A'][valid] >> 24, value[valid] >> 24)
                       for value in cpu_metadata.values())""")
    bench = once(bench, "            assert bool(((cpu_metadata['E'][valid] & 0xffffff) % route_stride == 0).all())",
        "            assert all(bool(((cpu_metadata[mode][valid] & 0xffffff) % route_stride == 0).all()) for mode in 'BEF')")
    bench = once(bench, "abba=True, aeea=True, pattern='AEEA'", "abba=True, abef=True, pattern='" + PATTERN + "'")
    bench = bench.replace("mode == 'E'", "mode != 'A'").replace('AEEA_NATIVE_BINARY_CHANGED', 'ABEF_NATIVE_BINARY_CHANGED')
    files['abba_pushonly_bench.py'] = bench
    files['abba_pushonly_common.py'] = (HERE / 'abef_common1218.py').read_text()
    del files['rotate_aeea_common1218.py']
    bench_sha = hashlib.sha256(bench.encode()).hexdigest()
    for name, text in files.items():
        text = text.replace('pod3rotate1218', BATCH).replace(old_sha, bench_sha)
        text = text.replace('63851', '63861').replace('2851', '2861')
        text = text.replace(",'rotate_aeea_common1218.py'", '')
        files[name] = text
    node = files['node_impl1217.py']
    node = once(node, "A_target_row='slot * 256 + token',E_target_row='2 * (token * 6 + (slot + token) % 6)',pattern='AEEA',",
        'target_rows=' + repr(FORMULAS) + ',pattern=' + repr(PATTERN) + ',')
    files['node_impl1217.py'] = node
    files['rank_offset_host1217.py'] = files['rank_offset_host1217.py'].replace(
        'AEEA dense slot-major versus sparse token-major with token-dependent slot rotation',
        'ABEF same-process comparison with balanced banks and symmetric time positions')
    for name, text in files.items():
        compile(text, name, 'exec')
    return files
