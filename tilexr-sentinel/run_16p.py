"""Run UniTest across two green nodes using native Windows SSH pipes."""
from concurrent.futures import ThreadPoolExecutor
import ipaddress
import json
from pathlib import Path
import re
import statistics
import shlex
import subprocess
import sys
import time
from types import SimpleNamespace
import uuid

from stage import HOST, OPTIONS, REVISION, ROOT, WORKTREE, ssh

PORTS = (30138, 31414)
SHELL_PROBE = r'''
python3 - <<'EOF'
from concurrent.futures import ThreadPoolExecutor
import json
import subprocess
def idle(device):
    try:
        result = subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],
                                capture_output=True, text=True, timeout=4)
        if result.returncode != 0:
            return 'unknown'
        if 'No process in device' in result.stdout:
            return 'idle'
        if 'Process id:' in result.stdout or 'Process name:' in result.stdout:
            return 'busy'
        return 'unknown'
    except (OSError, subprocess.SubprocessError):
        return 'unknown'
with ThreadPoolExecutor(max_workers=4) as pool:
    states = list(pool.map(idle, range(8)))
counts = {state: states.count(state) for state in ('idle', 'busy', 'unknown')}
data = subprocess.check_output(['ip','-j','-4','addr','show','scope','global'], timeout=3)
addresses = [address['local'] + '/' + str(address['prefixlen'])
             for interface in json.loads(data) if 'UP' in interface.get('flags', [])
             for address in interface.get('addr_info', [])]
print(json.dumps(dict(counts, addresses=addresses)))
EOF
'''
LISTENER = """import socket,sys
with socket.socket() as listener:
    listener.bind((sys.argv[1],0))
    listener.listen(1)
    print(listener.getsockname()[1],flush=True)
    listener.settimeout(5)
    peer,_=listener.accept()
    peer.close()
"""
CONNECT = "import socket,sys; socket.create_connection((sys.argv[1],int(sys.argv[2])),2).close()"

def ssh_argv(port, remote):
    return ["ssh", *OPTIONS, "-T", "-p", str(port), HOST, remote]

def occupancy(port):
    try:
        return json.loads(ssh(port, SHELL_PROBE, timeout=17))
    except subprocess.CalledProcessError as exc:
        reason = f"exit_{exc.returncode}"
    except subprocess.TimeoutExpired:
        reason = "timeout"
    except OSError:
        reason = "ssh_unavailable"
    except ValueError:
        reason = "invalid_output"
    return dict(idle=0, busy=0, unknown=8, addresses=[], probe_error=reason)

def choose_address(first, second):
    left = [ipaddress.IPv4Interface(item) for item in first["addresses"]]
    right = [ipaddress.IPv4Interface(item) for item in second["addresses"]]
    for address in dict.fromkeys(str(a.ip) for a in left
                                 if any(a.ip != b.ip and a.ip in b.network and b.ip in a.network for b in right)):
        command = "timeout 7s python3 -u -c " + shlex.quote(LISTENER) + " " + address
        with subprocess.Popen(ssh_argv(PORTS[0], command), stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL) as listener:
            pool = ThreadPoolExecutor(max_workers=1)
            try:
                port = int(pool.submit(listener.stdout.readline, 24).result(timeout=9))
                if not 1024 <= port <= 65535:
                    continue
                ssh(PORTS[1], "python3 -c " + shlex.quote(CONNECT) + f" {address} {port}", timeout=10)
                return f"{address}:{port}"
            except (ValueError, OSError, TimeoutError, subprocess.SubprocessError):
                pass
            finally:
                if listener.poll() is None:
                    listener.kill()
                pool.shutdown(wait=True)
    return None

