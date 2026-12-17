"""固定六组拓扑、启动参数及正式运行前必须满足的条件。"""
import hashlib
import itertools
import json
from pathlib import Path

REVISION = 'cc17f9f2b28828d38698c4dad106c365d70eb39e'
BRANCH = 'feat/mem-mte3s-warmup20-measure80'
ROOT = '/dev/shm/tilexr-warm20-measure80-4abdd6b8-phase-totals-pod3-v1'
BASE = 'D:/project/moegaMoePod/benchMark测试/tilexr-phase-totals-pod3-20261217'


def pod(suffix):
    assert 53 <= suffix <= 68
    return 'pod1' if suffix <= 56 else ('pod3' if suffix <= 64 else 'pod2')


def create_plans(matrix, nodes, hashes):
    assert matrix['measurement']['total_iterations_per_kernel'] == 100
    assert matrix['measurement']['warmup_iterations_per_kernel'] == 20
    assert matrix['measurement']['measured_iterations_per_kernel'] == 80
    assert len(matrix['scenarios']) == 6
    plans = []
    for index, scenario in enumerate(s for s in matrix['scenarios'] if s['name'] == 'same_pod3'):
        single = scenario['hosts_required'] == 1
        source = [n for n in nodes if n['pod'] in scenario['source_pods']]
        target = [n for n in nodes if n['pod'] in scenario['target_pods']]
        choices = [[n] for n in source] if single else [
            [a, b] for a, b in itertools.product(source, target) if a['host'] != b['host']]
        assert choices, 'No prepared nodes cover ' + scenario['name']
        for choice in choices:
            assert len(choice) * 8 == scenario['world']
        name = 'warm20-' + scenario['name'] + '-v1'
        plan = dict(scenario, revision=REVISION, root=ROOT, name=name,
                    run_id='tilexr-4abdd6b8-' + name, sha256=hashes,
                    candidate_node_sets=choices, nodes=choices[0],
                    master=choices[0][0]['host'], control_port=55200 + index * 100,
                    comm_port=55220 + index * 100, domain=47, sender_rank=0,
                    execution_authorized=False, phase='PREPARED_NOT_RUN',
                    measurement=matrix['measurement'], idle_required_seconds=5,
                    monitoring_seconds=900, batch_window_seconds=570,
                    cooldown_seconds=60, qualification_skipped_by_user=True)
        plan['launch_preview'] = launch_preview(plan)
        plans.append(plan)
    return plans


def launch_preview(plan):
    assert plan['world'] == 8 * len(plan['nodes'])
    rows = []
    for index, node in enumerate(plan['nodes']):
        for local in range(8):
            rank = index * 8 + local
            rows.append(dict(host=node['host'], port=node['port'], container=node['container'],
                             global_rank=rank, local_device=local,
                             argv=[plan['root'] + '/install/bin/tilexr_peer_send_host',
                                   str(plan['world']), str(rank), str(local), plan['master'],
                                   str(plan['control_port']), str(plan['domain']),
                                   str(plan['sender_rank']), plan['mode']]))
    assert {r['global_rank'] for r in rows} == set(range(plan['world']))
    return rows


def render(plan, folder):
    config = {k: v for k, v in plan.items() if k not in ('launch_preview', 'candidate_node_sets')}
    import base64
    for filename, key in [('supervisor.py', 'supervisor64'), ('host_helper.py', 'helper64')]:
        source = (folder / filename).read_text().replace('__CONFIG__', repr(config))
        compile(source, filename, 'exec')
        config[key] = base64.b64encode(source.encode()).decode()
    validator = (folder / 'validate.py').read_text()
    source = validator + '\n' + (folder / 'controller.py').read_text().replace('__CONFIG__', repr(config))
    compile(source, 'controller', 'exec')
    return source


def file_hashes(folder):
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(folder.glob('*.py'))}
