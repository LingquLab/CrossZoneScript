"""在绿区 Server 间校验分发既有环境包；临时服务随本任务结束关闭，默认先验证 180。"""
import argparse
import concurrent.futures
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import time

from ep64_preflight import HOSTS
from ep64_install_offline import REMOTE


SERVER = r'''
import http.server,json,os,signal,sys,threading
from pathlib import Path
archive=Path(ARCHIVE)
manifest=json.loads(archive.with_suffix('.json').read_text())
assert manifest['sha256']==DIGEST and archive.stat().st_size==SIZE
class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.client_address[0] not in ALLOWED or self.path!=RESOURCE:
            self.send_error(403)
            return
        self.send_response(200)
        self.send_header('Content-Type','application/octet-stream')
        self.send_header('Content-Length',str(SIZE))
        self.end_headers()
        try:
            with archive.open('rb') as source:
                while True:
                    chunk=source.read(1024*1024)
                    if not chunk: break
                    self.wfile.write(chunk)
        except (BrokenPipeError,ConnectionResetError): pass
    def log_message(self,*args): pass
server=http.server.ThreadingHTTPServer(('141.62.19.18',PORT),Handler)
signal.alarm(LIFETIME)
worker=threading.Thread(target=server.serve_forever,daemon=True)
worker.start()
print(json.dumps(dict(ready=True,pid=os.getpid(),port=PORT)),flush=True)
try: sys.stdin.buffer.read(1)
finally:
    server.shutdown()
    server.server_close()
print(json.dumps(dict(server_closed=True)),flush=True)
'''


CLIENT = r'''
import hashlib,json,signal,urllib.request
from pathlib import Path
signal.alarm(900)
target=Path('/home/c00996840/ai/ArcVexa/.arcvexa/packages/ep64-offline/arc-vexa-py312-aarch64-verified.tar.gz')
target.parent.mkdir(parents=True,exist_ok=True)
if not target.exists():
    incoming=target.with_suffix('.incoming-http')
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    digest=hashlib.sha256()
    size=0
    with opener.open('http://141.62.19.18:24861/arc-vexa.tar.gz',timeout=30) as response,incoming.open('xb') as output:
        assert response.status==200 and int(response.headers['Content-Length'])==SIZE
        while True:
            chunk=response.read(1024*1024)
            if not chunk: break
            output.write(chunk)
            digest.update(chunk)
            size+=len(chunk)
    assert size==SIZE and digest.hexdigest()==EXPECTED_HASH, 'server_download_integrity_failed'
    incoming.rename(target)
signal.alarm(360)
'''


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,help='Bridge 参数 JSON；仅支持 hosts，默认仅 180')
    parser.add_argument('--hosts',nargs='+',choices=HOSTS,default=[HOSTS[0]],help='目标列表，默认先检查 180')
    args=parser.parse_args()
    if args.args_file:
        config=json.loads(args.args_file.read_text(encoding='utf-8'))
        assert isinstance(config,dict) and not set(config)-{'hosts'}
        args.hosts=config.get('hosts',args.hosts)
    assert isinstance(args.hosts,list) and args.hosts and len(set(args.hosts))==len(args.hosts) and set(args.hosts)<=set(HOSTS)
    base=Path.cwd()
    context=json.loads((base/'arcvexa-green-deploy-context.json').read_text(encoding='utf-8'))
    package=json.loads((base/'ep64-offline-environment.json').read_text(encoding='utf-8'))
    assert package['pc_copy_verified'] and package['source_host']=='141.62.19.18'
    key=next(p for p in (Path(context['private_key_path']).parent/'npass_id_rsa',base/'npass_id_rsa',
                        Path.home()/'.ssh/npass_id_rsa',Path.home()/'npass_id_rsa') if p.is_file())
    ssh=context['ssh']
    options=['-o','IdentitiesOnly=yes','-o','BatchMode=yes','-o','ConnectTimeout=15','-o','StrictHostKeyChecking=accept-new']
    env=dict(os.environ)
    env['PATH']=str(Path(ssh).parent)+os.pathsep+env.get('PATH','')
    server_code='DIGEST='+repr(package['sha256'])+'\nSIZE='+repr(package['size'])+'\nALLOWED='+repr(args.hosts)+'\n'
    server_code+='ARCHIVE='+repr(package['archive'])+'\nRESOURCE="/arc-vexa.tar.gz"\nPORT=24861\nLIFETIME=1100\n'+SERVER
    results=[]
    closed=False
    source_log_path=base/'ep64-http-source.log'
    with source_log_path.open('wb') as source_log:
        server=subprocess.Popen([ssh,'-T','-i',context['private_key_path'],*options,'root@141.62.19.18',
            '/usr/bin/python3.11 -u -B -c '+shlex.quote(server_code)],env=env,stdin=subprocess.PIPE,
            stdout=source_log,stderr=source_log)
        try:
            ready=False
            deadline=time.monotonic()+30
            while time.monotonic()<deadline:
                source_log.flush()
                text=source_log_path.read_text(encoding='utf-8',errors='replace')
                if '"ready": true' in text:
                    ready=True
                    break
                if server.poll() is not None: break
                time.sleep(.2)
            assert ready, 'source_http_server_not_ready_read_saved_log'
            code=('EXPECTED_HASH='+repr(package['sha256'])+'\nSIZE='+repr(package['size'])+'\n'+CLIENT+'\n'+REMOTE).encode()
            def install(host):
                log_path=base/('ep64-http-install-'+host+'.log')
                with log_path.open('wb') as log:
                    try:
                        p=subprocess.run([ssh,'-T','-i',str(key),*options,'root@'+host,'python3 -B -'],
                            env=env,input=code,stdout=subprocess.PIPE,stderr=log,timeout=960)
                        log.write(p.stdout)
                        if p.returncode and not p.stdout:
                            log.flush()
                            lines=log_path.read_text(encoding='utf-8',errors='replace').splitlines()
                            safe=[line for line in lines[-16:] if not re.search(r'password|secret|authorization|PRIVATE KEY',line,re.I)]
                            return dict(host=host,status='failed',failed_stage='server_download',error_excerpt='\n'.join(safe)[-1400:])
                        return dict(host=host,ssh_exit_code=p.returncode,transport='green_server_http',**json.loads(p.stdout))
                    except (subprocess.TimeoutExpired,ValueError) as error:
                        return dict(host=host,status='failed',failed_stage='server_download',error_type=type(error).__name__)
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                results=list(pool.map(install,args.hosts))
        finally:
            server.stdin.close()
            try:
                server.wait(timeout=30)
                source_log.flush()
                closed=server.returncode==0 and '"server_closed": true' in source_log_path.read_text(encoding='utf-8',errors='replace')
            except subprocess.TimeoutExpired:
                server.terminate()
                server.wait(timeout=15)
    passed=len(results)==len(args.hosts) and all(r['status']=='passed' and r.get('ssh_exit_code')==0 for r in results) and closed
    report=dict(phase='ep64_server_transfer',hosts=results,temporary_server_closed=closed,npu_tests_run=False)
    (base/'ep64-http-install-results.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report),file=sys.stdout if passed else sys.stderr)
    return 0 if passed else 1


if __name__=='__main__': raise SystemExit(main())
