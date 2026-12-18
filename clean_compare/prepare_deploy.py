"""Build and deploy the pinned clean comparison without querying or allocating NPU resources."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import json
from pathlib import Path
import sys
import tempfile

ROOT='/dev/shm/small-bs-clean-e5b6781b-node0'
SOURCES=[
 ('candidate','WUHUastronaut/DeepGEMM-Ascend-public','5e15a3838dc6a9789bc08d4b58e158a82d68ef4e','63f4aab612933c27cc114b2aca35d652d64fd193f7ec4750ef27cec4e998e512'),
 ('deep-jit','deepseek-ai/DeepJIT','18fe520b0473fc45d32d2f0e86923da707de19ab','14de8ba4b2628b08ebd95a63f85b9d8c096d7b8745646f7d0de72d0690584804'),
 ('magic_enum','Neargye/magic_enum','b233b96e49d371bad00300f59b5ba581100b8745','b074fa5fb039f81d793f95cbdd564482f6c2062b88517efc578763ace2f00abb')]


def deploy_sources(here,base):
    cpu=base.CPU.replace('bs1024-ablate-e5b6781b-node','small-bs-clean-e5b6781b-node')
    cpu=cpu.replace("pathlib.Path('/dev/shm/bs1024-trace2-e5b6781b-node'+str(NODE))", "pathlib.Path('/dev/shm/combine-slice-e5b6781b-node'+str(NODE))")
    cpu=cpu.replace('worker_ablate.py','worker.py')
    point="(root/'prepared.json').write_text(json.dumps(row))"
    assert cpu.count(point)==1
    extra="""for name,content in HELPERS.items():
 compile(content,name,'exec');(root/name).write_text(content)
row['helper_sha256']={name:hashlib.sha256(content.encode()).hexdigest() for name,content in HELPERS.items()}
row['comparison_cases']=12;row['initializations']=4;row['npu_queries_run']=False
row['device_jit']='deferred_until_authorized_NPU_initialization'
"""
    cpu=cpu.replace(point,extra+point)
    # Refuse to change any deployment while this session still owns workers, even under an older root.
    guard="""for proc in pathlib.Path('/proc').glob('[0-9]*/environ'):
 try:environment=proc.read_bytes().split(b'\\0')
 except OSError:continue
 for value in environment:
  if value.startswith(b'MEGAMOE_TEST_ROOT='):
   assert b'combine-slice-e5b6781b-node' not in value and b'small-bs-clean-e5b6781b-node' not in value,'OWNED_WORKER_ACTIVE'
