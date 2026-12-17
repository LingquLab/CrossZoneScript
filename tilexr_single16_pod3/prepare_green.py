"""为六组拓扑准备固定版本、私有构建与部署清单，绝不启动 NPU 测试。"""
import base64
import contextlib
import hashlib
import io
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tarfile
import tempfile

folder = Path(__file__).resolve().parent
sys.path.insert(0, str(folder))
from plan import BASE, BRANCH, REVISION, ROOT, create_plans, file_hashes, render
sys.path.insert(0, str(folder.parent / 'ep16_smoke'))
from auth import run_jump

base = Path(BASE)
base.mkdir(exist_ok=True, parents=True)
checkpoint = base / 'prepare-state.json'
record = dict(phase='ENVIRONMENT_INVENTORY', revision=REVISION, npu_started=False,
              device_binary_executed=False, execution_authorized=False)


def save():
    checkpoint.write_text(json.dumps(record, indent=2), encoding='utf-8')


def main():
    save()
    prior = json.loads(Path('D:/project/moegaMoePod/benchMark测试/tilexr-warm20-measure80-20261217/prepared-v1.json').read_text(encoding='utf-8'))
    assert prior['revision'] == '2f00de733b26ce88134074182724b1521a237eac'
    nodes = [row['node'] for row in prior['deployment']['nodes']
             if row['record'].get('status') == 'PREPARED' and row['node']['pod'] == 'pod3']
    assert len(nodes) >= 2 and all(57 <= n['suffix'] <= 64 for n in nodes)
    builder = next((n for n in nodes if n['suffix'] == 57), nodes[0])
    record.update(phase='PINNED_SOURCE_FETCH', candidate_nodes=nodes, builder=builder)
    save()
    git = ['git', '-c', 'core.autocrlf=false', '-c', 'core.eol=lf']
    clone = Path(tempfile.mkdtemp(prefix='tilexr-warm20-'))
    commands = [git + ['clone', '--depth', '1', '--branch', BRANCH, 'https://github.com/LingquLab/TileXR.git', str(clone)],
                git + ['-C', str(clone), 'fetch', '--depth', '1', 'origin', REVISION],
                git + ['-C', str(clone), 'checkout', '--detach', REVISION],
                git + ['-C', str(clone), 'submodule', 'update', '--init', '--depth', '1', '3rdparty/spdlog']]
    for index, argv in enumerate(commands):
        process = subprocess.run(argv, capture_output=True, timeout=160)
        (base / ('source-step-%d.log' % index)).write_bytes(process.stdout + process.stderr)
        assert process.returncode == 0, 'Pinned source preparation failed at step ' + str(index)
    assert subprocess.check_output(git + ['-C', str(clone), 'rev-parse', 'HEAD'], text=True).strip() == REVISION
    matrix = json.loads((clone / 'tests/memory/peer_send/scenarios.json').read_text())
    packed = io.BytesIO()
    with tarfile.open(fileobj=packed, mode='w:gz', dereference=True) as archive:
        for name in ['CMakeLists.txt', 'LICENSE', 'src/comm', 'src/profiling', 'src/cmake', 'src/common',
                     'include', 'examples/profiling', 'tests/memory/peer_send', '3rdparty/spdlog/include']:
            archive.add(clone / name, arcname=name)
    archive_bytes = packed.getvalue()
    assert len(archive_bytes) < 12 * 1024 * 1024
    payload = json.dumps(dict(revision=REVISION, root=ROOT, archive=base64.b64encode(archive_bytes).decode()))
    deploy = (folder / 'deploy_node.py').read_text().replace('__ROOT__', repr(ROOT)).replace('__REVISION__', repr(REVISION))
    compile(deploy, 'deploy_node', 'exec')
    config = dict(revision=REVISION, root=ROOT, builder=builder, nodes=nodes, payload=payload,
                  build64=base64.b64encode((folder / 'build_node.py').read_bytes()).decode(),
                  deploy64=base64.b64encode(deploy.encode()).decode())
    remote = (folder / 'prepare_jump.py').read_text().replace('__CONFIG__', repr(config))
    compile(remote, 'prepare_jump', 'exec')
    record.update(phase='CPU_BUILD_AND_DEPLOY', source_archive_sha256=hashlib.sha256(archive_bytes).hexdigest())
    save()
    deployment = json.loads(run_jump('python3 -', input_data=remote.encode(), timeout=1050))
    (base / 'deployment-v1.json').write_text(json.dumps(deployment, indent=2), encoding='utf-8')
    build = deployment['build']
    assert build.get('status') == 'PREPARED', 'CPU build failed; inspect green-local build log'
    prepared = [row['node'] for row in deployment['nodes'] if row['record'].get('status') == 'PREPARED']
    artifact_hashes = {name: digest for name, digest in build['sha256'].items()
                       if name.endswith(('.so', '.o')) or name == 'bin/tilexr_peer_send_host'}
    assert 'bin/tilexr_peer_send_host' in artifact_hashes and 'lib/libtile-comm.so' in artifact_hashes
    candidates = create_plans(matrix, prepared, artifact_hashes)
    original = next(p for p in candidates if p['name'] == 'warm20-same_pod3-v1')
    import copy
    plans = []
    for index, (name, mode, copies, samples, scope) in enumerate([
        ('single16-pod3-no-warmup-v1', '--single-packet-16', 1, 16,
         'ub_to_remote_single_copy_mte3s_16samples_no_warmup'),
        ('loop16-pod3-no-warmup-v1', '--single-packet-loop16', 16, 1,
         'ub_to_remote_mte3s_16copies_one_launch_no_warmup_final_pipe_all')]):
        plan = copy.deepcopy(original)
        measurement = dict(packet_bytes=512, address_alignment_bytes=512, source_local_device=0,
                           total_iterations_per_kernel=copies, warmup_iterations_per_kernel=0,
                           measured_iterations_per_kernel=copies, group_warmups_per_target=0,
                           measured_groups_per_target=samples, cross_host_target_local_devices=[0,4])
        plan.update(name=name, run_id='tilexr-4abdd6b8-'+name, mode=mode,
                    expected_timing_scope=scope, samples_per_target=samples,
                    copies_per_kernel=copies, control_port=58100+index*100,
                    comm_port=58120+index*100, domain=49, idle_required_seconds=5,
                    measurement=measurement)
        from plan import launch_preview
        plan['launch_preview'] = launch_preview(plan)
        plans.append(plan)
    for plan in plans:
        directory = base / 'plans' / plan['name']
        directory.mkdir(parents=True, exist_ok=True)
        (directory / 'config.json').write_text(json.dumps(plan, indent=2), encoding='utf-8')
        (directory / 'controller.py').write_text(render(plan, folder), encoding='utf-8')
    record.update(phase='PREPARED_NOT_RUN', status='PREPARED', root=ROOT,
                  build=build, deployment=deployment, plans=plans, script_sha256=file_hashes(folder))
    save()
    (base / 'prepared-v1.json').write_text(json.dumps(record, indent=2), encoding='utf-8')
    primary = {key: digest for key, digest in build['sha256'].items()
               if key in ('bin/tilexr_peer_send_host', 'lib/libtilexr-peer-send.so',
                          'lib/libtile-comm.so', 'lib/tilexr/kernels/tilexr_peer_send.o')}
    summary = dict(phase=record['phase'], status='PREPARED', revision=REVISION,
                   npu_started=False, device_binary_executed=False, execution_authorized=False,
                   build_exit=build['build_exit'], sdk=build['sdk'], binary_sha256=primary,
                   nodes=[dict(host=row['node']['host'], pod=row['node']['pod'], container=row['node']['container'],
                               status=row['record']['status'], files_verified=row['record'].get('files_verified', 0),
                               cpu_preflight_exit=row['record'].get('cpu_preflight_exit')) for row in deployment['nodes']],
                   scenarios=[dict(name=p['name'], world=p['world'], mode=p['mode'],
                                   candidate_node_sets=len(p['candidate_node_sets']),
                                   launch_preview_ranks=len(p['launch_preview'])) for p in plans],
                   measurement=measurement, evidence_saved=str(base / 'prepared-v1.json'))
    print(json.dumps(summary))


try:
    main()
except Exception as exc:
    record.update(phase='PREPARATION_FAILED', status='NOT_PASS', error_type=type(exc).__name__)
    save()
    print(json.dumps(dict(phase=record['phase'], status=record['status'], revision=REVISION,
                         npu_started=False, device_binary_executed=False,
                         error_type=type(exc).__name__, evidence_saved=str(checkpoint))))
    raise SystemExit(1)
