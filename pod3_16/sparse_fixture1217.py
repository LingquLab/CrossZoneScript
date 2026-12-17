"""适配稀疏物理bank与回读；复用原ABBA调度、计时和宿主机锁。"""
import hashlib
from pathlib import Path

from sparse_contract1217 import PIN,BATCH,SNAPSHOT,WORK,RECIPE,ORIGINAL,once

OLD_PIN='0d169414b9e080b3e9e487da66ee4caf33557dc7'
OLD_BENCH='a5efc765d518d3fabd74bf1219220f01e0453163e283404aaf76afdc144e1690'
CASE='sentinel-16p-bs256-'+BATCH+'-tokenmajor-perf-mte'
HERE=Path(__file__).resolve().parent


def benchmark(text):
    assert hashlib.sha256(text.encode()).hexdigest()==OLD_BENCH
    assert text.count("manifest['reused_extension_sha256']")==2
    text=text.replace("manifest['reused_extension_sha256']","manifest['extension_sha256']")
    text=once(text,"            banks = buffer[offset:offset + 2 * 7 * tokens * hidden * 2].view(torch.bfloat16).reshape(2, 7, tokens, hidden)",
        """            route_stride = int(state['combine_route_stride'])
            routed_rows = int(state['combine_routed_rows'])
            bank_elems = int(state['combine_bank_elems'])
            assert route_stride == 2 and routed_rows == 3072 and bank_elems == 3328 * hidden
            assert buffer.nbytes == 593496064 and 2 * bank_elems * 2 == 65 * 1024**2
            banks = buffer[offset:offset + 2 * bank_elems * 2].view(torch.bfloat16).reshape(2, 3328, hidden)""")
    text=once(text,"[('A', slot * tokens + token), ('B', token * topk + slot)]",
        "[('A', slot * tokens + token), ('B', (token * topk + slot) * route_stride)]")
    text=once(text,"int((value[valid] & 0xffffff).max()) < 1536","int((value[valid] & 0xffffff).max()) < routed_rows")
    text=once(text,"            shared_values =", "            assert bool(((cpu_metadata['B'][valid] & 0xffffff) % route_stride == 0).all())\n            shared_values =")
    text=once(text,"                extension_sha256=manifest['extension_sha256'])",
        "                extension_sha256=manifest['extension_sha256'],\n                combine_route_stride=route_stride,combine_routed_rows=routed_rows,combine_bank_rows=3328)")
    text=once(text,"                banks[bank, :topk].fill_(float('nan'))\n                banks[bank, topk].copy_(shared_values)",
        "                banks[bank, :routed_rows].fill_(float('nan'))\n                banks[bank, routed_rows:routed_rows + tokens].copy_(shared_values)")
    text=once(text,"                    profiled=args.phase == 'profile' and spec['measured'], payload_checked=False,",
        "                    profiled=args.phase == 'profile' and spec['measured'], payload_checked=False,holes_checked=False,")
    text=once(text,"                    received = banks[bank, :topk]\n                    if mode == 'B':\n                        received = received.view(tokens, topk, hidden).transpose(0, 1)",
        """                    received = banks[bank, :tokens * topk] if mode == 'A' else banks[bank, :routed_rows:route_stride]
                    if mode == 'B':
                        received = received.view(tokens, topk, hidden).transpose(0, 1)
                    else:
                        received = received.view(topk, tokens, hidden)
                    holes_ok = bool(banks[bank, 1:routed_rows:route_stride].isnan().all().item()) if mode == 'B' else True
                    row.update(holes_checked=mode == 'B',holes_untouched=holes_ok)""")
    text=once(text,"int(bool(mismatch or nan or not untouched))","int(bool(mismatch or nan or not untouched or not holes_ok))")
    compile(text,'abba_pushonly_bench.py','exec')
    return text


def common(text):
    text=text.replace(OLD_PIN,PIN).replace('ed445efbde16d8cf29087a82b9203ed7f57c4997',PIN)
    text=once(text,"SNAPSHOT = 'pushonly1217-tokenmajor'","SNAPSHOT = '"+SNAPSHOT.name+"'")
    text=once(text,"WORK = 'pushonlyabba1217-tokenmajor-ep16-work'","WORK = '"+WORK.name+"'")
    text=once(text,"SUBDIR = 'pushonlyabba1217/ep16/recipe'","SUBDIR = '"+BATCH+"/ep16/recipe'")
    text=once(text,"    assert identity['native_hint_token_major'] and identity['kernel_hashes_verified']",
        "    assert identity['native_hint_token_major'] and identity['kernel_hashes_verified']\n    assert identity['combine_route_stride']==2 and identity['combine_routed_rows']==3072 and identity['combine_bank_rows']==3328")
    text=once(text,"            assert row['mismatch'] == row['nan'] == 0 and row['reduced_output_untouched']",
        "            assert row['mismatch'] == row['nan'] == 0 and row['reduced_output_untouched']\n            if row['mode']=='B':assert row['holes_checked'] and row['holes_untouched']")
    return text


