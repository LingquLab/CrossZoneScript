import concurrent.futures,json,subprocess
from pathlib import Path
from transport import find_ssh
remote = (Path(__file__).with_name('health.py').read_text() + '''
r = {"occupancy": check_cards_idle()}
r["rootinfo_present"] = pathlib.Path("/etc/hccl_rootinfo.json").is_file()
r["toolkits"] = [str(p) for p in pathlib.Path("/usr/local/Ascend").glob("*/latest")][:12]
r["candidates"] = []
for base in ["/root", "/root/deepep-build-validation", "/home", "/data"]:
    p = pathlib.Path(base)
    if p.is_dir():
        r["candidates"] += [str(x) for x in p.iterdir() if x.is_dir() and any(t in x.name.lower() for t in ("tilexr", "ubx", "urma", "clock"))][:40]
print(json.dumps(r))
''')
def probe(host):
    try:
        prefix=find_ssh(host)
        p=subprocess.run([*prefix,'python3 -'],input=remote,text=True,capture_output=True,timeout=100)
        if p.returncode: return {'host':host,'state':'probe_failed','exit_code':p.returncode}
        return {'host':host,**json.loads(p.stdout)}
    except Exception as e:
        return {'host':host,'state':'indeterminate','error_type':type(e).__name__}
with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
    results=list(pool.map(probe,['90.90.93.81','90.90.93.79','90.90.93.188']))
print(json.dumps(results))
assert any(x.get('occupancy',{}).get('idle16') for x in results), 'No verified idle host'
