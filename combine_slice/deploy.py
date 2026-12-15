"""Deploy the prepared candidate, real main and reusable session worker; no NPU work."""
import argparse
import importlib.util
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'mega_env'))
from pod_probe import run_jump


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True)
    args = json.loads(Path(parser.parse_args().args_file).read_text())
    here = Path(__file__).resolve().parent
    spec = importlib.util.spec_from_file_location('verified_previous_deployer', here.parent / 'bs1024_ablate/deploy.py')
    base = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(base)
    packages = json.loads((here / 'packages.json').read_text())
    built = json.loads((Path.cwd() / 'combine-slice-prepare-report.json').read_text())
    assert built['ready'] and len(built['builds']) == 1
    assert built['builds'][0]['revision'] == packages[1]['revision']
    assert built['builds'][0]['build'] == 'BUILD_AND_IMPORT_OK ' + packages[1]['binary_sha256']
    worker = (here / 'worker.py').read_text()
    helpers = {name: (here / name).read_text() for name in ['plan.py', 'trace_summary.py']}
    cpu = base.CPU.replace('bs1024-ablate-e5b6781b-node', 'combine-slice-e5b6781b-node')
    old = "pathlib.Path('/dev/shm/bs1024-trace2-e5b6781b-node'+str(NODE))/destination.name"
    assert cpu.count(old) == 1
    cpu = cpu.replace(old, "pathlib.Path('/dev/shm/bs1024-ablate-e5b6781b-node'+str(NODE))/destination.name")
    cpu = cpu.replace('worker_ablate.py', 'worker_slice.py')
    point = "(root/'prepared.json').write_text(json.dumps(row))"
    assert cpu.count(point) == 1
    cpu = cpu.replace(point, "for name,content in HELPERS.items():\n compile(content,name,'exec');(root/name).write_text(content)\nrow['helper_sha256']={name:hashlib.sha256(content.encode()).hexdigest() for name,content in HELPERS.items()}\n" + point)
    cpu = 'HELPERS=' + repr(helpers) + '\n' + cpu
    jump = base.JUMP.replace('bs1024-ablate-e5b6781b', 'combine-slice-e5b6781b').replace('candidate-13ccc51', 'candidate-7f679f3').replace('==3', '==2')
    code = 'PACKAGES=' + repr(packages) + '\nWORKER=' + repr(worker) + '\nCHILD=' + repr(base.CHILD) + '\nCPU=' + repr(cpu) + '\n' + jump
    compile(code, 'combine-slice-cpu-deploy', 'exec')
    with tempfile.TemporaryFile() as stream:
        stream.write(code.encode())
        stream.seek(0)
        report = json.loads(run_jump(args, 'python3 -', input_file=stream, timeout=420))
    (Path.cwd() / 'combine-slice-deploy.json').write_text(json.dumps(report))
    print(json.dumps(report, separators=(',', ':')))
    assert report['ready'], 'CPU_DEPLOY_NOT_READY'


if __name__ == '__main__':
    main()
