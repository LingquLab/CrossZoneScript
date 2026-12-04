"""Isolated deployment and queued captures for original plus the exact user patch."""
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import zipfile

SHA='81e785dc30f1785fbf936c9af59ed19940a636f3'
BUILD=Path('/mnt/share/ep64-flash-region-x/artifacts-metadata-packed')/SHA/'crlf-preserved'
SHARE=Path('/mnt/share/ep64-flash-region-x/metadata-packed-queued')
LOCAL=Path('/deepep-test/metadata-packed-runs')
PYTHONS=dict(historical='/deepep-test/timer-env-main/bin/python',patched=f'/deepep-test/metadata-packed-env/{SHA}/bin/python')
ORDER=('historical','patched','patched','historical')
FILES=('benchmark.py','analyze.py','kernel_analysis.py','reference_test_mega_moe_perf.py','AGENTS.md')


def sha(data):
    return hashlib.sha256(data).hexdigest()


def prepare(options):
    root=SHARE/options['experiment_id'];root.mkdir(parents=True,exist_ok=False)
    build=json.loads((BUILD/'build-result.json').read_text())
    assert build['ok'] and build['candidate_commit']==SHA
    patched=json.loads((BUILD/'manifest.json').read_text())
    wheel=Path(patched['wheel']);assert sha(wheel.read_bytes())==patched['wheel_sha256']
    original=Path('/mnt/share/ep64-flash-region-x/artifacts-timer/main-timer-fc5a2b9')/wheel.name
    assert sha(original.read_bytes())==patched['base_wheel_sha256']
    with zipfile.ZipFile(original) as package:
        hashes={name.removeprefix('deep_gemm/'):sha(package.read(name)) for name in package.namelist()
                if name.startswith('deep_gemm/') and name.endswith(('.py','.hpp','.so'))}
    arms=dict(historical=dict(commit=patched['base_commit'],python=PYTHONS['historical'],wheel=str(original),
              wheel_sha256=patched['base_wheel_sha256'],runtime_hashes=hashes),
        patched=dict(commit=SHA,python=PYTHONS['patched'],wheel=str(wheel),wheel_sha256=patched['wheel_sha256'],
                     runtime_hashes=patched['runtime_hashes']))
    changed=[name for name in hashes if hashes[name]!=patched['runtime_hashes'][name]]
    assert set(changed)=={name.removeprefix('deep_gemm/') for name in build['changed_runtime_files']}
    for name in FILES:
        data=options['files'][name].encode()
        assert sha(data)==options['sha256'][name]
        if name.endswith('.py'):compile(data,name,'exec')
        (root/name).write_bytes(data)
    manifest=dict(experiment_id=options['experiment_id'],candidate_commit=SHA,source_delta_sha256=build['source_delta_sha256'],
        arms=arms,files=options['sha256'],order=list(ORDER),low_latency_by_block=[False]*4,
        capture_calls=30,discarded_calls=5,retained_calls=25,padding_shape=[20000,30000],padding_dtype='float32',exp_calls=20,
        timer_buffers_preallocated=30,passive_timer_enabled=True,changed_runtime_files=changed,
        reused_native_sha256=build['reused_native_sha256'])
    (root/'manifest.json').write_text(json.dumps(manifest,indent=2))
    return dict(ok=True,experiment_id=options['experiment_id'],root=str(root),candidate_commit=SHA,
        order=list(ORDER),low_latency_by_block=manifest['low_latency_by_block'],
        arms={arm:{k:v for k,v in spec.items() if k!='runtime_hashes'} for arm,spec in arms.items()})


def deploy(options):
    root=SHARE/options['experiment_id'];manifest=json.loads((root/'manifest.json').read_text())
    spec=manifest['arms']['patched'];python=Path(spec['python'])
    assert not python.parent.parent.exists(),'Inspect previous deployment rather than replay'
    assert sha(Path(spec['wheel']).read_bytes())==spec['wheel_sha256']
    logs=LOCAL/options['experiment_id']/'deployment';logs.mkdir(parents=True,exist_ok=False)
    shell='set -e\n/usr/local/python3.12.13/bin/python -m venv --system-site-packages '+str(python.parent.parent)+'\n'
    shell+=f'{python} -m pip install --no-index --no-deps --force-reinstall {spec["wheel"]}'
    with (logs/'install.log').open('w') as log:
        result=subprocess.run(['bash','-lc',shell],stdout=log,stderr=subprocess.STDOUT,timeout=180)
    assert result.returncode==0,str(logs/'install.log')
    return dict(ok=True,python=str(python),candidate_commit=SHA)


def audit(options):
    root=SHARE/options['experiment_id'];manifest=json.loads((root/'manifest.json').read_text())
    arm=options['arm'];spec=manifest['arms'][arm]
    package=Path(importlib.util.find_spec('deep_gemm').origin).parent.resolve()
    expected=Path(spec['python']).parent.parent/'lib/python3.12/site-packages/deep_gemm'
    assert package==expected,(str(package),str(expected))
    for name,digest in spec['runtime_hashes'].items():assert sha((package/name).read_bytes())==digest,name
    for name,digest in manifest['files'].items():assert sha((root/name).read_bytes())==digest,name
    return dict(ok=True,arm=arm,commit=spec['commit'],verified_runtime_files=len(spec['runtime_hashes']))


