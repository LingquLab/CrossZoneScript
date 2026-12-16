"""覆盖绿区现有 JSON，并用独立的 Edge 实例核对实际导入和核排序。"""
import json
from pathlib import Path
import shutil
import subprocess as sp
import tempfile
import time
import urllib.request
import urllib.parse

import rank_bins


def check_edge(expected_cases=16,case_pattern=None,last_rank=31):
    assert last_rank in (15,31)
    edge=next(p for p in (Path('C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'),
        Path('C:/Program Files/Microsoft/Edge/Application/msedge.exe')) if p.is_file())
    profile=Path(tempfile.mkdtemp(prefix='edge-core-check-',dir=rank_bins.ROOT))
    log_path=rank_bins.ROOT/'edge-core-check-browser.log'
    with log_path.open('w',encoding='utf-8') as log:
        process=sp.Popen([str(edge),'--headless=new','--no-first-run','--disable-background-networking',
            '--remote-debugging-address=127.0.0.1','--remote-debugging-port=0','--user-data-dir='+str(profile),'about:blank'],
            stdin=sp.DEVNULL,stdout=log,stderr=sp.STDOUT)
        try:
            opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
            deadline=time.monotonic()+40
            target=None
            while time.monotonic()<deadline:
                active=profile/'DevToolsActivePort'
                if active.is_file():
                    port=int(active.read_text().splitlines()[0])
                    try:
                        with opener.open('http://127.0.0.1:'+str(port)+'/json/list',timeout=3) as response:
                            pages=json.load(response)
                        (rank_bins.ROOT/'edge-core-check-startup.json').write_text(json.dumps(
                            [dict(type=row.get('type'),url=urllib.parse.urlsplit(row.get('url',''))._replace(query='',fragment='').geturl()) for row in pages]),encoding='utf-8')
                        target=next((row for row in pages if row.get('type')=='page'),None)
                        if target:break
                    except (OSError,ValueError):pass
                time.sleep(.5)
            assert target, 'EDGE_PAGE_TARGET_UNAVAILABLE'
            websocket=urllib.parse.urlsplit(target['webSocketDebuggerUrl'])
            assert websocket.scheme=='ws' and websocket.hostname in ('127.0.0.1','localhost') and websocket.port==port
            command=['powershell.exe','-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-File',
                str(Path(__file__).with_name('edge_core_check.ps1')),'-WebSocketUri',target['webSocketDebuggerUrl'],
                '-TraceRoot',str(rank_bins.OUTPUT),'-ExpectedCases',str(expected_cases),'-LastRank',str(last_rank)]
            if case_pattern is not None:command+=['-CasePattern',case_pattern]
            result=sp.run(command,capture_output=True,text=True,timeout=360)
            (rank_bins.ROOT/'edge-core-check.log').write_text(result.stdout+'\n'+result.stderr,encoding='utf-8')
            assert result.returncode==0, 'EDGE_IMPORT_CHECK_FAILED_SEE_GREEN_LOG'
            rows=[json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
            assert len(rows)==1 and rows[0]['stage']=='EDGE_IMPORT_VERIFIED'
            print(json.dumps(rows[0]),flush=True)
        finally:
            if process.poll() is None:
                try:process.wait(timeout=10)
                except sp.TimeoutExpired:
                    sp.run(['taskkill','/PID',str(process.pid),'/T','/F'],capture_output=True,timeout=15)
                    process.wait(timeout=10)
    try:shutil.rmtree(profile)
    except OSError:pass


def main():
    assert rank_bins.main()==0
    check_edge()
    return 0


if __name__=='__main__':
    raise SystemExit(main())
