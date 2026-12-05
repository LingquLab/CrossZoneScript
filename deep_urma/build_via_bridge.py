#!/usr/bin/env python3
# Copyright (c) 2026 TileXR Project.
"""通过绿区 SSH 在 Pod 0 的既有容器内构建，不替换系统包或启动性能测试。"""
import json
import logging
from pathlib import Path
import shlex
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'urma48'))
from deploy_run import connect_recovery

REVISION='b48bd93153c50b59df1165e3e60ca31a71900f2e'
NAME='codex-5054a912-deep-b48bd93'
HOST='/var/tmp/deepep-test-20261203/'+NAME
CONTAINER='/deepep-test/'+NAME


def main():
    logging.disable(logging.CRITICAL)
    sys.path.insert(0,str(Path.cwd().parent/'9892bfb4-9139-485f-b1c8-82657febd9e8'/'urma-bench'/'ssh-deps'))
    root=Path.cwd()/'deep-urma-functional'/REVISION
    root.mkdir(parents=True,exist_ok=True)
    report={'revision':REVISION,'status':'FAIL','operator_started':False}
    stage='claim'
    try:
        with (root/'container-build-attempt.json').open('x') as f:json.dump({'revision':REVISION,'node':0},f)
        stage='connect'
        with connect_recovery(0,[]) as client:
            stage='upload_wrapper'
            with client.open_sftp() as sftp:
                sftp.get_channel().settimeout(60)
                sftp.mkdir(HOST,mode=0o700)
                sftp.put(str(Path(__file__).with_name('build_container.py')),HOST+'/build_container.py')
            stage='container_build'
            shell='set -e; source /usr/local/Ascend/cann-9.3.0.P257/set_env.sh; exec '+shlex.join(['python3',CONTAINER+'/build_container.py',CONTAINER])
            command=shlex.join(['timeout','-k','15','2650','docker','exec','-w',CONTAINER,'deepep_test','bash','-lc',shell])
            stdin,out,err=client.exec_command(command,timeout=2680)
            stdin.close()
            raw,errors=out.read(64000),err.read(16000)
            rc=out.channel.recv_exit_status()
            (root/'container-build.stdout.json').write_bytes(raw)
            (root/'container-build.stderr.log').write_bytes(errors)
            report.update(exit_code=rc,stderr_bytes=len(errors))
            if raw:
                lines=[line for line in raw.decode('utf-8',errors='replace').splitlines() if line.startswith('{')]
                if lines:report['build']=json.loads(lines[-1])
            if rc==0 and not errors and report.get('build',{}).get('status')=='PASS':report['status']='PASS'
    except Exception as exc:report.update(stage=stage,error_type=type(exc).__name__)
    (root/'container-build-result.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report),flush=True)
    return 0 if report['status']=='PASS' else 2


if __name__=='__main__':raise SystemExit(main())
