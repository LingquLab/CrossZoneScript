"""Start the exact BS32 FP8 spawn command on both nodes after idle checks."""
import concurrent.futures
import json
import pathlib
import shlex

import baseline_config

baseline_config.configure()
from common import BASE, HOSTS, SHA, emit, scp, ssh


def invoke(host, arguments, label, timeout):
    command = "source /usr/local/Ascend/cann-9.2.T101/set_env.sh >/dev/null 2>&1; exec /root/miniconda3/envs/py311_zyq/bin/python " + shlex.quote(BASE + "/ops/baseline_remote_test.py") + " " + arguments
    return ssh(host, "timeout " + str(timeout) + "s bash -c " + shlex.quote(command), label, timeout + 25)


def main():
    source = pathlib.Path(__file__).with_name("baseline_remote_test.py")
    for host in HOSTS:
        suffix = host.rsplit(".", 1)[1]
        scp(host, source, BASE + "/ops/baseline_remote_test.py", "baseline-test-script-" + suffix)
        evidence = json.loads(invoke(host, "preflight", "baseline-pretest-" + suffix, 70).strip())
        assert evidence["ready"] and evidence["revision"] == SHA
        emit({"host": host, **evidence})

    def launch(item):
        node, host = item
        report = json.loads(invoke(host, "test --node " + str(node), "baseline-test-" + str(node), 1010).strip())
        assert report["exit_code"] == 0 and report["revision"] == SHA
        emit({"host": host, **report})
        return report

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(launch, enumerate(HOSTS)))
    emit({"baseline_passed": True, "revision": SHA, "hosts_completed": len(results), "world_size": 32, "B": 32, "dtype": "fp8", "tested_operations": ["dispatch"], "performance_tested": False})


if __name__ == "__main__":
    main()
