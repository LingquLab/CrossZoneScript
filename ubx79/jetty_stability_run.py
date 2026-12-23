import json,subprocess,sys
from pathlib import Path
from datetime import datetime
from shared_jetty48_abcabc_wqe16_run import SSH,STAGE
common=Path(__file__).with_name('jetty_completion_concurrency_server.py').read_text()
common=common.replace("if __name__=='__main__': main()","")
specific=Path(__file__).with_name('jetty_stability_server.py').read_text()
src=(common+'\n'+specific).encode()
compile(src,'stability','exec')
p=subprocess.run(SSH+['root@90.90.93.79','python3 -B -'],input=src,capture_output=True,timeout=100)
log=STAGE/('jetty-stability-'+datetime.now().strftime('%Y%m%dT%H%M%S')+'.log')
log.write_bytes(p.stdout+p.stderr)
if p.returncode:
    sys.stderr.write(p.stderr[-2000:].decode(errors='replace'))
    raise SystemExit(p.returncode)
result=json.loads(p.stdout)
assert result['read_only'] and len(result['cases'])==4 and len(p.stdout)<27000
print(p.stdout.decode(),end='')
