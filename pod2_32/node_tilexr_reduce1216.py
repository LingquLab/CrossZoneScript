"""构建固定的 TileXR 式 Sentinel，并以独立正确性用例及原 benchmark 验证。"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess as sp
import tarfile

import make_bench
import node_build
import node_case

ROOT = node_case.ROOT
RECIPE = ROOT / 'tilexr1216/recipe'
PIN = 'c6b9053535e338f7173e74f3f0a4aa84900bfc06'
TARGET = 'tilexr-reduce1216'
CONTROLS = dict(original=node_build.BASELINE, sentinel=node_build.SENTINEL)
node_case.RECIPE = RECIPE


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def verify_source(folder, pin):
    saved = json.loads((folder / 'ep32-build-source.json').read_text())
    assert saved['original_revision'] == pin and saved['tilexr'] == node_build.TILE_PIN
    assert all(sha(folder / name) == digest for name, digest in saved['kernel_sha256'].items())
    return saved


def build():
    for variant, pin in CONTROLS.items():
        verify_source(ROOT / variant, pin)
        assert (ROOT / variant / 'deep_gemm/_C.cpython-312-aarch64-linux-gnu.so').is_file()
    receipt = json.loads((RECIPE / 'candidate-source.json').read_text())
    archive = RECIPE / 'candidate.tar'
    assert receipt['revision'] == PIN and receipt['download_zone'] == 'green'
    assert sha(archive) == receipt['archive_sha256']
    target = ROOT / TARGET
    if (target / 'ep32-build-source.json').exists():
        verify_source(target, PIN)
    else:
        assert not target.exists(), 'EXISTING_UNVERIFIED_TILEXR_REDUCE_SOURCE'
        target.mkdir()
        with tarfile.open(archive) as tar:
            for member in tar:
                assert member.isfile() or member.isdir(), 'UNEXPECTED_CANDIDATE_MEMBER'
                path = target / member.name
                assert path.resolve().is_relative_to(target) and not member.name.startswith('/')
                if member.isdir():
                    path.mkdir(parents=True, exist_ok=True)
                else:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    with tar.extractfile(member) as src, path.open('wb') as dst:
                        shutil.copyfileobj(src, dst)
                    path.chmod(member.mode & 0o777)
        for name in ('deep-jit', 'magic_enum'):
            dest = target / 'third-party' / name
            assert not dest.exists() or not any(dest.iterdir())
            if dest.exists(): dest.rmdir()
            shutil.copytree(node_build.SOURCE / 'third-party' / name, dest,
                            ignore=shutil.ignore_patterns('.git', '__pycache__'))
        kernels = {str(p.relative_to(target)): sha(p) for p in (target / 'deep_gemm/include').rglob('*') if p.is_file()}
        change = node_build.change
        bridge = target / 'csrc/backends/tilexr_dispatch.hpp'
        text = change(bridge.read_text(), '(args->ranks == 8 or args->ranks == 16)',
                      '(args->ranks == 8 or args->ranks == 16 or args->ranks == 32)')
        bridge.write_text(change(text, 'needs EP8/16 and', 'needs EP8/16/32 and'))
        api = target / 'csrc/apis/mega_moe.hpp'
        text = change(api.read_text(), '(peers.size() == 8 or peers.size() == 16)',
                      '(peers.size() == 8 or peers.size() == 16 or peers.size() == 32)')
        api.write_text(change(text, 'config.num_ranks == 16 or config.num_ranks == 2 * kNumAICores',
                             'config.num_ranks == 16 or config.num_ranks == 32 or config.num_ranks == 2 * kNumAICores'))
        clock = target / 'csrc/apis/tilexr_clock.hpp'
        clock.write_text(change(clock.read_text(), '(world == 8 || world == 16)', '(world == 8 || world == 16 || world == 32)'))
        aclnn = target / 'csrc/apis/aclnn.hpp'
        text = change(aclnn.read_text(), '#include <aclnnop/aclnn_gemm_syrk.h>\n', '')
        start = text.index('static void batched_syrk(')
        end = text.index('\nstatic void batched_symm(', start)
        text = text[:start] + 'static void batched_syrk(const torch::Tensor&, const torch::Tensor&) {\n    throw std::runtime_error("batched_syrk unsupported by CANN 9.2.1");\n}\n' + text[end:]
        aclnn.write_text(text)
        assert all(sha(target / name) == digest for name, digest in kernels.items())
        manifest = dict(original_revision=PIN, tilexr=node_build.TILE_PIN, kernel_sha256=kernels,
                        local_host_changes=['EP32 TileXR guards', 'EP32 borrowed clock mailbox', 'CANN921 batched_syrk unavailable'],
                        archive_sha256=receipt['archive_sha256'])
        (target / 'ep32-build-source.json').write_text(json.dumps(manifest, indent=2))
    library = target / 'deep_gemm/_C.cpython-312-aarch64-linux-gnu.so'
    if not library.exists():
        assert node_build.run_build(TARGET, target), 'CANDIDATE_HOST_BUILD_FAILED'
    assert library.is_file()
    saved = verify_source(target, PIN)
    baseline = ROOT / 'rollback1215/recipe'
    bench = (baseline / 'bench.py').read_text()
    assert hashlib.sha256(bench.encode()).hexdigest() == '08038a7bdd56a2a2e8e876e75f7766d0be2b0ecead26241806994df3088bc56f'
    launcher = (baseline / 'run-case.sh').read_text()
    assert hashlib.sha256(launcher.encode()).hexdigest() == '4f8d664eea1b61f4f65c39751d563469e2abc2bc09dee452cbd04d118def496e'
    launcher = make_bench.once(launcher, 'case "$case_name" in\n',
        'case "$case_name" in\n    sentinel-*-tilexr1216-*) snapshot="$result/' + TARGET + '"; work="$result/' + TARGET + '-work"; options=(--sentinel) ;;\n')
    launcher = make_bench.once(launcher, '"$script_dir/bench.py"', '"$script_dir/${MEGAMOE_BENCH_FILE:-bench.py}"')
    assert sp.run(['bash', '-n'], input=launcher, text=True, capture_output=True).returncode == 0
    (RECIPE / 'bench.py').write_text(bench)
    (RECIPE / 'run-case.sh').write_text(launcher)
    (RECIPE / 'run-env.sh').write_text((baseline / 'run-env.sh').read_text())
    # 独立用例：零 warmup、四轮全部检查；性能与正式 profiling 仍运行未改的 bench.py。
    correctness = make_bench.once(bench, 'if args.check_output and iteration == args.warmups + args.rounds - 1:', 'if args.check_output:')
    compile(correctness, 'correctness_bench.py', 'exec')
    (RECIPE / 'correctness_bench.py').write_text(correctness)
    for variant, folder in (('original', ROOT / 'original'), ('sentinel', target)):
        names = make_bench.phase_names(folder / 'deep_gemm/include/deep_gemm/ep64_dispatch/phase_trace.hpp')
        (RECIPE / ('phase-names-' + variant + '.json')).write_text(json.dumps(names, indent=2))
    plan = dict(candidate_revision=PIN, revisions=PINS, source_variants={'original':'original','sentinel':TARGET},
        candidate_kernel_sha256=saved['kernel_sha256'], world_size=32, bs=256, backend='mte',
        mode='LL1 combine-only', routing='balanced', hidden=5120, intermediate=2304, experts=384, topk=6, shared=1,
        performance=dict(warmups=10, rounds=30, repeats=3, phase_trace=False, output_check=False),
        profiling=dict(warmups=2, rounds=1, output_check='last profiling iteration only'),
        correctness=dict(warmups=0, rounds=4, output_check='every iteration; separate script'),
        generated={'bench.py':sha(RECIPE/'bench.py'),'run-case.sh':sha(RECIPE/'run-case.sh'),
                   'correctness_bench.py':sha(RECIPE/'correctness_bench.py')})
    (RECIPE / 'benchmark-plan.json').write_text(json.dumps(plan, indent=2))
    print(json.dumps(dict(stage='TILEXR_REDUCE_BUILD_READY', revision=PIN, library_sha256=sha(library),
        kernel_sources='PINNED_UNMODIFIED', bench_sha256=plan['generated']['bench.py'])), flush=True)


PINS = dict(original=node_build.BASELINE, sentinel=PIN)


def check_config(config):
    assert config['variant'] in PINS and config['bs']==256 and config['backend']=='mte'
    assert '-tilexr1216-' in config['case']
    verify_source(ROOT / ('original' if config['variant']=='original' else TARGET), PINS[config['variant']])
    plan=json.loads((RECIPE/'benchmark-plan.json').read_text())
    assert plan['revisions']==PINS
    assert all(sha(RECIPE/name)==digest for name,digest in plan['generated'].items())


def correctness(config):
    import shlex
    import datetime
    rank,case=config['rank'],config['case']
    assert rank in range(4)
    states=node_case.occupancy()
    info=dict(case_summary=True,case=case,node_rank=rank,
        checked_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),occupancy=states)
    if set(states.values())!={'idle'}:return dict(info,status='NOT_IDLE',exit_code=3)
    output=ROOT/case/('node'+str(rank))
    assert not output.exists(), 'EXISTING_CORRECTNESS_RESULT_NOT_REPLAYED'
    script='set -eo pipefail\nsource '+shlex.quote(str(RECIPE/'run-env.sh'))+'\n'
    script+='export MEGAMOE_BS=256 MEGAMOE_WARMUPS=0 MEGAMOE_ROUNDS=4 MEGAMOE_PROFILE=0 MEGAMOE_CHECK_OUTPUT=1 MEGAMOE_BENCH_FILE=correctness_bench.py\n'
    script+=shlex.join(['bash',str(RECIPE/'run-case.sh'),str(ROOT),str(rank),case,str(config['port']),str(config['domain'])])+'\n'
    log=ROOT/'logs'/(case+'-node'+str(rank)+'.log')
    assert not log.exists(), 'EXISTING_CORRECTNESS_LOG_NOT_REPLAYED'
    with log.open('x') as stream:
        run=sp.run(['timeout','-k','20s','620s','bash',str(node_case.RUNTIME),'/bin/bash','-c',script],stdout=stream,stderr=sp.STDOUT,timeout=650)
    if run.returncode:
        text=log.read_text(errors='replace')
        if (output/'run.log').exists():text+='\n'+(output/'run.log').read_text(errors='replace')
        selected=[line[:350] for line in text.splitlines() if any(word in line for word in
            ('fatal error:','error:','AssertionError','RuntimeError:','OUTPUT_CHECK_FAILED','ERROR]','image_cleanup'))]
        return dict(info,status='FAIL',exit_code=run.returncode,diagnostics=selected[:6])
    return validate_correctness(config,info)


def validate_correctness(config,info):
    folder=ROOT/config['case']/('node'+str(config['rank']))
    assert (folder/'exit').read_text().strip()=='0'
    for rank in range(8*config['rank'],8*config['rank']+8):
        rows=json.loads((folder/f'rank{rank:02d}.json').read_text())
        assert len(rows)==4 and [row['bank'] for row in rows]==([0,1,0,1] if config['variant']=='sentinel' else [0,0,0,0])
        assert all(row['rank']==rank and row['tokens']==256 and row['world_size']==32
            and row['sentinel']==(config['variant']=='sentinel') and not row['urma'] and not row['profiled']
            and row['mismatch']==row['nan']==row['tail_mismatch']==0 for row in rows)
    mounts=sum('/home/cyj/verified32-sentinel/.image-run.' in line for line in Path('/proc/self/mountinfo').read_text().splitlines())
    assert mounts==0
    return dict(info,status='PASS',exit_code=0,ranks=8,phase_traces=0,output_checked=True,
        checked_iterations_per_rank=4,temporary_mounts=mounts)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--build',action='store_true')
    parser.add_argument('--config-json')
    parser.add_argument('--verify-json')
    args=parser.parse_args()
    if args.build:
        build();return 0
    config=json.loads(args.verify_json or args.config_json)
    check_config(config)
    if config['phase']=='correctness':
        result=validate_correctness(config,dict(verified_existing=True)) if args.verify_json else correctness(config)
    else:
        result=node_case.validate_result(config,dict(exit_code=0,verified_existing=True)) if args.verify_json else node_case.run(config)
    print(json.dumps(dict(result,revision=PINS[config['variant']],variant=config['variant'])),flush=True)
    return result['exit_code']


if __name__=='__main__':
    try:raise SystemExit(main())
    except Exception as error:
        print(json.dumps(dict(stage='TILEXR_REDUCE_NODE_ERROR',error=type(error).__name__,detail=str(error)[:300])),flush=True)
        raise SystemExit(1)
