"""只读检查本会话统计指针对照的完整脚本适配，不连接服务器或启动NPU。"""
import argparse
import hashlib
import json
from pathlib import Path

import run_full_statistics_diagnostic as driver
from full_statistics_diagnostic import inject_worker


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,required=True,help='Bridge显式参数JSON；purpose必须为statistics-assets-preflight')
    args=parser.parse_args()
    assert json.loads(args.args_file.read_text(encoding='utf-8'))['purpose']=='statistics-assets-preflight'
    source=(Path.cwd()/'runs/pr3-pod2-sized-dispatch-regression-20261213/1/execution/script.py').read_text(encoding='utf-8')
    assert hashlib.sha256(source.encode()).hexdigest()==driver.TEMPLATE_SHA
    marker="requested=dict(backend='tilexr',transport='mte',trial='R1'"
    assert source.count(marker)==1
    setup=dict(__name__='statistics_assets_setup',__file__=str(args.args_file.parent/'setup.py'))
    exec(compile(source[:source.index(marker)],'verified-statistics-setup','exec'),setup)
    module=Path(__file__).with_name('full_statistics_diagnostic.py').read_text(encoding='utf-8')
    assert hashlib.sha256(module.encode()).hexdigest()==driver.MODULE_SHA
    worker=inject_worker(setup['PAYLOAD']['worker'],module)
    assert hashlib.sha256(worker.encode()).hexdigest()==driver.WORKER_SHA
    host=driver.adapt_host(setup['PAYLOAD']['host'])
    compile(host,'statistics-adapted-host','exec');compile(setup['controller'],'statistics-controller','exec')
    assert setup['sdk']['sdk_commit']==driver.SDK_COMMIT and setup['sdk']['sdk_library_sha256']==driver.SDK_LIBRARY_SHA
    report=dict(status='PASS',purpose='statistics-assets-preflight',session_template_verified=True,
        generated_worker_sha256=driver.WORKER_SHA,module_sha256=driver.MODULE_SHA,
        host_adaptation='PASS',controller_syntax='PASS',sdk_metadata_verified=True,
        npu_workloads_started=False,host_commands_run=False)
    (args.args_file.parent/'statistics-assets-preflight.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(report),flush=True)


if __name__=='__main__':main()