def controller_classes():
    sys.path.insert(0, str(WORKTREE / "tools/unitest"))
    from controller import cluster, protocol
    from controller.controller import RunFailure

    class WindowsGroup(cluster.ClusterGroup):
        def __init__(self, placement, case, output, report, run_options=None, library_dir=None):
            self.failure = RunFailure
            self.nodes = []
            self.closed = False
            self.report = report
            self.run_id, self.sequence = uuid.uuid4().hex, 0
            self.ranks = {str(rank) for host in placement["hosts"] for rank in host["ranks"]}
            self.pool = ThreadPoolExecutor(max_workers=len(PORTS))
            try:
                for index, host in enumerate(placement["hosts"]):
                    script = f'''
cd {ROOT} &&
source "$(cat toolkit.path)" >&2 &&
export LD_LIBRARY_PATH="$PWD/install/lib:$PWD/install/lib64:/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/driver/lib64/common:${{LD_LIBRARY_PATH:-}}" &&
export ASCEND_GLOBAL_LOG_LEVEL=3 PYTHONDONTWRITEBYTECODE=1 &&
exec timeout -s TERM -k 5s 46s install/bin/tilexr-unitest --node-agent
'''
                    log = (output / f"host-{index}.log").open("wb")
                    try:
                        process = subprocess.Popen(ssh_argv(PORTS[index], "bash -c " + shlex.quote(script)),
                                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log)
                    except OSError:
                        log.close()
                        raise
                    self.nodes.append(dict(host=host, process=process, log=log))
                started = self._rpc("start", lambda node: dict(host=node["host"], case=case,
                                    comm_id=placement["comm_id"], run_options=run_options), 20)
                boots = []
                for index, data in started.items():
                    if data.get("ranks") != self.nodes[index]["host"]["ranks"]:
                        raise RunFailure("runtime_error", "NodeAgent rank assignment mismatch")
                    boots.append(data.get("host_identity", {}).get("boot_id"))
                if any(not boot for boot in boots) or len(set(boots)) != len(PORTS):
                    raise RunFailure("runtime_error", "NodeAgent host identities are not distinct")
            except BaseException:
                self.close()
                raise

        @staticmethod
        def exchange(process, message):
            process.stdin.write(protocol.encode(message))
            process.stdin.flush()
            return protocol.decode(process.stdout.readline(protocol.MAX_MESSAGE + 1))

        def _rpc(self, action, payload, timeout):
            protocol.duration(timeout)
            if action in ("collect", "phase"):
                self.report["phases"][payload["phase"]] = {}
            self.sequence += 1
            requests = []
            for node in self.nodes:
                body = payload(node) if callable(payload) else dict(payload)
                body["timeout"] = timeout
                message = protocol.envelope(self.run_id, self.sequence, action, payload=body)
                requests.append(self.pool.submit(self.exchange, node["process"], message))
            deadline = time.monotonic() + timeout
            results = {}
            for index, future in enumerate(requests):
                try:
                    reply = future.result(timeout=max(0.001, deadline-time.monotonic()))
                except TimeoutError as error:
                    raise RunFailure("timeout", f"NodeAgent {action} timed out on host {index}") from error
                except (OSError, ValueError) as error:
                    raise RunFailure("runtime_error", f"NodeAgent {action} channel closed on host {index}") from error
                if (reply["run_id"], reply["sequence"], reply["action"]) != (self.run_id, self.sequence, action):
                    raise RunFailure("runtime_error", "NodeAgent reply does not match the request")
                if reply.get("status") != "passed":
                    raise RunFailure(reply.get("category", "runtime_error"), reply.get("error", "NodeAgent failed"))
                data = reply.get("data")
                if not isinstance(data, dict):
                    raise RunFailure("runtime_error", "NodeAgent reply is missing data")
                results[index] = data
            return results

        def close(self):
            if self.closed:
                return
            self.closed = True
            for node in self.nodes:
                try:
                    node["process"].stdin.close()
                except OSError:
                    pass
            deadline = time.monotonic() + 3
            for node in self.nodes:
                process = node["process"]
                try:
                    process.wait(timeout=max(0.001, deadline-time.monotonic()))
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=3)
                process.stdout.close()
                node["log"].close()
            self.pool.shutdown(wait=True)

    cluster.ClusterGroup = WindowsGroup
    from controller import case, config, controller
    return case, config, controller

def run_mode(mode, comm_id, base, modules):
    case_module, config, controller = modules
    devices = list(range(16))
    case = case_module.load_case(WORKTREE / "tools/unitest/cases/alltoall_mem.json", devices)
    options = (dict(mode=mode, warmup=30, iterations=300, batches=5) if mode == "perf"
               else dict(mode=mode, iterations=300, check_schedule="every_iteration"))
    settings, sources = config.resolve(SimpleNamespace(config=None, **options))
    hosts = [dict(name=f"node{index}", framework_prefix=ROOT + "/install",
                  output_root=ROOT + f"/results-node{index}", devices=list(range(8)),
                  ranks=list(range(index*8, (index+1)*8)))
             for index in range(2)]
    for index, port in enumerate(PORTS):
        ssh(port, "mkdir -p " + hosts[index]["output_root"], timeout=12)
    output = base / mode
    output.mkdir()
    report = controller.run(None, case, devices, output, 0, 17, 4, 8, settings, sources,
                            placement=dict(hosts=hosts, world_size=16, comm_id=comm_id))
    measurement = report.get("measurement", {}).get("maximum_rank_batch_average_us", {}).get("summary", {})
    print(f"mode={mode} status={report['status']} batches={len(report.get('host_batches', []))} "
          f"last_passed={report.get('last_passed_checkpoint', 0)} median_us={measurement.get('median_us', 0):.3f}")
    if report.get("error"):
        error = report["error"].lower()
        phase = next((p for p in ("release", "init", "prepare", "validate", "host_warmup", "host_batch")
                      if p in error), "unknown")
        print(f"mode={mode} error_phase={phase}")
    return report

