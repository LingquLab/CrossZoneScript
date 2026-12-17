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
stage='ENVIRONMENT_INVENTORY'
record = dict(phase='ENVIRONMENT_INVENTORY', revision=REVISION, npu_started=False,
              device_binary_executed=False, execution_authorized=False)


def save():
    checkpoint.write_text(json.dumps(record, indent=2), encoding='utf-8')


def main():
    global stage
    if checkpoint.exists():
        previous=base/'prepare-history'/__import__('uuid').uuid4().hex
        previous.mkdir(parents=True,exist_ok=False)
        for path in base.glob('*.json'):
            __import__('shutil').copyfile(path,previous/path.name)
    save()
    with contextlib.redirect_stdout(io.StringIO()):
        runpy.run_path(str(folder/'inventory_green.py'),run_name='__main__')
    inventory=json.loads((base/'inventory-v1.json').read_text(encoding='utf-8'))
    nodes=[]
    for row in inventory['hosts']:
        envs=[env for env in row.get('environments',[]) if env.get('sdk')=='/usr/local/Ascend/cann-9.3.0.P257' and env.get('device_nodes')==list(range(8)) and env.get('image_id')]
        if not envs:continue
        envs.sort(key=lambda env:(env['container']!='megamoe_hzy_p257',env['container']))
        env=envs[0]
        nodes.append(dict(host=row['host'],suffix=row['suffix'],port=row['port'],pod=row['pod'],container=env['container'],python=env['python'],image_id=env['image_id'],sdk=env['sdk'],driver_version=row.get('driver_version',[])))
    assert len(nodes)>=2 and all(n['pod']=='pod3' for n in nodes), 'Need two running compatible containers in pod3'
    builder = next((n for n in nodes if n['suffix'] == 57), nodes[0])
    record.update(phase='PINNED_SOURCE_FETCH', candidate_nodes=nodes, builder=builder)
    save()
    stage='PINNED_SOURCE_FETCH'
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
    exporter_source=(clone/'tests/memory/peer_send/export_copy_trace.py').read_bytes()
    (base/'export_copy_trace.py').write_bytes(exporter_source)
    compile(exporter_source.decode(),'export_copy_trace.py','exec')
    exporter64=base64.b64encode(exporter_source).decode()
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
    stage='CPU_BUILD_AND_DEPLOY'
    deployment = json.loads(run_jump('python3 -', input_data=remote.encode(), timeout=1050))
    record['deployment']=deployment
    save()
    (base / 'deployment-v1.json').write_text(json.dumps(deployment, indent=2), encoding='utf-8')
    build = deployment['build']
    assert build.get('status') == 'PREPARED', 'CPU build failed; inspect green-local build log'
    prepared = [row['node'] for row in deployment['nodes'] if row['record'].get('status') == 'PREPARED']
    artifact_hashes = {name: digest for name, digest in build['sha256'].items()
                       if name.endswith(('.so', '.o')) or name == 'bin/tilexr_peer_send_host'}
    assert 'bin/tilexr_peer_send_host' in artifact_hashes and 'lib/libtile-comm.so' in artifact_hashes
    stage='PREPARE_DISABLED_CASES'
    assert len(prepared)>=2, 'Need two successfully deployed pod3 nodes'
    candidates = create_plans(matrix, prepared, artifact_hashes)
    original = next(p for p in candidates if p['name'] == 'warm20-same_pod3-v1')
    import copy
    plans = []
    measurement=dict(packet_bytes=512,address_alignment_bytes=512,source_local_device=0,
                     total_iterations_per_kernel=100,warmup_iterations_per_kernel=20,
                     measured_iterations_per_kernel=80,group_warmups_per_target=0,
                     measured_groups_per_target=1,cross_host_target_local_devices=[0,4],
                     markers_per_copy=3,boundary_markers=6,profiling_lanes=101)
    for index,(policy,mode) in enumerate([('pipe_mte3','--copy-trace-pipe-mte3'),('mte3_s','--copy-trace-mte3-s'),('no_wait','--copy-trace-no-wait')]):
        plan=copy.deepcopy(original)
        name='copytrace-'+policy+'-pod3-v1'
        plan.update(name=name,run_id='tilexr-4abdd6b8-'+name,mode=mode,trace_policy=policy,
                    control_port=59300+index*100,comm_port=59320+index*100,domain=52,
                    idle_required_seconds=5,measurement=measurement,exporter64=exporter64)
        from plan import launch_preview
        plan['launch_preview']=launch_preview(plan)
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
                   kernel_entry_verified=build.get('kernel_entry_verified',False),
                   exporter_preflight=build.get('exporter_preflight',False),
                   instruction_inspection=build.get('instruction_inspection'),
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
    record.update(phase='PREPARATION_FAILED', status='NOT_PASS', error_type=type(exc).__name__,error_stage=stage,assertion=str(exc)[:200] if isinstance(exc,AssertionError) else None)
    save()
    print(json.dumps(dict(phase=record['phase'], status=record['status'], revision=REVISION,
                         npu_started=False, device_binary_executed=False,
                         error_type=type(exc).__name__, error_stage=stage,
                         assertion=record['assertion'], build_errors=record.get('deployment',{}).get('build',{}).get('errors',[])[:4], evidence_saved=str(checkpoint))))
    raise SystemExit(1)