"""
    cpu=cpu.replace("(root/'import-stages').mkdir(exist_ok=True);verified=[]",guard+"\n(root/'import-stages').mkdir(exist_ok=True);verified=[]")
    # Hash the existing CPU reference tensors without importing them onto a device.
    cpu=cpu.replace("compile(WORKER,'worker.py','exec')", "reference_hashes=[]\nfor rank in range(NODE*8,NODE*8+8):\n for bs in [32,64,128,256,512,1024]:\n  for seed in [0,1]:\n   path=golden/f'bs{bs}_rank{rank:04d}_seed{seed}.pt'\n   reference_hashes.append((path.name,hashlib.sha256(path.read_bytes()).hexdigest()))\n(root/'reference-manifest.json').write_text(json.dumps(reference_hashes))\ncompile(WORKER,'worker.py','exec')")
    cpu=cpu.replace("'references_verified':True", "'references_verified':True,'reference_files':len(reference_hashes),'reference_manifest_sha256':hashlib.sha256(json.dumps(reference_hashes).encode()).hexdigest()")
    jump=base.JUMP.replace('bs1024-ablate-e5b6781b','small-bs-clean-e5b6781b').replace('candidate-13ccc51','candidate-5e15a38').replace('==3','==2')
    jump=jump.replace("code='NODE='+str(node)","code='HELPERS='+repr(HELPERS)+'\\nNODE='+str(node)")
    return cpu,jump


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True);args=json.loads(Path(parser.parse_args().args_file).read_text())
    here=Path(__file__).resolve().parent;root=Path.cwd();sys.path.insert(0,str(here.parent/'hybrid_bench'))
    import prepare as builder
    import prepare_archive as archives
    sys.path.insert(0,str(here.parent/'mega_env'));from pod_probe import run_jump
    destination=root/'small-bs-clean-20261218-prepare-deploy.json'
    assert not destination.exists(),'PREPARATION_ALREADY_ATTEMPTED_READ_SAVED_STATE'
    report=dict(phase='CPU_BUILD_AND_DEPLOY',ready=False,npu_started=False,npu_queries_run=False,resource_locks_acquired=False,builds=[])
    def save():destination.write_text(json.dumps(report))
    save()
    try:
        packages=json.loads((here/'packages.json').read_text())
        assert packages[1]['revision']==SOURCES[0][2]
        builder.BUILD=builder.BUILD.replace('cd "$root/src"','cd "$root/src"\nmkdir -p "$root/tmp"\nexport TMPDIR="$root/tmp" TMP="$root/tmp" TEMP="$root/tmp" EP64_PYTHON=/usr/local/python3.12.13/bin/python3 PYTHONDONTWRITEBYTECODE=1')
        builder.BUILD=builder.BUILD.replace('import deep_gemm, torch, torch_npu','import torch, torch_npu, deep_gemm')
        builder.BUILD=builder.BUILD.replace('print(torch.__version__,torch_npu.__version__)','print("IMPORT_VALIDATED",torch.__version__,torch_npu.__version__,flush=True)')
        builder.BUILD=builder.BUILD.replace('command -v "$py" >"$root/python.txt"','if ! grep -q "^IMPORT_VALIDATED " "$root/import.log"; then echo EXTENSION_IMPORT_NOT_COMPLETED; exit 0; fi\ncommand -v "$py" >"$root/python.txt"')
        archives.CACHE=root/'small-bs-clean-20261218-verified-archives';archives.CACHE.mkdir(exist_ok=True)
        with ThreadPoolExecutor(max_workers=3) as pool:paths=dict(pool.map(archives.download,SOURCES))
        bundle,digest=archives.bundle('candidate',paths)
        build=builder.stage_and_build(args,bundle,digest,ROOT+'/candidate-5e15a38',packages[1]['revision'])
        assert build['build'].startswith('BUILD_AND_IMPORT_OK ')
        packages[1]['binary_sha256']=build['build'].split()[-1]
        assert len(packages[1]['binary_sha256'])==64
        report['builds']=[build];report['packages']=packages;save()
        spec=importlib.util.spec_from_file_location('clean_known_deployer',here.parent/'bs1024_ablate/deploy.py');base=importlib.util.module_from_spec(spec);spec.loader.exec_module(base)
        cpu,jump=deploy_sources(here,base)
        helpers={name:(here/name).read_text() for name in ['plan.py','runtime.py','supervisor.py','host.py','lock_holder.py']}
        worker=(here/'worker.py').read_text()
        code='PACKAGES='+repr(packages)+'\nWORKER='+repr(worker)+'\nHELPERS='+repr(helpers)+'\nCHILD='+repr(base.CHILD)+'\nCPU='+repr(cpu)+'\n'+jump
        compile(code,'clean-cpu-deployment','exec')
        with tempfile.TemporaryFile() as stream:
            stream.write(code.encode());stream.seek(0);deployment=json.loads(run_jump(args,'python3 -',input_file=stream,timeout=420))
        report.update(deployment);save()
        assert report['ready'] and len(report['nodes'])==8 and all(n['reference_files']==96 for n in report['nodes']),'DEPLOYMENT_NOT_READY'
        report.update(comparison_cases=12,initializations=4,device_jit='deferred_until_authorized_NPU_initialization',archive_sha256_verified=True)
        (root/'small-bs-clean-20261218-packages.json').write_text(json.dumps(packages));save()
    except (Exception,SystemExit) as error:
        report.update(ready=False,error_type=type(error).__name__)
        message=str(error)
        report['diagnostic']=message[:1300] if message.startswith('source verified at ') else 'INSPECT_SAVED_PREPARATION_LOGS'
        save()
    encoded=json.dumps(report,separators=(',',':'));assert len(encoded.encode())<16000;print(encoded)
    if not report['ready']:raise SystemExit(1)


if __name__=='__main__':main()
