"""固定62/63的新批次；保持四模式worker和统计源码字节不变。"""
from abef_fixture1218 import sources as original_sources
from sparse_contract1217 import ROOT, once

BATCH = 'pod3abef6263-1218'
RECIPE = ROOT / BATCH / 'ep16/recipe'


def sources():
    original = original_sources()
    files = {name: text.replace('pod3abef1218', BATCH).replace('63861', '63881').replace('2861', '2881')
             for name, text in original.items()}
    files['rank_offset_host1217.py'] = once(files['rank_offset_host1217.py'],
        "config['nodes']==[58,59]", "config['nodes']==[62,63]")
    files['controller1217.py'] = once(files['controller1217.py'],
        'def idle_snapshot(nodes=(58,59)):', 'def idle_snapshot(nodes=(62,63)):')
    assert files['abba_pushonly_bench.py'] == original['abba_pushonly_bench.py']
    assert files['abba_pushonly_common.py'] == original['abba_pushonly_common.py']
    for name, text in files.items():
        compile(text, name, 'exec')
    return files
