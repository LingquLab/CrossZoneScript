"""复用 433b607 稀疏 push-only 二进制，在独立目录执行 A/E/E/A 性能对照。"""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import shlex
import sys
import types

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / 'pod2_32')]
import abba_pushonly as abba
import native_trace
import rank_offset_collect1217 as collector
import tilexr1216_ep16 as driver
from preload_build import OPTS
from sparse_contract1217 import PIN, SNAPSHOT, LOCK, once
from rotate_aeea_common1218 import KERNEL_SHA
from rotate_aeea_fixture1218 import BUILD_RECIPE, RECIPE, sources

RECIPE = PurePosixPath(RECIPE.as_posix())
BUILD_RECIPE = PurePosixPath(BUILD_RECIPE.as_posix())
OUTPUT = Path('D:/1-code/261209_mega/profiling/1218_pod3_rotate_aeea_ep16')
BUILD_OUTPUT = Path('D:/1-code/261209_mega/profiling/1217_pod3_sparse_abba_ep16')


def status():
    program = 'import json,pathlib\np=pathlib.Path(' + repr(str(RECIPE.parent / 'reports/perf')) + ')\n'
    program += '''def read(name,default):
 q=p/name
 return json.loads(q.read_text()) if q.is_file() else default
s=read('controller-state.json',{});pid=s.get('pid');proc=pathlib.Path('/proc')/str(pid)/'cmdline'
running=isinstance(pid,int) and proc.is_file() and str(p.parent.parent/'recipe/controller1217.py').encode() in proc.read_bytes().split(b'\\0')
print(json.dumps(dict(stage='ROTATE_AEEA_SAVED_STATUS',controller_state=s,controller_running=running,
 completed=read('progress.json',[]),nodes=read('nodes.json',None),last_idle_check=read('idle.json',{}))),flush=True)
'''
    code, rows = driver.relay('python3 -c ' + shlex.quote(program), timeout=45, label='rotate-status')
    assert code == 0 and len(rows) == 1
    return rows[0]


def prepare():
    files = sources()
    program = 'import concurrent.futures as cf,json,pathlib,shlex,subprocess as sp\n'
    program += 'files=' + repr(files) + '\nopts=' + repr(OPTS) + '\nrecipe=pathlib.Path(' + repr(str(RECIPE)) + ')\n'
    program += 'build_recipe=pathlib.Path(' + repr(str(BUILD_RECIPE)) + ')\n'
    program += '''built=json.loads((build_recipe/'host-build-complete.json').read_text())
assert built['revision']=='433b607cfbc9563b37839cf27f98e1d993003941' and built['nodes']==[58,59] and built['host_extension_rebuilt']
recipe.mkdir(parents=True,exist_ok=True)
for name,text in files.items():
 path=recipe/name
 assert not path.exists() or path.read_text()==text,'EXISTING_AEEA_RECIPE_DIFFERS'
 path.write_text(text)
report=recipe.parent/'reports/perf';report.mkdir(parents=True,exist_ok=True)
selection=report/'nodes.json'
assert not selection.exists() or json.loads(selection.read_text())==[58,59]
selection.write_text(json.dumps([58,59]))
source='import pathlib\\nrecipe=pathlib.Path('+repr(str(recipe))+')\\nfiles='+repr(files)+'\\n'
source+='recipe.mkdir(parents=True,exist_ok=True)\\nfor name,text in files.items():\\n path=recipe/name\\n assert not path.exists() or path.read_text()==text\\n path.write_text(text)\\n'
def one(node):
 r=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),'python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())')],input=source,capture_output=True,text=True,timeout=45)
 assert r.returncode==0,'AEEA_RECIPE_TRANSFER_FAILED'
 command=shlex.join(['python3',str(recipe/'rank_offset_host1217.py'),'--node',str(node),'--prepare'])
 r=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),command],stdin=sp.DEVNULL,capture_output=True,text=True,timeout=80)
 (recipe/('test-setup-node'+str(node)+'.log')).write_text(r.stdout+'\\n'+r.stderr)
 rows=[json.loads(line) for line in r.stdout.splitlines() if line.startswith('{')]
 return dict(node=node,exit_code=r.returncode,evidence=rows if len(rows)==1 else [])
with cf.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(one,[58,59]))
print(json.dumps(dict(stage='ROTATE_AEEA_RECIPE_READY',nodes=rows,host_lock='/tmp/megamoe-eight-npu.lock',new_npu_tests=0)),flush=True)
assert all(row['exit_code']==0 and len(row['evidence'])==1 and row['evidence'][0]['stage']=='POD3_RANK_OFFSET_NODE_READY' for row in rows)
'''
    code, rows = driver.relay('python3 -c ' + shlex.quote('import sys;exec(sys.stdin.read())'),
                              source=program, timeout=180, label='rotate-prepare')
    assert code == 0 and len(rows) == 1
    (OUTPUT / 'test-setup-receipt.json').write_text(json.dumps(rows, indent=2), encoding='utf-8')