def run(options):
    root=SHARE/options['experiment_id'];manifest=json.loads((root/'manifest.json').read_text())
    arm,node,block=options['arm'],options['node_rank'],options['block']
    assert manifest['order'][block]==arm
    low=manifest['low_latency_by_block'][block]
    parent=LOCAL/options['experiment_id']/f'block_{block}_{arm}'/f'node_{node}'
    parent.mkdir(parents=True,exist_ok=False)
    python=manifest['arms'][arm]['python']
    shell='\n'.join(['set -e','source /usr/local/Ascend/cann/set_env.sh',
        'unset PYTHONHOME PYTHONPATH DG_JIT_CACHE_DIR DJ_JIT_CACHE_DIR',
        'export LD_LIBRARY_PATH=/usr/local/python3.12.13/lib/python3.12/site-packages/torch/lib:/usr/local/python3.12.13/lib/python3.12/site-packages/torch_npu/lib:${LD_LIBRARY_PATH:-}',
        f'export MASTER_ADDR=141.61.54.180 MASTER_PORT={30330+block} WORLD_SIZE=8 RANK={node}',
        'export HCCL_SOCKET_IFNAME="=enp35s0f2" GLOO_SOCKET_IFNAME=enp35s0f2 ASCEND_RT_VISIBLE_DEVICES=0,1,2,3,4,5,6,7 HCCL_NPU_SOCKET_PORT_RANGE=auto',
        'export DG_JIT_KERNEL_DEBUG_INFO=0 DG_JIT_DEBUG=0 DG_JIT_PRINT_COMPILER_COMMAND=0 DG_PRINT_CONFIGS=0',
        'export DG_JIT_CACHE_DIR='+str(parent/'jit'),
        f'exec timeout --signal=TERM --kill-after=20s 1500 {python} -I -u {root}/benchmark.py --arm {arm} --block {block} --low-latency {int(low)} --output-dir {parent}/results --reference-dir {LOCAL/options["experiment_id"]}/reference/node_{node}'])
    (parent/'run-config.json').write_text(json.dumps(dict(**options,manifest=manifest,python=python),indent=2))
    with (parent/'test.log').open('w') as log:
        result=subprocess.run(['bash','-lc',shell],stdout=log,stderr=subprocess.STDOUT,timeout=1530)
    content=(parent/'test.log').read_text(errors='replace')
    value=dict(ok=result.returncode==0 and 'QUEUED_PACKED_CAPTURE_OK' in content,test_exit_code=result.returncode,
        arm=arm,block=block,low_latency=low,directory=str(parent),
        metadata_files=len(list((parent/'results').rglob('capture-metadata.json'))))
    (parent/'run-result.json').write_text(json.dumps(value,indent=2))
    return value


def collect(options):
    root=SHARE/options['experiment_id'];node,arm,block=options['node_rank'],options['arm'],options['block']
    parent=LOCAL/options['experiment_id']/f'block_{block}_{arm}'/f'node_{node}'
    assert json.loads((parent/'run-result.json').read_text())['ok']
    output=root/'parsed'/f'block_{block}_{arm}'/f'node_{node}.json'
    if output.exists():
        value=json.loads(output.read_text())
        assert value['ok'] and value['node_rank']==node and value['block']==block and value['arm']==arm
        return dict(**value,parsed_path=str(output),parsed_sha256=sha(output.read_bytes()),reused_saved_parsing=True)
    spec=importlib.util.spec_from_file_location('metaopt_analysis',root/'analyze.py')
    analysis=importlib.util.module_from_spec(spec);spec.loader.exec_module(analysis)
    files=sorted((parent/'results').rglob('capture-metadata.json'));assert len(files)==8
    ranks=[analysis.parse_rank(path.parent) for path in files]
    assert sorted(row['rank'] for row in ranks)==list(range(node*8,node*8+8))
    value=dict(ok=True,node_rank=node,block=block,arm=arm,ranks=ranks)
    output.parent.mkdir(parents=True,exist_ok=True);output.write_text(json.dumps(value,indent=2))
    return dict(**value,parsed_path=str(output),parsed_sha256=sha(output.read_bytes()))


def diagnose(options):
    parent=LOCAL/options['experiment_id']/f'block_{options["block"]}_{options["arm"]}'/f'node_{options["node_rank"]}'
    log=parent/'test.log';result=dict(ok=True,log_exists=log.exists(),directory=str(parent))
    if log.exists():
        lines=log.read_text(errors='replace').splitlines()
        result.update(bytes=log.stat().st_size,
            frames=[v[:500] for v in lines if v.lstrip().startswith('File ')][-8:],
            errors=[v[:650] for v in lines if any(x in v for x in ('Error:','error:','AssertionError','EI00','ERR0','retCode=','timeout'))][-14:])
    saved=parent/'run-result.json'
    if saved.exists():result['saved_run']=json.loads(saved.read_text())
    return result


if __name__=='__main__':
    try:
        print(json.dumps(globals()[sys.argv[1]](json.load(sys.stdin))))
    except Exception as error:
        print(json.dumps(dict(ok=False,reason=type(error).__name__,detail=str(error)[:500])))
        sys.exit(1)
