"""Execute exactly one resource-selected EP16/EP32 batch after successful CPU checks."""
import base64
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ep16_smoke"))
from auth import run_jump
folder = Path(__file__).resolve().parent
supervisor = (folder / "supervisor.py").read_text()
helper = (folder / "host_helper.py").read_text()
controller = (folder / "controller.py").read_text()
for name, code in [("supervisor", supervisor), ("helper", helper), ("controller", controller)]:
    compile(code, name, "exec")
controller = controller.replace("__HELPER64__", base64.b64encode(helper.encode()).decode()).replace(
    "__SUPERVISOR64__", base64.b64encode(supervisor.encode()).decode())
controller = controller.replace("__ATTEMPT__", "1").replace("__ALLOW16__", "True")
result = json.loads(run_jump("python3 -", input_data=controller.encode(), timeout=1700))
destination = Path("D:/project/moegaMoePod/benchMark测试/ep-adaptive-pod2-20261216")
(destination / "run-v1.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
print(json.dumps(result))
sys.exit(0 if result.get("status") == "PASS" or result.get("phase") == "WAITING_IDLE_WINDOW_ENDED" else 1)
