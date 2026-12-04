#!/usr/bin/env python3
"""通过密码 SSH 启动 Hydra 手动代理，先验证 CPU 两 rank，再做一次指定设备的 HCCL 资格测试。"""
import json
import logging
from pathlib import Path
import re
import shlex
import time
from pod_common import connect, credentials
from pod_deploy_build import REVISION

ENV = ('source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1 || exit; '
       'export LD_LIBRARY_PATH="/home/anaconda3/lib:/usr/local/Ascend/driver/lib64/driver:${LD_LIBRARY_PATH:-}"; ')
BINARY = "/usr/local/Ascend/cann-9.2.0/tools/hccl_test/bin/all_reduce_test"
DIGEST = "efc813ec125a3c7e409c444fdeedae18b086c24e6b9ead198a5245e06708c143"


def launch(client, argv, seconds):
    command = ENV + "exec " + shlex.join(["timeout", "-k", "5", str(seconds), *argv])
    stdin, out, err = client.exec_command("bash -c " + shlex.quote(command), timeout=seconds + 15)
    stdin.close()
    return out.channel


def mpi_run(clients, hosts, executable, root, label, seconds=110, emit=True, *, ppn=1):
    assert len(clients) == len(hosts) and len(hosts) >= 2 and ppn > 0
    world = len(hosts) * ppn
    argv = ["stdbuf", "-oL", "-eL", "/home/anaconda3/bin/mpiexec", "-launcher", "manual",
            "-hosts", ",".join(hosts), "-ppn", str(ppn), "-n", str(world), "-prepend-rank", *executable]
    channels = {"main": launch(clients[0], argv, seconds)}
    buffers = {"main": [bytearray(), bytearray()]}
    pending = ""
    deadline = time.monotonic() + seconds + 20
    error = None
    allowed_flags = {"--control-port", "--rmk", "--launcher", "--demux", "--pgid", "--retries", "--usize",
                     "--pmi-port", "--gpus-per-proc", "--gpu-subdevs-per-proc", "--proxy-id"}
    while time.monotonic() < deadline:
        for name, channel in list(channels.items()):
            while channel.recv_ready():
                data = channel.recv(16384)
                buffers[name][0].extend(data)
                if name == "main":
                    pending += data.decode("utf-8", "replace")
                    while "\n" in pending:
                        line, pending = pending.split("\n", 1)
                        if not line.startswith("HYDRA_LAUNCH: "):
                            continue
                        args = shlex.split(line[len("HYDRA_LAUNCH: "):])
                        if args[0] != "/home/anaconda3/bin/hydra_pmi_proxy" or len(args) % 2 != 1:
                            error = "UNRECOGNIZED_PROXY_COMMAND"
                            continue
                        options = dict(zip(args[1::2], args[2::2]))
                        if set(options) != allowed_flags or len(options) * 2 + 1 != len(args):
                            error = "UNRECOGNIZED_PROXY_OPTIONS"
                            continue
                        if not re.fullmatch(re.escape(hosts[0]) + r":[0-9]{1,5}", options["--control-port"]):
                            error = "UNEXPECTED_PROXY_CONTROL_HOST"
                            continue
                        if (not options["--proxy-id"].isdigit() or int(options["--proxy-id"]) >= len(hosts)
                                or options["--launcher"] != "manual"):
                            error = "UNEXPECTED_PROXY_ID"
                            continue
                        index = int(options["--proxy-id"])
                        key = "proxy" + str(index)
                        if key in channels:
                            error = "DUPLICATE_PROXY_COMMAND"
                            continue
                        channels[key] = launch(clients[index], args, seconds)
                        buffers[key] = [bytearray(), bytearray()]
            while channel.recv_stderr_ready():
                buffers[name][1].extend(channel.recv_stderr(16384))
        if any(sum(map(len, b)) > 131072 * world for b in buffers.values()):
            error = "OUTPUT_LIMIT"
        if all(c.exit_status_ready() and not c.recv_ready() and not c.recv_stderr_ready() for c in channels.values()):
            break
        time.sleep(0.05)
    result = {"label": label, "exit_codes": {}, "errors": error, "output": "", "terminated": True}
    for name, channel in channels.items():
        done = channel.exit_status_ready()
        result["terminated"] = result["terminated"] and done
        result["exit_codes"][name] = channel.recv_exit_status() if done else None
        for suffix, data in zip(["stdout", "stderr"], buffers[name]):
            (root / (label + "-" + name + "." + suffix + ".log")).write_bytes(data)
            if data:
                result["output"] += "[" + name + ":" + suffix + "]\n" + data[:16000].decode("utf-8", "replace")
        channel.close()
    result["launch_complete"] = set(channels) == {"main", *(f"proxy{i}" for i in range(len(hosts)))}
    (root / (label + "-summary.json")).write_text(json.dumps(result, ensure_ascii=False, indent=2))
    if emit:
        print(json.dumps(result, ensure_ascii=False))
    assert result["terminated"] and result["launch_complete"] and not error and all(v == 0 for v in result["exit_codes"].values())
    return result


