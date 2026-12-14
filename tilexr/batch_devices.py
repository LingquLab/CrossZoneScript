"""Keep the selected NPUs visible as occupied between independent msprof launches."""
from contextlib import ExitStack, contextmanager
import ctypes
from pathlib import Path
import select
import shlex
import subprocess
import sys
import time


def hold():
    acl = ctypes.CDLL("libascendcl.so")
    def check(rc, operation):
        if rc:
            raise RuntimeError(f"{operation} returned {rc}")
    check(acl.aclInit(None), "aclInit")
    with ExitStack() as cleanup:
        cleanup.callback(acl.aclFinalize)
        for device in range(8):
            context = ctypes.c_void_p()
            check(acl.aclrtCreateContext(ctypes.byref(context), device), "aclrtCreateContext")
            cleanup.callback(acl.aclrtDestroyContext, context)
        print("READY", flush=True)
        sys.stdin.buffer.read(1)


@contextmanager
def reserve(nodes, distributed, directory):
    agents = []
    script = str(Path(__file__).resolve())
    local = [sys.executable, "-B", script, "--hold"]
    shell = 'source /usr/local/Ascend/cann-9.2.0/set_env.sh >/dev/null 2>&1 || test -n "$ASCEND_HOME_PATH"; exec python3 -B "$1" --hold'
    remote = shlex.join(["bash","-ec",shell,"tilexr",script])
    with (directory / "device-reservation.log").open("ab") as log:
        try:
            for index, node in enumerate(nodes if distributed else nodes[:1]):
                cmd = local if index == 0 else ["ssh","-T","-oBatchMode=yes","-oStrictHostKeyChecking=yes",
                    "-oConnectTimeout=8","-oServerAliveInterval=20","-oServerAliveCountMax=3","root@"+node,remote]
                agents.append(subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log))
            deadline = time.monotonic() + 120
            for child in agents:
                readable, _, _ = select.select([child.stdout], [], [], max(0, deadline-time.monotonic()))
                if not readable or child.stdout.readline().strip() != b"READY":
                    raise RuntimeError(f"NPU batch reservation failed; evidence {log.name}")
            yield agents
        finally:
            # Closing the per-host pipe also releases contexts if the scheduler exits.
            for child in agents:
                child.stdin.close()
            for child in agents:
                try:
                    child.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
                child.stdout.close()


if __name__ == "__main__" and sys.argv[1:] == ["--hold"]:
    hold()
