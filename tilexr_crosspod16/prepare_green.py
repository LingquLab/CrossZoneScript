"""复用 pod3 已验证的 16 次测试产物，准备两类跨 pod 场景，绝不启动 NPU。"""
import base64
import copy
import hashlib
import json
from pathlib import Path
import sys
import time
folder=Path(__file__).resolve().parent
sys.path.insert(0,str(folder))
from plan import BASE, REVISION, ROOT, launch_preview, file_hashes, render
sys.path.insert(0,str(folder.parent/'ep16_smoke'))
from auth import run_jump
base=Path(BASE);base.mkdir(parents=True,exist_ok=True)
checkpoint=base/'prepare-state.json'
stage='LOAD_PRIOR'
record=dict(phase='REUSE_AND_DEPLOY',revision=REVISION,npu_started=False,device_binary_executed=False,execution_authorized=False)
def save():checkpoint.write_text(json.dumps(record,indent=2),encoding='utf-8')
def inventory_age_seconds(path):
    # 文件落盘和当前时间都取自 Windows，不能要求另一台机器的采集时钟与它同源。
    age=abs(time.time()-path.stat().st_mtime)
    assert age < 900, 'Refresh container inventory before deployment'
    return age

def deployed_choices(candidates, prepared_nodes):
    # 历史清单只提供拓扑；容器名、镜像和 Python 必须来自本轮通过预检的节点。
    return [[prepared_nodes[node['host']] for node in pair] for pair in candidates
            if all(node['host'] in prepared_nodes for node in pair)]
