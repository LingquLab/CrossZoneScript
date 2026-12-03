"""核对内网分发的 wheel，在 arc-vexa 内离线补装；不启动 NPU。"""
import datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import subprocess


COMMIT='7c19daf1cc1719ca898e1dc11a54f6450142b35c'


def main():
    root=Path('/home/c00996840/ai/ArcVexa')
    assert os.geteuid()==0 and (root/'REVISION').read_text().strip()==COMMIT
    shared=json.loads((root/'.arcvexa/conda.json').read_text())
    prefix=Path(shared['prefix'])
    assert shared['name']=='arc-vexa' and prefix==Path('/root/miniconda3/envs/arc-vexa')
    python=prefix/'bin/python'
    wheelhouse=root/'.arcvexa/wheelhouse/py312-aarch64'
    assert wheelhouse.resolve().is_relative_to(root.resolve())
    manifest=json.loads((wheelhouse/'manifest.json').read_text())
    result=dict(commit=COMMIT,python=str(python),offline=True,npu_tests_run=False,installation_passed=False)
    stamp=datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    log_path=root/('run/scripts/green-offline-dependencies_'+stamp+'.log')
    stage='verify_wheels'
    try:
        with (root/'.arcvexa/shared-dependencies.lock').open('a') as lock,log_path.open('wb') as log:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            for process in Path('/proc').iterdir():
                if not process.name.isdigit() or process.name==str(os.getpid()):
                    continue
                try:
                    args=process.joinpath('cmdline').read_bytes().split(b'\0')
                except OSError:
                    continue
                assert not any(str(prefix).encode() in arg for arg in args),'shared_environment_in_use'
            requirements=[]
            names=set()
            for item in manifest['wheels']:
                filename=item['filename']
                assert filename==Path(filename).name and filename.endswith('.whl')
                assert re.fullmatch(r'[A-Za-z0-9_.-]+',item['package']) and re.fullmatch(r'[A-Za-z0-9_.+!-]+',item['version'])
                assert re.fullmatch(r'[0-9a-f]{64}',item['sha256'])
                assert item['package'] not in names
                names.add(item['package'])
                path=wheelhouse/filename
                assert not path.is_symlink() and path.stat().st_size==item['size'],'wheel_size_mismatch'
                with path.open('rb') as stream:
                    assert hashlib.file_digest(stream,'sha256').hexdigest()==item['sha256'],'wheel_digest_mismatch'
                requirements.append(item['package']+'=='+item['version']+' --hash=sha256:'+item['sha256'])
            assert len(names)==11 and {'torch-npu','numpy'}<=names,'unexpected_offline_wheel_set'
            requirements_path=wheelhouse/'requirements-verified.txt'
            requirements_path.write_text('\n'.join(requirements)+'\n',encoding='utf-8')
            env=dict(os.environ,PIP_CONFIG_FILE='/dev/null',PIP_EXTRA_INDEX_URL='',
                     LD_LIBRARY_PATH=str(prefix/'lib')+':'+os.environ.get('LD_LIBRARY_PATH',''))
            for key in ('PYTHONPATH','PYTHONHOME','PIP_NO_INDEX','PIP_FIND_LINKS'):
                env.pop(key,None)
            def run(args,timeout=120):
                process=subprocess.Popen(list(map(str,args)),cwd=root,env=env,stdout=log,stderr=log,start_new_session=True)
                try:
                    code=process.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid,signal.SIGTERM)
                    try:
                        process.wait(timeout=15)
                    except subprocess.TimeoutExpired:
                        os.killpg(process.pid,signal.SIGKILL)
                        process.wait(timeout=10)
                    raise
                if code:
                    raise subprocess.CalledProcessError(code,'offline-dependencies-'+stage)
            stage='offline_install'
            run([python,'-m','pip','--disable-pip-version-check','install','--no-index','--find-links',wheelhouse,
                 '--require-hashes','-r',requirements_path],timeout=300)
            stage='pip_check'
            run([python,'-m','pip','--disable-pip-version-check','check'],timeout=60)
            stage='verify_versions'
            probe="import importlib.metadata as m; from packaging.specifiers import SpecifierSet; assert m.version('torch') in SpecifierSet('==2.13.0'); assert m.version('torch-npu') in SpecifierSet('==2.13.0rc1'); assert m.version('numpy') in SpecifierSet('==1.26.4')"
            run([python,'-c',probe],timeout=30)
            result.update(status='passed',installation_passed=True,verified_wheels=len(names),pip_check_passed=True)
    except Exception as exc:
        result.update(status='failed',failed_stage=stage,error_type=type(exc).__name__)
        if isinstance(exc,AssertionError):
            result['reason']=str(exc)
        if log_path.is_file():
            errors=[line for line in log_path.read_text(errors='replace').splitlines()
                    if re.search(r'^ERROR:|ImportError:|ModuleNotFoundError:|AssertionError:',line)]
            result['diagnostics']=[re.sub(r'https?://\S+','<download-url>',line)[:250] for line in errors[-3:]
                                  if not re.search(r'password|token|secret|Authorization|PRIVATE KEY',line,re.I)]
    result['log']=str(log_path)
    (root/'run/scripts/green-offline-dependencies-result.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result))
    return 0 if result['status']=='passed' else 1


if __name__=='__main__':
    raise SystemExit(main())