def main():
    logging.disable(logging.CRITICAL)
    root = Path.cwd() / "urma-bench" / REVISION
    clients = []
    stage = "password_auth"
    try:
        clients = [connect(0)]
        clients.append(connect(1))
        hosts, _, _ = credentials()
        stage = "cpu_two_rank_launch"
        script = "import os,json; r=int(os.environ['PMI_RANK']); n=int(os.environ['PMI_SIZE']); assert n==2 and r in (0,1); print('MPI_RANK_CHECK '+json.dumps({'rank':r,'world':n}),flush=True)"
        cpu = mpi_run(clients, hosts, ["python3", "-c", script], root, "cpu-two-rank", 30)
        ranks = [json.loads(m)["rank"] for m in re.findall(r'MPI_RANK_CHECK (\{[^\n]+\})', cpu["output"])]
        assert sorted(ranks) == [0, 1]
        stage = "qualification_prerequisites"
        script = ("import os,json,hashlib,pathlib,subprocess; "
            "p=subprocess.run(['npu-smi','info','-t','proc-mem','-i','0'],capture_output=True,timeout=8); "
            "t=p.stdout.decode(); assert p.returncode==0 and 'No process in device.' in t and 'Process id' not in t; "
            "b=pathlib.Path(" + repr(BINARY) + "); h=hashlib.sha256(b.read_bytes()).hexdigest(); assert h==" + repr(DIGEST) + "; "
            "opp=os.environ.get('ASCEND_OPP_PATH',''); assert opp; "
            "paths=list(pathlib.Path(opp).rglob('ccl_kernel.json')); assert paths; "
            "print(json.dumps({'device':0,'occupancy':'idle','binary_sha256':h,'opp':opp,'ccl_kernel_paths':[str(x) for x in paths[:8]]}))")
        prerequisites = []
        for index, client in enumerate(clients):
            ch = launch(client, ["python3", "-c", script], 20)
            out, err = bytearray(), bytearray()
            until = time.monotonic() + 30
            while time.monotonic() < until:
                while ch.recv_ready(): out.extend(ch.recv(16384))
                while ch.recv_stderr_ready(): err.extend(ch.recv_stderr(16384))
                if ch.exit_status_ready() and not ch.recv_ready() and not ch.recv_stderr_ready(): break
                time.sleep(0.05)
            code = ch.recv_exit_status() if ch.exit_status_ready() else None
            (root / ("qualification-preflight-host%d.stdout.log" % index)).write_bytes(out)
            (root / ("qualification-preflight-host%d.stderr.log" % index)).write_bytes(err)
            row = {"host_index": index, "exit": code}
            if code == 0 and not err:
                row.update(json.loads(out))
            prerequisites.append(row)
            print(json.dumps({"qualification_preflight": row}))
            assert code == 0 and not err
        stage = "one_time_hccl_aiv_only"
        attempt = root / "hccl-qualification-attempt.json"
        with attempt.open("x", encoding="utf-8") as stream:
            json.dump({"hosts": hosts[:2], "devices": [0, 0], "mode": "aiv_only", "binary_sha256": DIGEST,
                       "prerequisites": prerequisites, "state": "CLAIMED_BEFORE_LAUNCH"}, stream)
        hccl = mpi_run(clients, hosts, [BINARY, "-a", "aiv_only", "-b", "8K", "-e", "8K",
            "-n", "2", "-w", "1", "-d", "fp32", "-o", "sum", "-c", "2", "-p", "1"], root, "hccl-aiv-only", 120)
        print(json.dumps({"qualification_execution_finished": True, "semantic_correctness": "REQUIRES_PER_RANK_OUTPUT_REVIEW"}))
        return 0
    except Exception as exc:
        row = {"first_failure_stage": stage, "error_type": type(exc).__name__}
        (root / "qualification-failure.json").write_text(json.dumps(row))
        print(json.dumps(row))
        return 2
    finally:
        for client in clients: client.close()


if __name__ == "__main__":
    raise SystemExit(main())
