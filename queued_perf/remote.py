"""Pinned package checks, queued profiler capture, and raw CSV collection."""
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import zipfile

SHARE=Path('/mnt/share/ep64-flash-region-x/queued-perf')
ARMS={
    'historical':dict(commit='fc5a2b91695f26d8b25cae971d8bd2b4b757b91e',
        python='/deepep-test/timer-env-main/bin/python',
        wheel='/mnt/share/ep64-flash-region-x/artifacts-timer/main-timer-fc5a2b9/deep_gemm-0.1.6-cp312-cp312-linux_aarch64.whl',
        wheel_sha256='da8908d81e30052ac4a12c149729d1c16dedaa534ba8942ab165a41338158b72'),
    'current':dict(commit='cfded8498a5aa0aefd58985f93bbf8a8f3af9a64',
        python='/deepep-test/internal-allgather-env/cfded8498a5aa0aefd58985f93bbf8a8f3af9a64/bin/python',
        wheel='/mnt/share/ep64-flash-region-x/artifacts-internal-allgather/cfded8498a5aa0aefd58985f93bbf8a8f3af9a64/deep_gemm-0.1.6-cp312-cp312-linux_aarch64.whl',
        wheel_sha256='48d1d63ddcb7ed4d51951faf093f7f49df633746b73b831c70e3b7a36b358563')}


def sha(data):return hashlib.sha256(data).hexdigest()


def prepare(options):
    root=SHARE/options['experiment_id']
    root.mkdir(parents=True,exist_ok=False)
    for name in ('benchmark.py','analyze.py','reference_test_mega_moe_perf.py','AGENTS.md'):
        data=options['files'][name].encode()
        assert sha(data)==options['sha256'][name],name
        if name.endswith('.py'):compile(data,name,'exec')
        (root/name).write_bytes(data)
    specs={}
    for arm,spec in ARMS.items():
        wheel=Path(spec['wheel'])
        assert sha(wheel.read_bytes())==spec['wheel_sha256']
        with zipfile.ZipFile(wheel) as package:
            hashes={name.removeprefix('deep_gemm/'):sha(package.read(name)) for name in package.namelist()
                    if name.startswith('deep_gemm/') and name.endswith(('.py','.hpp','.so'))}
        specs[arm]=dict(**spec,runtime_hashes=hashes)
    manifest=dict(experiment_id=options['experiment_id'],arms=specs,files=options['sha256'],
        order=['historical','current','current','historical'],iterations=30,retained=25,
        padding_shape=[20000,30000],padding_dtype='float32',exp_calls=20,
        config=dict(ep=64,bs=1024,topk=6,experts=384,hidden=5120,intermediate_hidden=2304,shared=1,routing='balanced'))
    (root/'manifest.json').write_text(json.dumps(manifest,indent=2))
    return dict(ok=True,experiment_id=options['experiment_id'],root=str(root),
                arms={name:{key:value for key,value in spec.items() if key!='runtime_hashes'} for name,spec in specs.items()})


def audit(options):
    root=SHARE/options['experiment_id']
    manifest=json.loads((root/'manifest.json').read_text())
    arm=options['arm'];spec=manifest['arms'][arm]
    package=Path(importlib.util.find_spec('deep_gemm').origin).parent.resolve()
    expected=Path(spec['python']).parent.parent/'lib/python3.12/site-packages/deep_gemm'
    assert package==expected,(str(package),str(expected))
    for name,digest in spec['runtime_hashes'].items():
        assert sha((package/name).read_bytes())==digest,name
    for name,digest in manifest['files'].items():
        assert sha((root/name).read_bytes())==digest,name
    return dict(ok=True,arm=arm,commit=spec['commit'],verified_runtime_files=len(spec['runtime_hashes']))


