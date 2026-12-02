"""Run the prepared eight-card test on .188 and return only its verified summary."""
import json,subprocess
from pathlib import Path
root='/root/ubx-firsttwo-8313b9fb95d0'
revision='8313b9fb95d01d0e8dcf3e957581083fad290e55'
script='set -e\n. /usr/local/Ascend/ascend-toolkit/latest/set_env.sh >/dev/null 2>&1\nexport LD_LIBRARY_PATH='+root+'/install/lib:'+root+'/install/lib64:${LD_LIBRARY_PATH:-}\npython3 '+root+'/remote_run.py '+root+' '+revision+' >'+root+'/run.stdout.log 2>'+root+'/run.stderr.log\npython3 -c \'import pathlib; print(pathlib.Path("'+root+'/verified-firsttwo-results.json").read_text())\'\n'
p=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=10','root@90.90.93.188','bash -s'],input=script.encode(),capture_output=True,timeout=780)
Path('firsttwo188-run.stdout.log').write_bytes(p.stdout)
Path('firsttwo188-run.stderr.log').write_bytes(p.stderr)
print(json.dumps({'exit':p.returncode,'result':json.loads(p.stdout.decode()) if p.returncode==0 else None,'error':p.stderr.decode(errors='replace')[-1200:]},separators=(',',':')))
raise SystemExit(p.returncode)
