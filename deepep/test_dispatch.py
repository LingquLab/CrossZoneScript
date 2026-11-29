"""Synchronously launch both nodes after both device/port preflights pass."""
import concurrent.futures
import json
import pathlib
import shlex

from common import BASE, HOSTS, SHA, emit, scp, ssh


def invoke(host, arguments, label, timeout, entry="remote_test.py"):
    command = "source /usr/local/Ascend/cann-9.2.T101/set_env.sh >/dev/null 2>&1; exec /root/miniconda3/envs/py311_zyq/bin/python " + shlex.quote(BASE + "/ops/" + entry) + " " + arguments
    return ssh(host, "timeout " + str(timeout) + "s bash -c " + shlex.quote(command), label, timeout + 30)


def main(entry="remote_test.py"):
    source = pathlib.Path(__file__).parent / "remote_test.py"
    for host in HOSTS:
        suffix = host.rsplit(".", 1)[1]
        scp(host, source, BASE + "/ops/remote_test.py", "upload-test-node" + suffix)
        if entry != "remote_test.py":
            scp(host, source.with_name(entry), BASE + "/ops/" + entry, "upload-test-wrapper-node" + suffix)
        output = invoke(host, "preflight", "pretest-node" + suffix, 70, entry)
        result = json.loads(output.strip())
        assert result["ready"] and result["revision"] == SHA
        emit({"host": host, "phase": "preflight", **result})

    def launch(item):
        node, host = item
        output = invoke(host, "test --node " + str(node), "dispatch-node" + str(node), 1310, entry)
        result = json.loads(output.strip())
        assert result["exit_code"] == 0 and result["audited_local_ranks"] == 16 and result["revision"] == SHA
        emit({"host": host, **result})
        return result

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(launch, enumerate(HOSTS)))
    emit({"phase": "dispatch-only", "completed": True, "world_size": 32, "revision": SHA, "hosts_completed": len(results)})


if __name__ == "__main__":
    main()
