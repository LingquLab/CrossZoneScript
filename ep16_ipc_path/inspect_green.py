"""Inspect both target containers with bounded output and no NPU workload."""
import base64
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ep16_smoke"))
from auth import run_jump

encoded = base64.b64encode(Path(__file__).with_name("inspect_node.py").read_bytes()).decode()
remote = '''import concurrent.futures,json,shlex,subprocess
encoded = SOURCE
def inspect(index):
    code="import base64;exec(base64.b64decode("+repr(encoded)+"))"
    inner='source /usr/local/Ascend/ascend-toolkit/latest/set_env.sh && /usr/local/python3.12.13/bin/python3 -c '+shlex.quote(code)
    command='docker exec -e EP16_NODE='+str(index)+' deepep_test bash -c '+shlex.quote(inner)
    result=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.'+str(57+index),command],capture_output=True,text=True,timeout=55)
    assert result.returncode==0,'SDK inspect failed on node '+str(index)
    return json.loads(result.stdout)
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    print(json.dumps(list(pool.map(inspect,[0,1]))))
'''.replace("SOURCE", repr(encoded))
rows = json.loads(run_jump("python3 -", input_data=remote.encode(), timeout=90))
output = Path("D:/project/moegaMoePod/benchMark测试/ep16-20261215-measure-v1/ipc-api-inspect.json")
output.write_text(json.dumps(rows, indent=2), encoding="utf-8")
assert rows[0]["header_sha256"] == rows[1]["header_sha256"], 'target SDK headers differ'
record = rows[0]
record["matching_node1_header"] = True
record["available_symbols"] = {lib: [n for n, present in values.items() if present]
                                for lib, values in record.pop("symbols").items()}
record["evidence_saved"] = str(output)
print(json.dumps(record))