def run(options):
    root=SHARE/options['experiment_id']
    manifest=json.loads((root/'manifest.json').read_text())
    arm,node,block=options['arm'],options['node_rank'],options['block']
    assert manifest['order'][block]==arm
    parent=Path('/deepep-test/queued-perf-runs')/options['experiment_id']/f'block_{block}_{arm}'/f'node_{node}'
    parent.mkdir(parents=True,exist_ok=False)
    spec=manifest['arms'][arm]
    shell='\n'.join(['set -e','source /usr/local/Ascend/cann/set_env.sh',
        'unset PYTHONHOME PYTHONPATH DG_JIT_CACHE_DIR DJ_JIT_CACHE_DIR',
        'export LD_LIBRARY_PATH=/usr/local/python3.12.13/lib/python3.12/site-packages/torch/lib:/usr/local/python3.12.13/lib/python3.12/site-packages/torch_npu/lib:${LD_LIBRARY_PATH:-}',
        f'export MASTER_ADDR=141.61.54.180 MASTER_PORT={30210+block} WORLD_SIZE=8 RANK={node}',
        'export HCCL_SOCKET_IFNAME="=enp35s0f2" GLOO_SOCKET_IFNAME=enp35s0f2 ASCEND_RT_VISIBLE_DEVICES=0,1,2,3,4,5,6,7 HCCL_NPU_SOCKET_PORT_RANGE=auto',
        'export DG_JIT_KERNEL_DEBUG_INFO=0 DG_JIT_DEBUG=0 DG_JIT_PRINT_COMPILER_COMMAND=0 DG_PRINT_CONFIGS=0',
        'export DG_JIT_CACHE_DIR='+str(parent/'jit'),
        f'exec timeout --signal=TERM --kill-after=20s 1500 {spec["python"]} -I -u {root}/benchmark.py --arm {arm} --block {block} --output-dir {parent}/results'])
    (parent/'run-config.json').write_text(json.dumps(dict(**options,manifest=manifest,python=spec['python']),indent=2))
    with (parent/'test.log').open('w') as log:
        p=subprocess.run(['bash','-lc',shell],stdout=log,stderr=subprocess.STDOUT,timeout=1530)
    content=(parent/'test.log').read_text(errors='replace')
    result=dict(ok=p.returncode==0 and 'QUEUED_MEGA_MOE_CAPTURE_OK' in content,test_exit_code=p.returncode,
                arm=arm,block=block,directory=str(parent),metadata_files=len(list((parent/'results').rglob('capture-metadata.json'))))
    (parent/'run-result.json').write_text(json.dumps(result,indent=2))
    return result


def collect(options):
    root=SHARE/options['experiment_id'];node=options['node_rank'];arm=options['arm'];block=options['block']
    parent=Path('/deepep-test/queued-perf-runs')/options['experiment_id']/f'block_{block}_{arm}'/f'node_{node}'
    assert json.loads((parent/'run-result.json').read_text())['ok']
    text=(root/'analyze.py').read_text()
    namespace={'__name__':'queued_analysis'};exec(compile(text,'queued_analysis.py','exec'),namespace)
    files=sorted((parent/'results').rglob('capture-metadata.json'));assert len(files)==8
    ranks=[namespace['parse_rank'](path.parent) for path in files]
    assert sorted(row['rank'] for row in ranks)==list(range(node*8,node*8+8))
    result=dict(ok=True,node_rank=node,block=block,arm=arm,ranks=ranks)
    target=root/'parsed'/f'block_{block}_{arm}';target.mkdir(parents=True,exist_ok=True)
    output=target/f'node_{node}.json'
    assert not output.exists(),'Use saved parsed results instead of recollecting'
    output.write_text(json.dumps(result,indent=2))
    return dict(ok=True,node_rank=node,block=block,arm=arm,parsed_path=str(output),
                ranks=ranks,parsed_sha256=sha(output.read_bytes()))


def diagnose(options):
    root=Path('/deepep-test/queued-perf-runs')/options['experiment_id']/f'block_{options["block"]}_{options["arm"]}'/f'node_{options["node_rank"]}'
    log=root/'test.log';result=dict(ok=True,log_exists=log.is_file(),directory=str(root))
    if log.is_file():
        lines=log.read_text(errors='replace').splitlines()
        selected=[line[:550] for line in lines if any(v in line for v in ('Error','error:','Traceback','timeout','errorCode=','EI00','ERR0','retCode=','E39999','EE9999','failed:','HCCL','hccl'))]
        result.update(bytes=log.stat().st_size,diagnostics=selected[-18:],frames=[v[:450] for v in lines if v.lstrip().startswith('File ')][-9:])
    if options['node_rank'] in (0,2) and log.is_file():
        import re
        pids=set(re.findall(r'PID[:=\s]+(\d+)',log.read_text(errors='replace')))
        packet=[]
        for folder in (Path('/root/ascend/log/debug/plog'),Path('/root/ascend/log/run/plog')):
            for file in sorted(folder.glob('*.log')):
                if len(packet)>=2:break
                if abs(file.stat().st_mtime-log.stat().st_mtime)>180 or not any(pid in file.name for pid in pids):continue
                with file.open('rb') as stream:
                    stream.seek(max(0,file.stat().st_size-1048576))
                    errors=[line[:650] for line in stream.read().decode(errors='replace').splitlines() if '[ERROR]' in line]
                if errors:packet.append(dict(path=str(file),first_errors=errors[:6]))
        result['plogs']=packet
    return result


if __name__=='__main__':
    try:
        action=sys.argv[1];options=json.load(sys.stdin)
        print(json.dumps(globals()[action](options)))
    except Exception as error:
        print(json.dumps(dict(ok=False,reason=type(error).__name__,detail=str(error)[:450])))
        sys.exit(1)
