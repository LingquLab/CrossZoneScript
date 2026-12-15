import base64
from pathlib import Path
import shlex
from auth import run_jump

here = Path(__file__).resolve().parent
supervisor = (here / "node_supervisor.py").read_bytes()
helper = (here / "host_helper.py").read_text()
helper = helper.replace("__SUPERVISOR64__", base64.b64encode(supervisor).decode())
controller = (here / "controller.py").read_text()
controller = controller.replace("__HELPER64__", base64.b64encode(helper.encode()).decode())
compile(helper, "host_helper", "exec")
compile(controller, "controller", "exec")
wrapper = "import base64;exec(base64.b64decode(" + repr(
    base64.b64encode(controller.encode()).decode()) + "))"
print(run_jump("python3 -c " + shlex.quote(wrapper), timeout=1530))