try:
    import shutil, uuid
    previous=[base/name for name in ('prepare-state.json','deployment-v1.json','prepared-v1.json') if (base/name).exists()]
    if previous:
        history=base/'prepare-history'/uuid.uuid4().hex
        history.mkdir(parents=True,exist_ok=False)
        for path in previous:shutil.copyfile(path,history/path.name)
    save()
    oldbase=Path('D:/project/moegaMoePod/benchMark测试')
    prior=json.loads((oldbase/'tilexr-single16-pod3-20261217/prepared-v1.json').read_text(encoding='utf-8'))
    inventory=json.loads((oldbase/'tilexr-warm20-measure80-20261217/prepared-v1.json').read_text(encoding='utf-8'))
    assert prior['revision']==REVISION and prior['root']==ROOT and prior['status']=='PREPARED'
    stage='INVENTORY_FRESHNESS'
    inventory_path=base/'inventory-v1.json'
    current=json.loads(inventory_path.read_text(encoding='utf-8'))
    record['inventory_file_age_seconds']=inventory_age_seconds(inventory_path)
    stage='SELECT_RUNNING_CONTAINERS'
    nodes=[]
    for row in current['hosts']:
        envs=[env for env in row.get('environments',[]) if env.get('sdk')==prior['build']['sdk'] and env.get('device_nodes')==list(range(8)) and env.get('image_id')]
        if not envs:continue
        envs.sort(key=lambda env:(env['container']!='megamoe_hzy_p257',env['container']))
        env=envs[0]
        nodes.append(dict(host=row['host'],suffix=row['suffix'],port=row['port'],pod=row['pod'],container=env['container'],python=env['python'],image_id=env['image_id'],sdk=env['sdk'],driver_version=row.get('driver_version',[])))
    assert nodes, 'No running compatible containers found'
    stage='SELECT_EXISTING_ARTIFACT_HOLDER'
    holders={(row['node']['host'],row['node']['container']) for row in prior['deployment']['nodes'] if row['record']['status']=='PREPARED'}
    available=[node for node in nodes if (node['host'],node['container']) in holders]
    assert available, 'No running holder of the previously verified binaries'
    builder=next((node for node in available if node['host']==prior['builder']['host'] and node['container']==prior['builder']['container']),available[0])
    build=(folder/'reuse_build_node.py').read_text().replace('__ROOT__',repr(ROOT)).replace('__REVISION__',repr(REVISION))
    deploy=(folder/'deploy_node.py').read_text().replace('__ROOT__',repr(ROOT)).replace('__REVISION__',repr(REVISION))
    compile(build,'reuse_build_node','exec');compile(deploy,'deploy_node','exec')
    config=dict(revision=REVISION,root=ROOT,builder=builder,nodes=nodes,payload='{}',
                build64=base64.b64encode(build.encode()).decode(),deploy64=base64.b64encode(deploy.encode()).decode())
    remote=(folder/'prepare_jump.py').read_text().replace('__CONFIG__',repr(config))
    compile(remote,'prepare_crosspod_jump','exec')
    stage='CPU_DEPLOY_AND_PREFLIGHT'
    deployment=json.loads(run_jump('python3 -',input_data=remote.encode(),timeout=1050))
    (base/'deployment-v1.json').write_text(json.dumps(deployment,indent=2),encoding='utf-8')
    stage='VERIFY_ARTIFACT_IDENTITY'
    assert deployment['build']['status']=='PREPARED'
    assert deployment['build']['sha256']==prior['build']['sha256'], 'Prior validated artifact identity changed'
    prepared_nodes={row['node']['host']:row['node'] for row in deployment['nodes'] if row['record']['status']=='PREPARED'}
    prepared_hosts=set(prepared_nodes)
    hashes={name:digest for name,digest in deployment['build']['sha256'].items() if name.endswith(('.so','.o')) or name=='bin/tilexr_peer_send_host'}
    stage='BUILD_AVAILABLE_SCENARIOS'
    plans=[]; unavailable=[]
    for topology, oldname in [('pod1_to_pod2','warm20-pod1_to_pod2-v1'),('pod12_to_pod3','warm20-pod1_or_pod2_to_pod3-v1')]:
        original=next(p for p in inventory['plans'] if p['name']==oldname)
        choices=deployed_choices(original['candidate_node_sets'],prepared_nodes)
        if not choices:
            unavailable.append(dict(topology=topology,status='BLOCKED_ENVIRONMENT',reason='No compatible deployed pair',source_pods=original['source_pods'],target_pods=original['target_pods']))
            continue
        for mode,copies,samples,scope,label in [
            ('--single-packet-16',1,16,'ub_to_remote_single_copy_mte3s_16samples_no_warmup','single16'),
            ('--single-packet-loop16',16,1,'ub_to_remote_mte3s_16copies_one_launch_no_warmup_final_pipe_all','loop16')]:
            index=len(plans);name=label+'-'+topology+'-v1'
            plan=copy.deepcopy(original)
            measurement=dict(packet_bytes=512,address_alignment_bytes=512,source_local_device=0,total_iterations_per_kernel=copies,warmup_iterations_per_kernel=0,measured_iterations_per_kernel=copies,group_warmups_per_target=0,measured_groups_per_target=samples,cross_host_target_local_devices=[0,4])
            plan.update(revision=REVISION,root=ROOT,sha256=hashes,name=name,run_id='tilexr-4abdd6b8-'+name,
                        mode=mode,expected_timing_scope=scope,samples_per_target=samples,copies_per_kernel=copies,
                        comparison_group=topology,candidate_node_sets=choices,nodes=choices[0],master=choices[0][0]['host'],
                        control_port=58500+index*100,comm_port=58520+index*100,domain=51,
                        measurement=measurement,idle_required_seconds=5,execution_authorized=False)
            plan['launch_preview']=launch_preview(plan)
            directory=base/'plans'/name;directory.mkdir(parents=True,exist_ok=True)
            (directory/'config.json').write_text(json.dumps(plan,indent=2),encoding='utf-8')
            (directory/'controller.py').write_text(render(plan,folder),encoding='utf-8')
            plans.append(plan)
    assert plans, 'No cross-pod scenario has a compatible deployed pair'
    stage='SAVE_PREPARED_MANIFEST'
    record.update(unavailable_scenarios=unavailable,phase='PREPARED_NOT_RUN',status='PREPARED',root=ROOT,build=deployment['build'],deployment=deployment,plans=plans,script_sha256=file_hashes(folder),binaries_reused=True)
    save();(base/'prepared-v1.json').write_text(json.dumps(record,indent=2),encoding='utf-8')
    print(json.dumps(dict(phase=record['phase'],revision=REVISION,binaries_reused=True,npu_started=False,
                         unavailable_scenarios=unavailable,prepared_hosts=sorted(prepared_hosts),selected_environments=[dict(host=node['host'],container=node['container']) for node in nodes if node['host'] in prepared_hosts],plans=[dict(name=p['name'],world=p['world'],mode=p['mode'],candidates=len(p['candidate_node_sets']),idle_required_seconds=p['idle_required_seconds']) for p in plans],evidence_saved=str(base/'prepared-v1.json'))))
except Exception as exc:
    record.update(phase='PREPARATION_FAILED',status='NOT_PASS',error_type=type(exc).__name__,error_stage=stage,error_message=str(exc)[:200] if isinstance(exc,AssertionError) else None);save()
    print(json.dumps(dict(phase=record['phase'],revision=REVISION,npu_started=False,error_type=type(exc).__name__,error_stage=stage,error_message=record['error_message'],evidence_saved=str(checkpoint))))
    raise SystemExit(1)
