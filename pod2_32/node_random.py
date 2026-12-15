"""在隔离的 recipe 中生成随机置换测试，复用已验证的两版内核。"""
import argparse
import hashlib
import json
from pathlib import Path
import sys

import make_bench
import node_case
from route_permutation import balanced_routes,shuffled_routes,MODE

ROOT=node_case.ROOT
RECIPE=ROOT/'randomshift1215/recipe'
node_case.RECIPE=RECIPE
PINS=dict(sentinel='6d2993886ed248f7c0425550a989406ffdb8d777',original='2e382568da63fe28f45f4397949465a0d20980e1')


def setup():
    assert RECIPE.is_dir()
    for variant,pin in PINS.items():
        folder=ROOT/variant
        provenance=json.loads((folder/'ep32-build-source.json').read_text())
        assert provenance['original_revision']==pin and provenance['tilexr']=='365cb557d05ffa9d94e5d04b41596d08a3df0385'
        for name,expected in provenance['kernel_sha256'].items():
            with (folder/name).open('rb') as stream:assert hashlib.file_digest(stream,'sha256').hexdigest()==expected
        assert (folder/'deep_gemm/_C.cpython-312-aarch64-linux-gnu.so').is_file()
    source=Path('/home/cyj/DeepGEMM-Ascend/scripts/profiling/combine_only')
    bench=(source/'bench.py').read_text()
    launcher=(source/'run-case.sh').read_text()
    assert hashlib.sha256(bench.encode()).hexdigest()=='a030943e18e5922d56fe9d2db94acd8c62db4b2c2a7a4416582424f7c012baca'
    assert hashlib.sha256(launcher.encode()).hexdigest()=='95cd8c4a052f3f8809800f2b696f9d888d09020cb7f422bc51d5c739d98c5821'
    bench=make_bench.bench32(bench)
    route_line='        routes = [balanced_route_ids(tokens, topk, experts, world, source) for source in range(world)]'
    bench=make_bench.once(bench,route_line,route_line+'''
        from route_permutation import shuffled_routes
        routes, routing = shuffled_routes(routes)
        local_routing = routing['ranks'][rank]
        (args.output / f'rank{rank:02d}-routing.json').write_text(json.dumps(local_routing, separators=(',', ':')))
''')
    bench=make_bench.once(bench,'stats_sum=int(stats.sum().item()),',
        "routing='balanced-token-permutation', routing_seed=local_routing['seed'], permutation_sha256=local_routing['permutation_sha256'], routes_sha256=local_routing['routes_sha256'], stats_sum=int(stats.sum().item()),")
    compile(bench,'<randomshift-bench>','exec')
    (RECIPE/'bench.py').write_text(bench)
    (RECIPE/'run-case.sh').write_text(make_bench.launcher32(launcher))
    (RECIPE/'run-env.sh').write_text((ROOT/'recipe/run-env.sh').read_text())
    _,metadata=shuffled_routes(balanced_routes())
    plan=dict(world_size=32,local_ranks=8,bs=256,batch_scope='tokens per rank',hidden=5120,intermediate=2304,
        experts=384,topk=6,shared=1,mode='LL1 combine-only',backend='mte',routing=metadata,
        performance=dict(warmups=10,rounds=30,phase_trace=False,output_check=False),
        profiling=dict(warmups=2,rounds=1,phase_trace=True,output_check=True),
        generated={name:hashlib.sha256((RECIPE/name).read_bytes()).hexdigest() for name in ('bench.py','run-case.sh','route_permutation.py')})
    (RECIPE/'benchmark-plan.json').write_text(json.dumps(plan,indent=2))
    for variant in PINS:
        names=make_bench.phase_names(ROOT/variant/'deep_gemm/include/deep_gemm/ep64_dispatch/phase_trace.hpp')
        (RECIPE/('phase-names-'+variant+'.json')).write_text(json.dumps(names,indent=2))
    print(json.dumps(dict(stage='RANDOM_RECIPE_READY',routes_sha256=metadata['routes_sha256'],base_seed=metadata['base_seed'],
        expert_rows=128,bench_sha256=plan['generated']['bench.py'])))


def validate(config,result=None):
    assert config['bs']==256 and config['backend']=='mte' and 'randomshift1215' in config['case']
    result=node_case.validate_result(config,result or dict(case_summary=True,case=config['case'],node_rank=config['rank'],exit_code=0))
    _,metadata=shuffled_routes(balanced_routes())
    folder=ROOT/config['case']/('node'+str(config['rank']))
    for rank in range(config['rank']*8,config['rank']*8+8):
        expected=metadata['ranks'][rank]
        routing=json.loads((folder/f'rank{rank:02d}-routing.json').read_text())
        assert routing==expected,'PERMUTATION_PROVENANCE_MISMATCH'
        records=json.loads((folder/f'rank{rank:02d}.json').read_text())
        assert all(row['routing']==MODE and row['routing_seed']==expected['seed'] and
            row['permutation_sha256']==expected['permutation_sha256'] and row['routes_sha256']==metadata['routes_sha256'] for row in records)
    return dict(result,routing=MODE,routes_sha256=metadata['routes_sha256'])


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--setup',action='store_true')
    parser.add_argument('--verify-json')
    parser.add_argument('--config-json')
    args=parser.parse_args()
    if args.setup:
        setup();return 0
    config=json.loads(args.verify_json or args.config_json)
    if args.verify_json:
        result=validate(config)
    else:
        result=node_case.run(config)
        if result.get('status')=='PASS':result=validate(config,result)
    print(json.dumps(result),flush=True)
    return result['exit_code']


if __name__=='__main__':
    try:raise SystemExit(main())
    except Exception as error:
        print(json.dumps(dict(case_summary=True,status='ERROR',exit_code=1,error=type(error).__name__,detail=str(error)[:250])),flush=True)
        raise SystemExit(1)
