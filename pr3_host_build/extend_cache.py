"""按真实CANN元数据补齐离线wheel缓存，保留原缓存和所有已完成下载。"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import sys
import uuid

from linux_cache import download


def main():
    parser = argparse.ArgumentParser(description='PC补齐已确认CANN Python依赖，只下载到项目缓存')
    parser.add_argument('--args-file', type=Path, required=True, help='当前必须为空对象，依赖取自143号实际metadata检查')
    assert json.loads(parser.parse_args().args_file.read_text(encoding='utf-8')) == {}
    receipts = Path.cwd() / 'run/pr3-host-dependencies-20261209'
    base = json.loads((receipts / 'pc-cache-result.json').read_text(encoding='utf-8'))
    needs = json.loads((Path.cwd() / 'run/pr3-host-build-84048d5e3053/cann-requirements.json').read_text(encoding='utf-8'))
    assert base['status'] == 'passed' and needs['host'] == '141.61.94.143'
    run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S') + '-' + uuid.uuid4().hex[:8]
    root = Path('D:/cross_zone/DeepGEMM-Ascend/deployments') / ('pr3-host-cann-dependency-cache-' + run_id)
    root.mkdir(exist_ok=False)
    wheels = root / 'wheelhouse'
    wheels.mkdir()
    report = dict(action='extend_host_cache_from_cann_metadata', root=str(root), npu_tests_run=False,
                  phase='reuse_verified_base_wheels', requirements=needs['needed_requirements'])
    (receipts / 'pc-cache-extended-request.json').write_text(json.dumps(dict(root=str(root))), encoding='utf-8')
    try:
        for item in base['artifacts']:
            source = Path(item['path'])
            assert hashlib.sha256(source.read_bytes()).hexdigest() == item['sha256']
            target = (wheels if source.suffix == '.whl' else root) / source.name
            shutil.copy2(source, target)
        report['phase'] = 'download_cann_python_dependencies'
        specifications = [name + '==' + version for name, version in base['package_versions'].items()]
        specifications += needs['needed_requirements']
        metadata = download(wheels, root, specifications)
        artifacts = []
        for file in sorted(wheels.glob('*.whl')) + [root / 'host-development-headers.tar.gz']:
            artifacts.append(dict(path=str(file), name=file.name, size=file.stat().st_size,
                                  sha256=hashlib.sha256(file.read_bytes()).hexdigest()))
        versions = {name: parsed['Version'] for name, parsed in metadata.items()}
        report.update(status='passed', phase='extended_host_cache_ready', artifacts=artifacts,
            artifact_count=len(artifacts), linux_dependency_closure_verified=True,
            package_versions=versions, added_packages={name: version for name, version in versions.items() if name not in base['package_versions']})
    except Exception as exc:
        report.update(status='failed', error_type=type(exc).__name__,
                      reason=str(exc) if isinstance(exc, AssertionError) else 'inspect_pc_cache_logs')
    report['saved_report'] = str(root / 'result.json')
    (root / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    (receipts / 'pc-cache-extended-result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    exported = {key: value for key, value in report.items() if key not in ('artifacts', 'package_versions')}
    print(json.dumps(exported))
    return 0 if report['status'] == 'passed' else 1


if __name__ == '__main__':
    sys.exit(main())