def run_hccl(comm_id, output):
    address = comm_id.split(":", 1)[0]
    directory = ROOT + "/hccl-16p-" + uuid.uuid4().hex
    ssh(PORTS[0], f"mkdir -m 700 {directory}", timeout=12)
    source = Path(__file__).with_name("hccl_16p.cpp").read_bytes()
    ssh(PORTS[0], f"cat > {directory}/bench.cpp", stdin=source, timeout=15)
    compiler = f"""
set -e
cd {ROOT}
source "$(cat toolkit.path)" >&2
g++ -O2 -pthread -I "$ASCEND_HOME_PATH/$(uname -m)-linux/include" {directory}/bench.cpp \
    -L "$ASCEND_HOME_PATH/$(uname -m)-linux/lib64" -lhccl -lascendcl -o {directory}/bench
"""
    try:
        ssh(PORTS[0], "bash -c " + shlex.quote(compiler), timeout=25)
    except (OSError, subprocess.SubprocessError):
        print("hccl_stage=compile_failed")
        return

    def launch(index):
        script = f"""
set -e
cd {ROOT}
source "$(cat toolkit.path)" >&2
export HCCL_OP_EXPANSION_MODE=AIV HCCL_CONNECT_TIMEOUT=120 ASCEND_GLOBAL_LOG_LEVEL=3
export ASCEND_PROCESS_LOG_PATH={directory}/plog-{index}
mkdir -p "$ASCEND_PROCESS_LOG_PATH"
ulimit -c 0
if test {index} = 0; then
    export HCCL_IF_IP={address}
else
    HCCL_IF_IP=$(ip -4 route get {address} | awk '{{for(i=1;i<NF;i++) if($i=="src") {{print $(i+1); exit}}}}')
    test -n "$HCCL_IF_IP"
    export HCCL_IF_IP
fi
for device in {{0..7}}; do
    status=$(timeout 3s npu-smi info -t proc-mem -i "$device") || exit 35
    case "$status" in *"No process in device"*) ;; *) exit 35;; esac
done
exec timeout -k 3s 36s {directory}/bench {index*8} {directory}
"""
        result = subprocess.run(ssh_argv(PORTS[index], "bash -c " + shlex.quote(script)),
                                capture_output=True, timeout=58)
        (output / f"hccl-node-{index}.log").write_bytes(result.stdout + result.stderr)
        return result

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(launch, range(2)))
    ranks = {}
    for index, result in enumerate(results):
        print(f"hccl_node={index} exit={result.returncode}")
        for line in result.stdout.decode(errors="replace").splitlines():
            match = re.fullmatch(r"RANK (\d+)((?: \d+\.\d+){5})", line)
            if match:
                ranks[int(match[1])] = [float(value) for value in match[2].split()]
    if all(result.returncode == 0 for result in results) and set(ranks) == set(range(16)):
        maxima = [max(ranks[rank][batch] for rank in ranks) for batch in range(5)]
        print(f"hccl_status=passed batches=5 median_us={statistics.median(maxima):.3f} "
              f"min_us={min(maxima):.3f} max_us={max(maxima):.3f}")
    else:
        print("hccl_status=incomplete")


def main():
    base = Path.cwd() / ("sentinel-16p-" + uuid.uuid4().hex)
    base.mkdir()
    print(f"revision={REVISION} ranks=16 bytes_per_peer=2048")
    try:
        deadline = time.monotonic() + 600
        previous_errors = {}
        with ThreadPoolExecutor(max_workers=2) as pool:
            while True:
                occupancy_results = list(pool.map(occupancy, PORTS))
                for port, result in zip(PORTS, occupancy_results):
                    error = result.get("probe_error")
                    if error != previous_errors.get(port):
                        print(f"port={port} occupancy_probe={error or 'recovered'}")
                        previous_errors[port] = error
                if all(node["idle"] == 8 for node in occupancy_results):
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    print("idle_counts=" + ",".join(str(node["idle"]) for node in occupancy_results))
                    for port, node in zip(PORTS, occupancy_results):
                        print(f"port={port} idle={node['idle']} busy={node['busy']} unknown={node['unknown']}")
                    print("STAGE=devices_busy_or_unknown")
                    return 0
                time.sleep(min(10, remaining))
        print("idle_counts=8,8")
        comm_id = choose_address(*occupancy_results)
        if comm_id is None:
            print("STAGE=cross_host_tcp_unavailable")
            return 0
        print("cross_host_tcp=passed")
        modules = controller_classes()
        for mode in ("perf", "correctness"):
            with ThreadPoolExecutor(max_workers=2) as pool:
                if any(node["idle"] != 8 for node in pool.map(occupancy, PORTS)):
                    print("STAGE=devices_busy_or_unknown")
                    return 0
            report = run_mode(mode, comm_id, base, modules)
            if mode == "perf" and report.get("measurement", {}).get("status") != "valid":
                break
        with ThreadPoolExecutor(max_workers=2) as pool:
            idle_before_hccl = list(pool.map(occupancy, PORTS))
        if all(node["idle"] == 8 for node in idle_before_hccl):
            run_hccl(comm_id, base)
        else:
            print("hccl_stage=devices_busy_or_unknown")
        with ThreadPoolExecutor(max_workers=2) as pool:
            print("idle_after=" + ",".join(str(node["idle"]) for node in pool.map(occupancy, PORTS)))
    except (OSError, ValueError, subprocess.SubprocessError, RuntimeError) as error:
        print("STAGE=controller_" + type(error).__name__.lower())
    return 0

if __name__ == "__main__":
    sys.exit(main())
