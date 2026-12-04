#!/usr/bin/env python3
# Copyright (c) 2026 TileXR Project.
"""并行准备固定版本构建和既有认证重试，不查询设备占用，不启动带宽用例。"""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import logging
from pathlib import Path
import shlex
import subprocess
import sys

from pod_common import connect
from auth_retry import run as retry_auth

REVISION = '6e11dd554e18b42da60a7a94c57da415d38a03e1'
ROOT = Path.cwd() / 'urma-bench' / 'first48-6e11dd55'
REMOTE = '/tmp/tilexr-urma48-5054a912-6e11dd55'


def build():
    stage = 'claim'
    try:
        ROOT.mkdir(parents=True, exist_ok=True)
        with (ROOT/'prepare-attempt.json').open('x') as f:
            json.dump({'revision':REVISION}, f)
        source = ROOT / 'source-git'
        def git(args, cwd=None, seconds=240):
            with (ROOT/'git.log').open('ab') as log:
                p = subprocess.run(['git','-c','core.longpaths=true',*args],cwd=cwd,
                    stdout=subprocess.PIPE,stderr=log,timeout=seconds)
                log.write(p.stdout)
            if p.returncode:
                raise RuntimeError('GIT_FAILED')
            return p.stdout.decode().strip()
        stage = 'source_fetch'
        git(['clone','--no-checkout','--depth','1','--branch','codex/urma-hidden5120-scale160',
             'https://github.com/LingquLab/TileXR.git',str(source)])
        assert git(['remote','get-url','origin'],source)=='https://github.com/LingquLab/TileXR.git'
        git(['fetch','--depth','1','origin',REVISION],source)
        git(['checkout','--detach',REVISION],source)
        assert git(['rev-parse','HEAD'],source)==REVISION
        stage = 'submodules'
        git(['submodule','update','--init','--depth','1','3rdparty/spdlog','3rdparty/picojson'],source)
        manifest = {'revision':REVISION,'archives':[]}
        items = [('source',source,REVISION,'source'),
                 ('spdlog',source/'3rdparty/spdlog','d5275e3343c4dca4feb9fa772199181509f2a657','source/3rdparty/spdlog'),
                 ('picojson',source/'3rdparty/picojson','25fc213cca61ea22b3c2e4db8def9927562ba5f7','source/3rdparty/picojson')]
        for name, repo, revision, destination in items:
            assert git(['rev-parse','HEAD'],repo)==revision
            archive = ROOT/(name+'.tar')
            git(['archive','--format=tar','--output='+str(archive),revision],repo)
            manifest['archives'].append({'file':archive.name,'destination':destination,
                'sha256':hashlib.sha256(archive.read_bytes()).hexdigest()})
        (ROOT/'source-manifest.json').write_text(json.dumps(manifest),encoding='utf-8')
        stage = 'node1_deploy'
        with connect(1) as client:
            with client.open_sftp() as sftp:
                sftp.get_channel().settimeout(90)
                # 新目录必须不存在，防止覆盖或重复执行旧构建。
                sftp.mkdir(REMOTE,mode=0o700)
                for item in manifest['archives']:
                    sftp.put(str(ROOT/item['file']),REMOTE+'/'+item['file'])
                sftp.put(str(ROOT/'source-manifest.json'),REMOTE+'/source-manifest.json')
                sftp.put(str(Path(__file__).with_name('remote_build.py')),REMOTE+'/remote_build.py')
            stage = 'node1_build'
            command = shlex.join(['timeout','-k','10','1450','python3',REMOTE+'/remote_build.py',REMOTE])
            stdin, stdout, stderr = client.exec_command(command,timeout=1470)
            stdin.close()
            raw, errors = stdout.read(64000), stderr.read(16000)
            rc = stdout.channel.recv_exit_status()
            (ROOT/'build.stdout.json').write_bytes(raw)
            (ROOT/'build.stderr.log').write_bytes(errors)
            if errors:
                return {'status':'FAIL','stage':stage,'exit_code':rc,'stderr_bytes':len(errors)}
            report = json.loads(raw)
            assert report['revision']==REVISION
            if rc or report['status']!='PASS':
                return {'status':'FAIL','stage':report.get('stage',stage),
                        'exit_code':rc,'error_type':report.get('error_type')}
            return report
    except Exception as exc:
        return {'status':'FAIL','stage':stage,'error_type':type(exc).__name__}


def main():
    logging.disable(logging.CRITICAL)
    (Path.cwd()/'urma-bench').mkdir(exist_ok=True)
    prior = Path.cwd().parent/'9892bfb4-9139-485f-b1c8-82657febd9e8'
    sys.path.insert(0,str(prior/'urma-bench'/'ssh-deps'))
    with ThreadPoolExecutor(max_workers=2) as pool:
        build_future, auth_future = pool.submit(build), pool.submit(retry_auth)
        try:
            auth = auth_future.result()
        except Exception as exc:
            auth = [{'authenticated':False,'error_type':type(exc).__name__}]
        compiled = build_future.result()
    report = {'revision':REVISION,'build':compiled,'auth_retry':auth,
              'occupancy_check':'SKIPPED_BY_USER','benchmark_started':False}
    (Path.cwd()/'urma-bench'/'first48-prepare.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report),flush=True)
    return 0 if compiled.get('status')=='PASS' and all(r['authenticated'] for r in auth) else 2


if __name__=='__main__':
    raise SystemExit(main())