def sources():
    previous=HERE.parent/'pod2_32'
    bench=benchmark((previous/'abba_pushonly_bench.py').read_text())
    bench_sha=hashlib.sha256(bench.encode()).hexdigest()
    contract=(HERE/'rank_offset_contract1217.py').read_text()
    contract=once(contract,"BATCH='pod3rankoffset1217'","BATCH='"+BATCH+"'")
    contract=once(contract,OLD_BENCH,bench_sha)
    contract=once(contract,"KERNEL_SHA='d1743d4f6f70df45e5cfa4d4fe31182ddce1db3bf10d81c5172df8c17d65592a'\n",'')
    contract=contract[:contract.index('\ndef node_source(text):')].rstrip()+'\n'
    entry=(HERE/'rank_offset_entry1217.py').read_text()
    node=(HERE/'node_test1217.py').read_text().replace('pod3abba1217',BATCH).replace(OLD_PIN,PIN).replace(OLD_BENCH,bench_sha)
    node=node.replace('63721','63841').replace('2721','2841')
    node=once(node,"SNAPSHOT=ROOT/'pushonly1217-tokenmajor'","SNAPSHOT=ROOT/'"+SNAPSHOT.name+"'")
    node=once(node,"WORK=ROOT/'pushonlyabba1217-tokenmajor-ep16-work'","WORK=ROOT/'"+WORK.name+"'")
    node=once(node,"migration['native_revision']==PIN","migration['native_revision']=='"+OLD_PIN+"'")
    node=once(node,"receipt['benchmark_sha256']==BENCH","receipt['benchmark_sha256']=='"+OLD_BENCH+"'")
    node=once(node,"manifest['reused_extension_sha256']","manifest['extension_sha256']")
    node=once(node,"    assert manifest['original_revision']==PIN and manifest['push_only_diagnostic']",
        "    assert manifest['original_revision']==PIN and manifest['push_only_diagnostic']\n    assert manifest['host_extension_rebuilt'] and manifest['combine_route_stride']==2\n    assert all(sha(SNAPSHOT/name)==value for name,value in manifest['host_source_sha256'].items())")
    node=once(node,"        data=(BASE/name).read_bytes();target=RECIPE/name",
        "        data=(RECIPE/name).read_bytes() if name in ('abba_pushonly_bench.py','abba_pushonly_common.py') else (BASE/name).read_bytes();target=RECIPE/name")
    node=once(node,"    source=(BASE/'abba_pushonly_run_case.sh').read_text()",
        "    source=(BASE/'abba_pushonly_run_case.sh').read_text().replace('snapshot=\"$result/pushonly1217-tokenmajor\"','snapshot=\"$result/"+SNAPSHOT.name+"\"').replace('work=\"$result/pushonlyabba1217-tokenmajor-ep16-work\"','work=\"$result/"+WORK.name+"\"')")
    node=once(node,"    target=RECIPE/'benchmark-plan.json'",
        "    plan.update(revisions={'tokenmajor':PIN},product_head=PIN,source_variants={'tokenmajor':SNAPSHOT.name},\n        combine_route_stride=2,combine_routed_rows=3072,combine_bank_rows=3328,host_extension_rebuilt=True,profiling_enabled=False,\n        native_kernel='433b607 sparse workspace plus existing push-only diagnostic patch',\n        A_target_row='slot * 256 + token',B_target_row='2 * (token * 6 + slot)',\n        identity=json.loads((SNAPSHOT/'ep32-build-source.json').read_text())['extension_sha256'])\n    target=RECIPE/'benchmark-plan.json'")
    host=(HERE/'rank_offset_host1217.py').read_text()
    host=once(host,"from rank_offset_contract1217 import BATCH,CASE,BENCH_SHA,KERNEL_SHA,LOCK,check_evidence,patch_domain,sha",
        "from rank_offset_contract1217 import BATCH,CASE,BENCH_SHA,LOCK,check_evidence,patch_domain,sha\nfrom sparse_contract1217 import SNAPSHOT,ORIGINAL")
    before="""    original=ROOT/'pushonly1217-tokenmajor/tests/megamoe_tilexr_dispatch.py'
    source_manifest=json.loads((ROOT/'pod3-migration1217/source-manifest.json').read_text())
    expected=source_manifest['files']['combine32-compare/pushonly1217-tokenmajor/tests/megamoe_tilexr_dispatch.py']['sha256']"""
    host=once(host,before,"    original=SNAPSHOT/'tests/megamoe_tilexr_dispatch.py'\n    expected=ORIGINAL['tests/megamoe_tilexr_dispatch.py']")
    host=once(host,"    workspace_bytes=set()","    workspace_bytes=set();kernel_hashes=set()")
    host=once(host,"        assert identity['binary_before']['sha256']==identity['binary_after']['sha256']==KERNEL_SHA,'OFFSET_KERNEL_BINARY_CHANGED'",
        "        assert identity['binary_before']==identity['binary_after'],'SPARSE_KERNEL_BINARY_CHANGED'\n        kernel_hashes.add(identity['binary_before']['sha256'])")
    host=once(host,"    assert len(workspace_bytes)==1","    assert len(workspace_bytes)==len(kernel_hashes)==1")
    host=once(host,"kernel_sha256=KERNEL_SHA","kernel_sha256=kernel_hashes.pop()")
    controller=(HERE/'controller1217.py').read_text().replace('pod3abba1217',BATCH).replace(OLD_PIN,PIN).replace('63721','63841').replace('2721','2841')
    controller=once(controller,"RECIPE/'node_test1217.py'","RECIPE/'rank_offset_host1217.py'")
    controller=once(controller,'def idle_snapshot(nodes=range(57,65)):','def idle_snapshot(nodes=(58,59)):')
    condition="set(row['occupancy'].values())=={'idle'}";assert controller.count(condition)==2
    controller=controller.replace(condition,condition+" and row.get('host_lock_available',False)")
    controller=once(controller,"choices=('perf','profile','pipeline')","choices=('perf',)")
    result={'abba_pushonly_bench.py':bench,'abba_pushonly_common.py':common((previous/'abba_pushonly_common.py').read_text()),
        'rank_offset_contract1217.py':contract,'rank_offset_entry1217.py':entry,'rank_offset_host1217.py':host,
        'node_impl1217.py':node,'controller1217.py':controller,'preflight_check1217.py':(HERE/'preflight_check1217.py').read_text()}
    for name,text in result.items():compile(text,name,'exec')
    return result