def export(saved, build):
    files = sources()
    common = types.ModuleType('rotate_aeea_common_runtime')
    exec(compile(files['abba_pushonly_common.py'], 'abba_pushonly_common.py', 'exec'), common.__dict__)
    collector.EXPORT_ID_PREFIX = 'ae2-'
    exporter = (HERE / 'rank_offset_node_export1217.py').read_text()
    exporter = once(exporter, 'from rank_offset_contract1217 import check_evidence,KERNEL_SHA',
                    'from rank_offset_contract1217 import check_evidence\n                from rotate_aeea_common1218 import KERNEL_SHA')
    collector.EXPORTER_SOURCE = exporter
    abba.PIN = abba.PRODUCT_HEAD = PIN
    abba.PINS, abba.TARGETS = {'tokenmajor': PIN}, {'tokenmajor': SNAPSHOT.name}
    abba.OUTPUT, abba.SUBDIR = OUTPUT, str(RECIPE.relative_to('/home/cyj/combine32-compare'))
    abba.collect, abba.summarize = collector, common.summarize
    abba.export(saved, 'perf')
    result = json.loads((OUTPUT / 'perf-summary.json').read_text(encoding='utf-8'))
    assert result['bench_sha256'] == hashlib.sha256(files['abba_pushonly_bench.py'].encode()).hexdigest()
    assert result['nodes'] == [58, 59] and result['pattern'] == 'AEEA' and result['aligned_launches'] == 160
    assert all(group == [KERNEL_SHA] for group in result['binary_hashes_by_node'].values())
    raw = Path(result['raw'])
    ranks, _ = native_trace.case_info(raw / 'cases' / saved['completed'][0]['case'], world_size=16)
    proof = types.ModuleType('rotate_rank_offset_contract_runtime')
    exec(compile(files['rank_offset_contract1217.py'], 'rank_offset_contract1217.py', 'exec'), proof.__dict__)
    hole_checks = 0
    for rank, (path, records) in sorted(ranks.items()):
        offset = json.loads(path.with_name(f'rank{rank:02d}-rank-offset.json').read_text())
        proof.check_evidence(offset, rank)
        assert offset['workspace_bytes'] == 593496064
        identity = json.loads(path.with_name(f'rank{rank:02d}-abba-identity.json').read_text())
        assert identity['extension_sha256'] == build['extension_sha256']
        assert identity['combine_route_stride'] == 2 and identity['combine_bank_rows'] == 3328
        for row in records:
            if row['holes_checked']:
                assert row['mode'] == 'E' and row['holes_untouched']
                hole_checks += 1
    assert hole_checks == 32
    result.update(stage='ROTATE_AEEA_PERFORMANCE_COMPLETE', rank_offset_bytes=1024,
        workspace_bytes=593496064, host_lock_path=LOCK, reused_native_kernel_sha256=KERNEL_SHA,
        A_target_row='slot * 256 + token', E_target_row='2 * (token * 6 + (slot + token) % 6)',
        warmup_hole_rank_checks=hole_checks, new_profiling_cases=0)
    (OUTPUT / 'perf-summary.json').write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    (OUTPUT / 'summary.json').write_text(json.dumps({'perf': result}, indent=2) + '\n', encoding='utf-8')
    with (OUTPUT / 'REPORT.md').open('a', encoding='utf-8') as report:
        report.write('\nE rotates logical slots within each token: row=2*(token*6+(slot+token)%6). Native kernel is unchanged.\n')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path)
    args = parser.parse_args()
    params = json.loads(args.args_file.read_text(encoding='utf-8')) if args.args_file else {}
    assert params in ({}, {'phase': 'perf'}, {'phase': 'status'})
    OUTPUT.mkdir(parents=True, exist_ok=True)
    driver.OUTPUT = OUTPUT
    saved = status()
    if params.get('phase') == 'status':
        return 0
    assert not saved['controller_running'], 'AEEA_CONTROLLER_ALREADY_RUNNING'
    build = json.loads((BUILD_OUTPUT / 'build-complete.json').read_text(encoding='utf-8'))
    assert build['revision'] == PIN and build['host_extension_rebuilt'] and build['nodes'] == [58, 59]
    if not (OUTPUT / 'test-setup-receipt.json').is_file():
        prepare()
    if not saved['completed']:
        code, _ = driver.relay(shlex.join(['python3', str(RECIPE / 'controller1217.py'), '--phase', 'perf']),
                               timeout=3300, label='rotate-perf-run')
        saved = status()
        if code:
            return code
    export(saved, build)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
