"""Read occupancy and existing benchmark prerequisites; do not launch workloads."""
import concurrent.futures,json,subprocess
from pathlib import Path
from transport import find_ssh
remote=Path(__file__).with_name('health.py').read_text()+'''
root=pathlib.Path('/root/ubx-sixpeer-e5c3f2fc')
print(json.dumps({'occupancy':check_cards_idle(),'prerequisites':{name:(root/name).exists() for name in ['runtime-install','urma-install','clock-install','clock-source','rootinfo-compatible.json','build-ffd3a83','final-audit.json']}}))
'''
def probe(host):
    p=subprocess.run([*find_ssh(host),'python3 -'],input=remote,text=True,capture_output=True,timeout=100)
    assert p.returncode==0,'Read-only host probe failed: '+host
    return {'host':host,**json.loads(p.stdout)}
with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
    results=list(pool.map(probe,['90.90.93.79','90.90.93.188','90.90.93.81']))
print(json.dumps({'hosts':results,'workloads_started':False}))
