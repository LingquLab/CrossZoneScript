import json,subprocess,sys,time
from pathlib import Path
from datetime import datetime
from shared_jetty48_abcabc_wqe16_run import SSH,STAGE
common=Path(__file__).with_name('jetty_completion_concurrency_server.py').read_text().replace("if __name__=='__main__': main()","")
specific=Path(__file__).with_name('rank_launch_skew_server.py').read_text()
src=(common+'\n'+specific).encode()
compile(src,'rank-skew','exec')
# 前次 SSH 在建立连接前超时；只读脚本允许两次连接重试，不启动实机测试。
for attempt in range(2):
    p=subprocess.run(SSH+['root@90.90.93.79','python3 -B -'],input=src,capture_output=True,timeout=85)
    if p.returncode!=255 or attempt==1: break
    time.sleep(5)
log=STAGE/('rank-launch-skew-'+datetime.now().strftime('%Y%m%dT%H%M%S')+'.log')
log.write_bytes(p.stdout+p.stderr)
if p.returncode:
    sys.stderr.write(p.stderr[-1800:].decode(errors='replace'));raise SystemExit(p.returncode)
v=json.loads(p.stdout)
assert v['read_only'] and len(v['cases'])==4 and len(p.stdout)<16000
print(p.stdout.decode(),end='')
