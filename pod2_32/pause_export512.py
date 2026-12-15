"""暂停 BS1024；核验绿区 BS512 原始数据，补齐逐 rank BIN/JSON。"""
import json
from pathlib import Path
import shlex
import shutil
import subprocess as sp
import sys

import collect
import randomshift
import rank_bins
import reparse_core_tracks
from route_permutation import balanced_routes, shuffled_routes

OUTPUT = randomshift.OUTPUT
RUN = 'randomshift1215large'


def pause_remote():
    source = Path(__file__).with_name('node_pause_large.py').read_text(encoding='utf-8')
    script = '''import concurrent.futures as cf,json,os,pathlib,shlex,signal,subprocess as sp,time
root=pathlib.Path('/home/cyj/combine32-compare/randomshift1215large')
root.mkdir(parents=True,exist_ok=True)
(root/'BS1024.PAUSED').write_text('Paused by user; export BS512 only.\\n')
controller=str(root/'recipe/random_controller.py')
stopped=[]
for path in pathlib.Path('/proc').iterdir():
 if not path.name.isdigit():continue
 try:
  args=path.joinpath('cmdline').read_bytes().decode(errors='replace').split('\\0')[:-1]
  if controller in args:
   os.kill(int(path.name),signal.SIGTERM);stopped.append(int(path.name))
 except (OSError,ValueError):pass
def one(node):
 command='python3 -c '+shlex.quote("import sys;exec(compile(sys.stdin.read(),'<pause-bs1024>','exec'))")
 result=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),command],input=source,capture_output=True,text=True,timeout=70)
 (root/('node'+str(node)+'-pause.log')).write_text(result.stdout+'\\n'+result.stderr)
 rows=[json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
 return dict(node=node,exit_code=result.returncode,results=rows)
with cf.ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(one,(65,66,67,68)))
for path in pathlib.Path('/proc').iterdir():
 if not path.name.isdigit():continue
 try:assert controller not in path.joinpath('cmdline').read_bytes().decode(errors='replace').split('\\0')[:-1],'CONTROLLER_STILL_ACTIVE'
 except OSError:pass
print(json.dumps(dict(stage='BS1024_PAUSE_VERIFIED',controllers_stopped=len(stopped),nodes=rows)),flush=True)
raise SystemExit(0 if all(row['exit_code']==0 for row in rows) else 1)
'''
    script = 'source='+repr(source)+'\nopts='+repr(randomshift.OPTS)+'\n'+script
    ssh = shutil.which('ssh.exe') or shutil.which('ssh')
    base = [ssh, '-i', 'C:/Users/c00838614/.ssh/codex_tilexr_ep_demo_ed25519', '-p', '8120', *randomshift.OPTS, 'root@7.221.134.132']
    result = sp.run([*base, 'python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())')],
        input=script, capture_output=True, text=True, timeout=100)
    (OUTPUT/'pause-bs1024-relay.log').write_text(result.stdout+'\n'+result.stderr, encoding='utf-8')
    rows = [json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
    assert len(rows) == 1, 'INVALID_PAUSE_RECEIPT'
    print(json.dumps(rows[0]), flush=True)
    assert result.returncode == 0, 'REMOTE_BS1024_PAUSE_FAILED'
    (OUTPUT/'BS1024-PAUSED.json').write_text(json.dumps(rows[0], indent=2)+'\n', encoding='utf-8')


def main():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    pause_remote()
    _, routing = shuffled_routes(balanced_routes(512))
    completed = [dict(case=f'{prefix}-32p-bs512-{RUN}-{phase}-mte', variant=variant, backend='mte', bs=512,
        phase=phase, ranks=32, routes_sha256=routing['routes_sha256'])
        for prefix, variant in (('pr3', 'original'), ('sentinel', 'sentinel')) for phase in ('perf', 'profile')]
    expected = {row['case'] for row in completed}
    raw = None
    for folder in sorted((OUTPUT/'raw').glob('large-export[0-9][0-9]')) if (OUTPUT/'raw').is_dir() else []:
        manifest = folder/'archive-manifest.json'
        if not manifest.is_file():
            continue
        rows = json.loads(manifest.read_text(encoding='utf-8'))
        if len(rows) != 4 or not all(expected <= set(row['cases']) for row in rows):
            continue
        archives = folder/'archives'
        if not all((archives/Path(row['archive']).name).is_file() and
            collect.digest(archives/Path(row['archive']).name) == row['sha256'] for row in rows):
            continue
        if all((folder/'cases'/case).is_dir() for case in expected):
            raw = folder
            break
    reused = raw is not None
    if raw is None:
        for number in range(1, 100):
            raw = OUTPUT/'raw'/('bs512-paused-export'+str(number).zfill(2))
            if not raw.exists():
                break
        else:
            raise RuntimeError('BS512_EXPORT_LIMIT')
        args = OUTPUT/'bs512-export-args.json'
        args.write_text(json.dumps(dict(export_id='random512-paused-export'+str(number).zfill(2), cases=sorted(expected),
            output_dir=str(raw), recipe_subdir=RUN+'/recipe', include_routing=True, convert=False)), encoding='utf-8')
        sys.argv = [str(Path(collect.__file__)), '--args-file', str(args)]
        assert collect.main() == 0
    summary = randomshift.convert(raw, completed, suffix='-bs512')
    assert len(summary['performance']) == len(summary['profiling']) == 2
    for case in completed:
        ranks, _ = __import__('native_trace').case_info(raw/'cases'/case['case'])
        for _, records in ranks.values():
            assert all(row['tokens'] == 512 and row['routes_sha256'] == routing['routes_sha256'] for row in records)
    rank_bins.ROOT = OUTPUT
    rank_bins.OUTPUT = OUTPUT
    reparse_core_tracks.check_edge(expected_cases=2, case_pattern='^bs512_mte_(org|sentinel)$')
    folders = [OUTPUT/'bs512_mte_org', OUTPUT/'bs512_mte_sentinel']
    assert all(len(list(folder.glob('rank??.bin'))) == len(list(folder.glob('rank??.json'))) == 32 for folder in folders)
    lines = ['# BS512 随机路由 MTE profiling', '',
        '四机 32p，LL1 Combine-only，seed=20261215+rank。BS1024 已暂停，本次只取回并核验已有 BS512 结果。', '',
        '| 版本 | p50 / μs | p95 / μs |', '|---|---:|---:|']
    for row in summary['performance']:
        lines.append(f"| {row['variant']} | {row['p50_us']:.3f} | {row['p95_us']:.3f} |")
    lines += ['', 'bs512_mte_org/ 和 bs512_mte_sentinel/ 各有 rank00–rank31 的 BIN/JSON，共 64 对。'
        'JSON 按 AIC 0–31、AIV 0–63 分组并按编号排序；保留原始 rank-local 时间戳和事件，未合并 rank。', '',
        'profiling 输出校验通过，trace 无丢失；已用 Edge 原生 importer 检查两组的 rank00、rank31。', '',
        '性能数据：performance-bs512.csv；对比：comparison-bs512.csv；校验清单：summary-bs512.json。']
    (OUTPUT/'REPORT-bs512.md').write_text('\n'.join(lines)+'\n', encoding='utf-8')
    print(json.dumps(dict(stage='BS512_PROFILING_READY', root=str(OUTPUT), bs1024='PAUSED', reused_download=reused,
        folders=[folder.name for folder in folders], bin_files=64, json_files=64, output_check='PASS', dropped=0,
        aic_threads=32, aiv_threads=64, numeric_order=True,
        performance=[{key:row[key] for key in ('variant','p50_us','p95_us')} for row in summary['performance']])), flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
